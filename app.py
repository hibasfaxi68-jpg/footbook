import os
import requests
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import hashlib
import hmac
import time
import uuid
import secrets
import smtplib
from email.message import EmailMessage
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from functools import wraps
from markupsafe import Markup

from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.exceptions import HTTPException
from PIL import Image, UnidentifiedImageError

from database import db, Owner, Field, Booking, ContractReview, Notification, OwnerIdentityVerification, PaymentSubmission, FieldAvailability, Favorite, Review, RateLimitHit, AppMigration
from agents.master_agent import MasterAgent
from agents.contract_agent import ContractAgent
from agents.booking_agent import BookingAgent

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE_DIR, ".env"))
except ImportError:
    pass
app = Flask(__name__)
def _persistent_secret_key():
    configured = os.environ.get("SECRET_KEY")
    if configured:
        return configured
    key_path = os.path.join(BASE_DIR, "instance", ".secret_key")
    os.makedirs(os.path.dirname(key_path), exist_ok=True)
    try:
        with open(key_path, "r", encoding="ascii") as handle:
            key = handle.read().strip()
        if len(key) >= 48:
            return key
    except FileNotFoundError:
        pass
    key = secrets.token_urlsafe(64)
    try:
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(key)
        return key
    except FileExistsError:
        with open(key_path, "r", encoding="ascii") as handle:
            return handle.read().strip()

app.config["SECRET_KEY"] = _persistent_secret_key()
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("COOKIE_SECURE", "0") == "1"
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(BASE_DIR, "instance", "stadebook.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = os.path.join(BASE_DIR, "uploads")
app.config["FLOUCI_PUBLIC_KEY"] = os.environ.get("FLOUCI_PUBLIC_KEY", "")
app.config["FLOUCI_PRIVATE_KEY"] = os.environ.get("FLOUCI_PRIVATE_KEY", "")
app.config["FLOUCI_API_BASE"] = "https://developers.flouci.com/api/v2"
app.config["PUBLIC_BASE_URL"] = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024

os.makedirs(os.path.join(BASE_DIR, "instance"), exist_ok=True)
os.makedirs(os.path.join(app.config["UPLOAD_FOLDER"], "contracts"), exist_ok=True)
os.makedirs(os.path.join(app.config["UPLOAD_FOLDER"], "fields"), exist_ok=True)
os.makedirs(os.path.join(app.config["UPLOAD_FOLDER"], "identity"), exist_ok=True)
os.makedirs(os.path.join(app.config["UPLOAD_FOLDER"], "payments"), exist_ok=True)
db.init_app(app)

master_agent = MasterAgent()
contract_agent = ContractAgent(app.config["UPLOAD_FOLDER"])
booking_agent = BookingAgent()

with app.app_context():
    db.create_all()
    # Lightweight additive migration for existing SQLite installations.
    from sqlalchemy import inspect, text
    inspector = inspect(db.engine)
    if "owner" in inspector.get_table_names():
        owner_columns = {c["name"] for c in inspector.get_columns("owner")}
        if "email_verified" not in owner_columns:
            db.session.execute(text("ALTER TABLE owner ADD COLUMN email_verified BOOLEAN NOT NULL DEFAULT 1"))
            db.session.commit()
        # Email verification is no longer required; keep this legacy column for compatibility.
        db.session.execute(text("UPDATE owner SET email_verified = 1 WHERE email_verified = 0"))
        db.session.commit()
        if "language" not in owner_columns:
            db.session.execute(text("ALTER TABLE owner ADD COLUMN language VARCHAR(2) NOT NULL DEFAULT 'en'"))
            db.session.commit()
    if "payment_submission" in inspector.get_table_names():
        existing_columns = {c["name"] for c in inspector.get_columns("payment_submission")}
        additions = {
            "flouci_payment_id": "VARCHAR(120)",
            "expected_amount_millimes": "INTEGER",
            "developer_tracking_id": "VARCHAR(120)",
            "event_id": "VARCHAR(120)",
            "paid_at": "DATETIME",
        }
        for column, sql_type in additions.items():
            if column not in existing_columns:
                db.session.execute(text(f"ALTER TABLE payment_submission ADD COLUMN {column} {sql_type}"))
        db.session.commit()

    # One-time upgrade safety for older snapshots. The migration marker prevents
    # admin-approved contracts being moved back into the review queue on restart.
    migration_key = "2026-12-security-and-moderation-upgrade"
    if not db.session.get(AppMigration, migration_key):
        db.session.query(ContractReview).filter_by(status="matched").update(
            {"status": "pending_admin_review"}, synchronize_session=False
        )
        db.session.query(Field).filter(
            Field.name.like("Terrain Démo%"), Field.address.like("Adresse fictive%")
        ).update({"is_published": False}, synchronize_session=False)
        legacy_demo_owner = Owner.query.filter_by(email="demo@footbook.local").first()
        if legacy_demo_owner and check_password_hash(legacy_demo_owner.password_hash, "demo-only-change-me"):
            legacy_demo_owner.password_hash = generate_password_hash(secrets.token_urlsafe(48))
        # A payment event previously recorded before failed provider verification
        # must be eligible for a retry after this upgrade.
        db.session.query(PaymentSubmission).filter(
            PaymentSubmission.status.in_(["pending", "initiating"]),
            PaymentSubmission.event_id.isnot(None)
        ).update({"event_id": None}, synchronize_session=False)
        legacy_refunds = PaymentSubmission.query.join(Booking).filter(
            PaymentSubmission.status == "paid", Booking.status.in_(["cancelled", "expired"])
        ).all()
        for legacy_payment in legacy_refunds:
            legacy_payment.status = "paid_needs_refund"
        db.session.add(AppMigration(key=migration_key))
        db.session.commit()

    # Demo data is opt-in; never publish fictional venues on a real deployment.
    if os.environ.get("SEED_DEMO") == "1":
        # Seed two clearly labelled demo fields so the client can test search and booking.
        # These are fictional examples, not real venues or verified owner listings.
        demo_owner = Owner.query.filter_by(email="demo@footbook.local").first()
        if demo_owner is None:
            demo_owner = Owner(
                name="FootBook Demo",
                email="demo@footbook.local",
                national_id="DEMO-OWNER",
                password_hash=generate_password_hash(os.environ.get("DEMO_OWNER_PASSWORD") or secrets.token_urlsafe(24)),
                role="owner",
                email_verified=True,
            )
            db.session.add(demo_owner)
            db.session.flush()
    
        demo_fields = [
            {
                "name": "Terrain Démo Tunis Nord",
                "city": "Tunis",
                "address": "Adresse fictive de démonstration, Tunis",
                "length_m": 40,
                "width_m": 20,
                "capacity": 10,
                "description": "Terrain fictif ajouté pour tester la recherche et la réservation. Ce n'est pas une installation réelle.",
            },
            {
                "name": "Terrain Démo Sousse",
                "city": "Sousse",
                "address": "Adresse fictive de démonstration, Sousse",
                "length_m": 60,
                "width_m": 40,
                "capacity": 14,
                "description": "Terrain fictif ajouté pour tester la recherche et la réservation. Ce n'est pas une installation réelle.",
            },
        ]
        for demo in demo_fields:
            existing = Field.query.filter_by(owner_id=demo_owner.id, name=demo["name"]).first()
            if existing is None:
                db.session.add(Field(
                    owner_id=demo_owner.id,
                    field_type="Football",
                    latitude=0.0,
                    longitude=0.0,
                    price_tnd=70,
                    is_published=True,
                    **demo,
                ))
            else:
                existing.is_published = True
        db.session.commit()
        for demo_field in Field.query.filter(Field.name.like("Terrain Démo%")).all():
            if not FieldAvailability.query.filter_by(field_id=demo_field.id).first():
                for weekday in range(7):
                    db.session.add(FieldAvailability(field_id=demo_field.id, weekday=weekday,
                                                     opens_at="08:00", closes_at="23:00"))
        db.session.commit()


# The app stores naive local wall-clock values for compatibility with existing SQLite data.
def tunis_now():
    return datetime.now(ZoneInfo("Africa/Tunis")).replace(tzinfo=None)

def expire_pending_holds():
    cutoff = datetime.utcnow() - timedelta(minutes=20)
    changed = Booking.query.filter(Booking.status == "pending_advance", Booking.created_at < cutoff).update(
        {"status": "expired"}, synchronize_session=False
    )
    if changed:
        db.session.commit()

def _ip_fingerprint(ip):
    return hmac.new(app.config["SECRET_KEY"].encode(), (ip or "unknown").encode(), hashlib.sha256).hexdigest()

def rate_limited(category, limit, window_seconds):
    """Database-backed throttling shared across workers; stores no raw IP address."""
    fingerprint = _ip_fingerprint(request.remote_addr or "unknown")
    cutoff = datetime.utcnow() - timedelta(seconds=window_seconds)
    hits = RateLimitHit.query.filter_by(ip_fingerprint=fingerprint, category=category).filter(RateLimitHit.created_at >= cutoff).count()
    if hits >= limit:
        return True
    db.session.add(RateLimitHit(ip_fingerprint=fingerprint, category=category))
    db.session.commit()
    return False

def clear_rate_limit(category):
    fingerprint = _ip_fingerprint(request.remote_addr or "unknown")
    RateLimitHit.query.filter_by(ip_fingerprint=fingerprint, category=category).delete(synchronize_session=False)
    db.session.commit()

@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(self)")
    response.headers.setdefault("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob: https://*.tile.openstreetmap.org https://unpkg.com; media-src 'self' blob:; style-src 'self' 'unsafe-inline' https://unpkg.com https://fonts.googleapis.com; script-src 'self' 'unsafe-inline' https://unpkg.com; font-src 'self' https://fonts.gstatic.com; connect-src 'self' https://*.tile.openstreetmap.org https://unpkg.com")
    if app.config.get("SESSION_COOKIE_SECURE"):
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response

@app.errorhandler(400)
def bad_request(error):
    if request.path.startswith("/api/") or request.is_json:
        return jsonify(error="Invalid request or expired security token."), 400
    return render_template("error.html", code=400, message="Your form expired or could not be verified. Please go back and try again."), 400

@app.errorhandler(404)
def not_found(error):
    return render_template("error.html", code=404, message="The page or item could not be found."), 404

@app.before_request
def protect_state_changing_requests():
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.endpoint != "flouci_webhook":
        supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
        expected = session.get("_csrf_token", "")
        if not expected or not secrets.compare_digest(str(supplied), str(expected)):
            abort(400, description="Invalid or missing CSRF token")


@app.template_filter("display_name")
def display_name(name):
    parts = (name or "").split()
    if len(parts) <= 1:
        return parts[0] if parts else "Player"
    return f"{parts[0]} {parts[-1][0]} .".replace(" .", ".")

@app.context_processor
def inject_csrf_helpers():
    def csrf_token():
        if "_csrf_token" not in session:
            session["_csrf_token"] = secrets.token_hex(32)
        return session["_csrf_token"]
    def csrf_input():
        return Markup('<input type="hidden" name="csrf_token" value="%s">' % csrf_token())
    return {"csrf_token": csrf_token, "csrf_input": csrf_input}

def login_required(role=None):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if "user_id" not in session:
                flash("Veuillez vous connecter.", "warning")
                return redirect(url_for("login"))
            if role and session.get("role") != role:
                flash("Accès non autorisé.", "danger")
                return redirect(url_for("index"))
            return fn(*args, **kwargs)
        return wrapper
    return decorator


@app.context_processor
def inject_language():
    lang = session.get("language") or request.cookies.get("footbook-language", "en")
    if lang not in ("en", "fr", "ar"):
        lang = "en"
    return {"current_language": lang}


@app.route("/set-language", methods=["POST"])
def set_language():
    data = request.get_json(silent=True) or {}
    language = data.get("language", "en")
    if language not in ("en", "fr", "ar"):
        return jsonify(error="Unsupported language"), 400
    session["language"] = language
    if session.get("user_id"):
        user = db.session.get(Owner, session["user_id"])
        if user:
            user.language = language
            db.session.commit()
    return jsonify(ok=True, language=language)


@app.route("/")
def index():
    fields = Field.query.filter_by(is_published=True).order_by(Field.created_at.desc()).all()
    favorite_ids = {x.field_id for x in Favorite.query.filter_by(owner_id=session["user_id"]).all()} if session.get("user_id") and session.get("role") == "client" else set()
    rating_rows = db.session.query(Review.field_id, db.func.avg(Review.rating), db.func.count(Review.id)).group_by(Review.field_id).all()
    field_ratings = {field_id: round(float(avg), 1) for field_id, avg, _ in rating_rows}
    review_count = sum(count for _, _, count in rating_rows)
    city_map = {}
    for field in fields:
        price = field.price_tnd or 70
        item = city_map.setdefault(field.city, {"name": field.city, "count": 0, "from": price, "photo": field.photo})
        item["count"] += 1
        item["from"] = min(item["from"], price)
        if not item["photo"] and field.photo:
            item["photo"] = field.photo
    city_count = len(city_map)
    top_cities = sorted(city_map.values(), key=lambda c: (-c["count"], c["from"]))[:5]
    return render_template("index.html", fields=fields, favorite_ids=favorite_ids, field_ratings=field_ratings,
                           cities=top_cities, city_count=city_count, review_count=review_count)


def _email_token(email, purpose):
    serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"])
    if purpose == "reset":
        user = Owner.query.filter_by(email=email).first()
        return serializer.dumps({"email": email, "password_hash": user.password_hash if user else ""}, salt="footbook-reset")
    return serializer.dumps(email, salt=f"footbook-{purpose}")


def mail_configured():
    return all(os.environ.get(k) for k in ("MAIL_SERVER", "MAIL_USERNAME", "MAIL_PASSWORD", "MAIL_DEFAULT_SENDER"))


def _send_email(recipient, subject, body):
    host = os.environ.get("MAIL_SERVER")
    username = os.environ.get("MAIL_USERNAME")
    password = os.environ.get("MAIL_PASSWORD")
    sender = os.environ.get("MAIL_DEFAULT_SENDER", username or "")
    if not all([host, username, password, sender]):
        app.logger.warning("Email not sent: configure MAIL_SERVER, MAIL_USERNAME, MAIL_PASSWORD and MAIL_DEFAULT_SENDER")
        return False
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, sender, recipient
    message.set_content(body)
    port = int(os.environ.get("MAIL_PORT", "587"))
    try:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.starttls()
            smtp.login(username, password)
            smtp.send_message(message)
        return True
    except (OSError, smtplib.SMTPException):
        app.logger.exception("Email delivery failed")
        return False


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        if rate_limited("register", 5, 3600):
            flash("Too many account creation attempts. Try again later.", "danger")
            return redirect(url_for("register"))
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        national_id = request.form.get("national_id", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "client")
        if not all([name, email, password]) or len(password) < 8 or role not in ("owner", "client"):
            flash("Vérifiez les champs obligatoires (mot de passe : 8 caractères minimum).", "danger")
            return redirect(url_for("register"))
        if Owner.query.filter_by(email=email).first():
            flash("Cette adresse e-mail existe déjà.", "danger")
            return redirect(url_for("register"))
        preferred_language = request.cookies.get("footbook-language", "en")
        if preferred_language not in ("en", "fr", "ar"):
            preferred_language = "en"
        user = Owner(name=name, email=email, national_id=national_id,
                     password_hash=generate_password_hash(password), role=role, email_verified=True, language=preferred_language)
        db.session.add(user)
        db.session.commit()
        flash("Compte créé avec succès. Vous pouvez vous connecter.", "success")
        return redirect(url_for("login"))
    return render_template("register.html")


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        if not mail_configured():
            flash("L'envoi d'e-mails n'est pas encore configuré. Contactez l'administrateur du site pour réinitialiser votre mot de passe.", "danger")
            return redirect(url_for("login"))
        if rate_limited("password_reset", 3, 3600):
            flash("Si cette adresse correspond à un compte, un lien de réinitialisation sera envoyé.", "info")
            return redirect(url_for("login"))
        email = request.form.get("email", "").strip().lower()
        user = Owner.query.filter_by(email=email).first()
        if user:
            token = _email_token(email, "reset")
            if not app.config["PUBLIC_BASE_URL"]:
                app.logger.warning("Password reset email skipped: PUBLIC_BASE_URL is not configured")
                flash("Si cette adresse correspond à un compte, un lien de réinitialisation sera envoyé.", "info")
                return redirect(url_for("login"))
            link = f"{app.config['PUBLIC_BASE_URL']}{url_for('reset_password', token=token)}"
            lang = user.language or "en"
            copies = {
                "en": ("Reset your FootBook password", f"Reset your password using this link (valid for 1 hour):\n{link}"),
                "fr": ("Réinitialisez votre mot de passe FootBook", f"Réinitialisez votre mot de passe avec ce lien (valable 1 heure) :\n{link}"),
                "ar": ("إعادة تعيين كلمة مرور FootBook", f"أعد تعيين كلمة المرور باستخدام هذا الرابط (صالح لمدة ساعة):\n{link}"),
            }
            _send_email(email, *copies.get(lang, copies["en"]))
        flash("Si cette adresse correspond à un compte, un lien de réinitialisation sera envoyé.", "info")
        return redirect(url_for("login"))
    return render_template("email_form.html", title="Mot de passe oublié", button="Envoyer le lien")


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    try:
        payload = URLSafeTimedSerializer(app.config["SECRET_KEY"]).loads(token, salt="footbook-reset", max_age=3600)
        email = payload.get("email") if isinstance(payload, dict) else None
    except (BadSignature, SignatureExpired):
        flash("Lien invalide ou expiré. Demandez une nouvelle réinitialisation.", "danger")
        return redirect(url_for("forgot_password"))
    user = Owner.query.filter_by(email=email).first()
    if not user or not isinstance(payload, dict) or payload.get("password_hash") != user.password_hash:
        flash("Lien invalide ou déjà utilisé.", "danger")
        return redirect(url_for("forgot_password"))
    if request.method == "POST":
        password = request.form.get("password", "")
        if len(password) < 8:
            flash("Le mot de passe doit contenir au moins 8 caractères.", "danger")
        else:
            user.password_hash = generate_password_hash(password)
            db.session.commit()
            flash("Mot de passe modifié. Connectez-vous.", "success")
            return redirect(url_for("login"))
    return render_template("reset_password.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if rate_limited("login", 8, 600):
            flash("Trop de tentatives. Réessayez dans 10 minutes.", "danger")
            return render_template("login.html"), 429
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = Owner.query.filter_by(email=email).first()
        if user and check_password_hash(user.password_hash, password):
            clear_rate_limit("login")
            session.clear()
            session.update(user_id=user.id, role=user.role, name=user.name, language=user.language or "en")
            return redirect(url_for("admin_dashboard" if user.role == "admin" else ("owner_dashboard" if user.role == "owner" else "index")))
        flash("Identifiants incorrects.", "danger")
    return render_template("login.html")

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/owner")
@login_required("owner")
def owner_dashboard():
    expire_pending_holds()
    owner_fields = Field.query.filter_by(owner_id=session["user_id"]).all()
    reviews = ContractReview.query.filter_by(owner_id=session["user_id"]).order_by(ContractReview.created_at.desc()).all()
    identity = OwnerIdentityVerification.query.filter_by(owner_id=session["user_id"]).first()
    field_ids = [f.id for f in owner_fields]
    owner_bookings = Booking.query.join(Field, Booking.field_id == Field.id).filter(Field.owner_id == session["user_id"]).order_by(Booking.start_at.desc()).all() if field_ids else []
    paid_total = db.session.query(db.func.coalesce(db.func.sum(PaymentSubmission.expected_amount_millimes), 0)).join(Booking, PaymentSubmission.booking_id == Booking.id).join(Field, Booking.field_id == Field.id).filter(Field.owner_id == session["user_id"], PaymentSubmission.status == "paid").scalar() or 0
    field_reviews = Review.query.filter(Review.field_id.in_(field_ids)).all() if field_ids else []
    analytics = {
        "bookings": len(owner_bookings),
        "confirmed": sum(1 for b in owner_bookings if b.status == "confirmed"),
        "pending": sum(1 for b in owner_bookings if b.status == "pending_advance"),
        "cancelled": sum(1 for b in owner_bookings if b.status == "cancelled"),
        "paid_tnd": round(paid_total / 1000, 2),
        "rating": round(sum(r.rating for r in field_reviews) / len(field_reviews), 1) if field_reviews else None,
        "review_count": len(field_reviews),
    }
    upcoming = [b for b in owner_bookings if b.start_at >= tunis_now() and b.status in ("confirmed", "pending_advance")][:8]
    return render_template("owner.html", fields=owner_fields, reviews=reviews, identity=identity,
                           analytics=analytics, owner_bookings=owner_bookings[:10], upcoming=upcoming)




@app.route("/owner/verify-identity", methods=["POST"])
@login_required("owner")
def verify_identity():
    owner = db.session.get(Owner, session["user_id"])
    required = {
        "id_front": request.files.get("id_front"),
        "id_back": request.files.get("id_back"),
        "selfie": request.files.get("selfie"),
    }
    allowed = (".png", ".jpg", ".jpeg", ".webp")
    if any(not f or not f.filename for f in required.values()):
        flash("Téléversez le recto, le verso de la carte d'identité et un selfie récent.", "danger")
        return redirect(url_for("owner_dashboard"))
    saved = {}
    for key, upload in required.items():
        try:
            image = Image.open(upload.stream)
            image.verify()
            if image.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValueError("unsupported image")
            ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[image.format]
            upload.stream.seek(0)
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            flash("Fichier image invalide. Formats acceptés : JPG, PNG ou WEBP.", "danger")
            return redirect(url_for("owner_dashboard"))
        filename = f"{uuid.uuid4().hex}{ext}"
        upload.save(os.path.join(app.config["UPLOAD_FOLDER"], "identity", filename))
        saved[key] = filename
    record = OwnerIdentityVerification.query.filter_by(owner_id=owner.id).first()
    if record is None:
        record = OwnerIdentityVerification(owner_id=owner.id, id_front_file=saved["id_front"],
            id_back_file=saved["id_back"], selfie_file=saved["selfie"], status="pending_review",
            notes="Documents reçus. Comparaison visuelle du selfie et de la pièce d'identité à effectuer par un vérificateur autorisé.")
        db.session.add(record)
    else:
        record.id_front_file, record.id_back_file, record.selfie_file = saved["id_front"], saved["id_back"], saved["selfie"]
        record.status = "pending_review"
        record.notes = "Nouveaux documents reçus. Vérification humaine requise."
        record.reviewed_at = None
    db.session.commit()
    flash("Documents reçus. Votre identité est en attente de vérification.", "success")
    return redirect(url_for("owner_dashboard"))


@app.route("/owner/verify-contract", methods=["POST"])
@login_required("owner")
def verify_contract():
    upload = request.files.get("contract")
    if not upload or not upload.filename:
        flash("Choisissez un contrat à analyser.", "danger")
        return redirect(url_for("owner_dashboard"))
    original_ext = os.path.splitext(upload.filename)[1].lower()
    if original_ext not in (".pdf", ".png", ".jpg", ".jpeg"):
        flash("Formats acceptés : PDF, PNG, JPG.", "danger")
        return redirect(url_for("owner_dashboard"))
    if original_ext == ".pdf":
        if not upload.stream.read(5).startswith(b"%PDF-"):
            flash("Fichier PDF invalide.", "danger")
            return redirect(url_for("owner_dashboard"))
        upload.stream.seek(0)
    else:
        try:
            image = Image.open(upload.stream); image.verify(); upload.stream.seek(0)
            if image.format not in {"PNG", "JPEG"}:
                raise ValueError("unsupported image")
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            flash("Fichier image invalide.", "danger")
            return redirect(url_for("owner_dashboard"))
    saved = f"{uuid.uuid4().hex}{original_ext}"
    path = os.path.join(app.config["UPLOAD_FOLDER"], "contracts", saved)
    upload.save(path)
    owner = db.session.get(Owner, session["user_id"])
    result = contract_agent.analyze(path, owner.name, owner.national_id, session.get("language", owner.language or "en"))
    review = ContractReview(owner_id=owner.id, filename=saved,
                            extracted_text=result["text"][:8000],
                            status="pending_admin_review", details=f"OCR preliminary result: {result['status']}. {result['message']}")
    db.session.add(review)
    db.session.commit()
    flash("Contrat reçu. Le résultat OCR est préliminaire : un administrateur doit valider le document avant toute publication.", "success" if result["status"] == "matched" else "warning")
    return redirect(url_for("owner_dashboard"))


@app.route("/owner/fields", methods=["POST"])
@login_required("owner")
def add_field():
    owner = db.session.get(Owner, session["user_id"])
    identity = OwnerIdentityVerification.query.filter_by(owner_id=owner.id, status="verified").first()
    if not identity:
        flash("Votre identité doit être vérifiée avant la publication d'un terrain.", "warning")
        return redirect(url_for("owner_dashboard"))
    if not ContractReview.query.filter_by(owner_id=owner.id, status="matched").first():
        flash("Un administrateur doit valider votre contrat avant la publication d'un terrain.", "warning")
        return redirect(url_for("owner_dashboard"))
    try:
        capacity = int(request.form.get("capacity", "0"))
        length = float(request.form.get("length", "0"))
        width = float(request.form.get("width", "0"))
    except ValueError:
        flash("Les dimensions et la capacité doivent être numériques.", "danger")
        return redirect(url_for("owner_dashboard"))
    try:
        latitude = float(request.form.get("latitude", "0") or 0)
        longitude = float(request.form.get("longitude", "0") or 0)
    except (TypeError, ValueError):
        latitude, longitude = 999, 999
    if capacity < 1 or capacity > 100 or min(length, width) <= 0 or max(length, width) > 300 or not (-90 <= latitude <= 90) or not (-180 <= longitude <= 180):
        flash("Vérifiez la capacité, les dimensions et les coordonnées du terrain.", "danger")
        return redirect(url_for("owner_dashboard"))
    # Weekly opening hours selected by the owner.
    weekly_hours = []
    for day in range(7):
        if request.form.get(f"day_{day}") == "on":
            opens = request.form.get(f"open_{day}", "08:00")
            closes = request.form.get(f"close_{day}", "22:00")
            try:
                open_minutes = int(datetime.strptime(opens, "%H:%M").strftime("%H")) * 60 + int(opens[3:])
                close_minutes = int(datetime.strptime(closes, "%H:%M").strftime("%H")) * 60 + int(closes[3:])
            except (ValueError, TypeError):
                open_minutes, close_minutes = 0, 0
            if (len(opens) != 5 or len(closes) != 5 or
                    (close_minutes <= open_minutes and closes != "00:00") or
                    (opens == "00:00" and closes == "00:00")):
                flash("Vérifiez les heures d'ouverture et de fermeture pour chaque jour sélectionné.", "danger")
                return redirect(url_for("owner_dashboard"))
            weekly_hours.append((day, opens, closes))
    if not weekly_hours:
        flash("Sélectionnez au moins un jour d'ouverture et ses horaires.", "danger")
        return redirect(url_for("owner_dashboard"))

    photo = request.files.get("photo")
    photo_name = None
    if photo and photo.filename:
        try:
            image = Image.open(photo.stream)
            image.verify()
            if image.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValueError("unsupported image")
            photo.stream.seek(0)
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            flash("Photo invalide. Utilisez une image JPG, PNG ou WEBP.", "danger")
            return redirect(url_for("owner_dashboard"))
        photo_name = f"{uuid.uuid4().hex}.{image.format.lower().replace('jpeg','jpg')}"
        photo.stream.seek(0)
        photo.save(os.path.join(app.config["UPLOAD_FOLDER"], "fields", photo_name))
    try:
        price_tnd = int(request.form.get("price_tnd", "70"))
        if not 1 <= price_tnd <= 10000:
            raise ValueError
    except ValueError:
        flash("Prix invalide.", "danger")
        return redirect(url_for("owner_dashboard"))
    field = Field(
        owner_id=owner.id, name=request.form.get("name", "Terrain").strip(),
        field_type=request.form.get("field_type", "Football"),
        city=request.form.get("city", "").strip(),
        address=request.form.get("address", "").strip(),
        latitude=latitude, longitude=longitude, length_m=length, width_m=width,
        capacity=capacity, price_tnd=price_tnd, photo=photo_name,
        description=request.form.get("description", "").strip(),
        is_published=True
    )
    db.session.add(field)
    db.session.flush()
    for day, opens, closes in weekly_hours:
        db.session.add(FieldAvailability(field_id=field.id, weekday=day, opens_at=opens, closes_at=closes))
    db.session.commit()
    flash("Terrain publié avec ses jours et horaires d'ouverture.", "success")
    return redirect(url_for("owner_dashboard"))


@app.route("/field/<int:field_id>")
def field_detail(field_id):
    field = db.session.get(Field, field_id)
    if not field or not field.is_published:
        return "Terrain introuvable", 404
    opening_hours = FieldAvailability.query.filter_by(field_id=field.id).order_by(FieldAvailability.weekday).all()
    field_reviews = Review.query.filter_by(field_id=field.id).order_by(Review.created_at.desc()).all()
    favorite = bool(session.get("user_id") and Favorite.query.filter_by(owner_id=session["user_id"], field_id=field.id).first())
    reviewable = Booking.query.filter(Booking.field_id == field.id, Booking.client_id == session.get("user_id"), Booking.status.in_(["confirmed", "completed"])).all() if session.get("role") == "client" else []
    reviewable = [b for b in reviewable if b.start_at + timedelta(hours=b.duration_hours) <= tunis_now()]
    reviewed_booking_ids = {r.booking_id for r in Review.query.filter_by(client_id=session.get("user_id")).all()} if session.get("user_id") else set()
    reviewable = [b for b in reviewable if b.id not in reviewed_booking_ids]
    return render_template("field.html", field=field, opening_hours=opening_hours,
                           field_reviews=field_reviews, favorite=favorite, reviewable=reviewable,
                           now_date=tunis_now().strftime("%Y-%m-%d"))


@app.route("/book/<int:field_id>", methods=["POST"])
@login_required("client")
def book(field_id):
    field = db.session.get(Field, field_id)
    if not field or not field.is_published:
        flash("Terrain indisponible.", "danger")
        return redirect(url_for("index"))
    try:
        start = datetime.strptime(request.form["start"], "%Y-%m-%dT%H:%M")
        duration = int(request.form.get("duration", "1"))
        players = int(request.form.get("players", "1"))
    except (ValueError, KeyError):
        flash("Date, durée ou nombre de joueurs invalide.", "danger")
        return redirect(url_for("field_detail", field_id=field_id))
    if start <= tunis_now() or duration < 1 or duration > 5 or players < 1 or players > field.capacity:
        flash("Vérifiez la date, la durée et la capacité du terrain.", "danger")
        return redirect(url_for("field_detail", field_id=field_id))
    result = booking_agent.check_and_create(field, start, duration, players, session["user_id"], session.get("language", "en"))
    if not result["ok"]:
        flash(result["message"], "danger")
    else:
        db.session.add(result["booking"])
        db.session.commit()
        flash(f"Créneau disponible. Total : {result['booking'].total_tnd} DT. Avance minimale : {result['booking'].advance_tnd} DT.", "success")
        return redirect(url_for("booking_payment", booking_id=result["booking"].id))
    return redirect(url_for("field_detail", field_id=field_id))


def flouci_credentials_ready():
    return bool(app.config["FLOUCI_PUBLIC_KEY"] and app.config["FLOUCI_PRIVATE_KEY"])


def flouci_authorization():
    return f"Bearer {app.config['FLOUCI_PUBLIC_KEY']}:{app.config['FLOUCI_PRIVATE_KEY']}"


def flouci_verify_payment(payment_id):
    from urllib.parse import quote
    safe_payment_id = quote(str(payment_id), safe="")
    response = requests.get(
        f"{app.config['FLOUCI_API_BASE']}/verify_payment/{safe_payment_id}",
        headers={"Authorization": flouci_authorization()}, timeout=15,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("success"):
        return None
    return payload.get("result") or None


def apply_verified_flouci_payment(payment, verification=None):
    """Verify with Flouci and update booking exactly once. Never trust redirects alone."""
    if not payment or not payment.flouci_payment_id:
        return False
    if payment.status in ("paid", "paid_needs_refund"):
        return True
    result = verification if verification is not None else flouci_verify_payment(payment.flouci_payment_id)
    if not result or result.get("status") != "SUCCESS":
        return False
    try:
        verified_amount = int(result.get("amount", -1))
    except (TypeError, ValueError):
        verified_amount = -1
    if verified_amount != int(payment.expected_amount_millimes or -2):
        app.logger.error("Flouci amount mismatch for payment submission %s", payment.id)
        payment.status = "amount_mismatch"
        db.session.commit()
        return False
    if result.get("developer_tracking_id") != payment.developer_tracking_id:
        app.logger.error("Flouci tracking ID mismatch for payment submission %s", payment.id)
        payment.status = "tracking_mismatch"
        db.session.commit()
        return False
    booking = db.session.get(Booking, payment.booking_id)
    if not booking:
        return False
    if booking.status in ("cancelled", "expired", "completed") or booking.start_at <= tunis_now():
        payment.status = "paid_needs_refund"
        payment.paid_at = datetime.utcnow()
        booking.advance_tnd = payment.expected_amount_millimes // 1000
        booking.remaining_tnd = max(0, booking.total_tnd - booking.advance_tnd)
        app.logger.warning("Late payment requires refund: payment=%s booking=%s", payment.id, booking.id)
        db.session.commit()
        return True
    payment.status = "paid"
    payment.paid_at = datetime.utcnow()
    booking.advance_tnd = payment.expected_amount_millimes // 1000
    booking.remaining_tnd = max(0, booking.total_tnd - booking.advance_tnd)
    booking.advance_paid = True
    booking.status = "confirmed"
    db.session.commit()
    return True


@app.route("/booking/<int:booking_id>/payment", methods=["GET", "POST"])
@login_required("client")
def booking_payment(booking_id):
    booking = db.session.get(Booking, booking_id)
    if not booking or booking.client_id != session["user_id"]:
        return "Réservation introuvable", 404
    if booking.status == "pending_advance" and booking.created_at < datetime.utcnow() - timedelta(minutes=20):
        booking.status = "expired"
        db.session.commit()
    existing = PaymentSubmission.query.filter_by(booking_id=booking.id).order_by(PaymentSubmission.created_at.desc()).first()
    if request.method == "POST":
        if booking.status in ("cancelled", "completed", "expired") or booking.start_at <= tunis_now():
            flash("Cette réservation n'est plus payable.", "warning")
            return redirect(url_for("my_bookings"))
        if booking.advance_paid:
            flash("L'avance de cette réservation est déjà validée.", "info")
            return redirect(url_for("my_bookings"))
        if not flouci_credentials_ready():
            flash("Le paiement Flouci n'est pas encore configuré. Ajoutez les clés API dans les variables d'environnement.", "danger")
            return redirect(url_for("booking_payment", booking_id=booking.id))
        try:
            advance_amount = int(request.form.get("advance_amount", "20"))
        except (TypeError, ValueError):
            advance_amount = 0
        booking_total = booking.total_tnd or ((booking.field.price_tnd or 70) * booking.duration_hours)
        minimum_advance = min(20, booking_total)
        if advance_amount < minimum_advance or advance_amount > booking_total:
            flash(f"L'avance doit être comprise entre {minimum_advance} DT et {booking_total} DT.", "danger")
            return redirect(url_for("booking_payment", booking_id=booking.id))
        # Amounts are sent to Flouci in millimes: 1 TND = 1000 millimes.
        amount_millimes = advance_amount * 1000
        tracking_id = f"fb-{booking.id}-{uuid.uuid4().hex[:32]}"
        public_base = app.config["PUBLIC_BASE_URL"].rstrip("/")
        if not public_base.startswith("https://"):
            flash("Configurez PUBLIC_BASE_URL avec une adresse HTTPS publique pour activer Flouci.", "danger")
            return redirect(url_for("booking_payment", booking_id=booking.id))
        booking.created_at = datetime.utcnow()  # renew the 20-minute pending hold while checkout is initiated
        submission = PaymentSubmission(
            booking_id=booking.id, method="Flouci", transaction_reference=tracking_id,
            status="initiating", expected_amount_millimes=amount_millimes,
            developer_tracking_id=tracking_id,
        )
        db.session.add(submission)
        db.session.commit()
        payload = {
            "amount": str(amount_millimes),
            "developer_tracking_id": tracking_id,
            "accept_card": True,
            "success_link": f"{public_base}{url_for('flouci_return', booking_id=booking.id)}?tracking_id={tracking_id}",
            "fail_link": f"{public_base}{url_for('flouci_failed', booking_id=booking.id)}",
            "webhook": f"{public_base}{url_for('flouci_webhook')}",
            "webhook_version": 2,
            "session_timeout_secs": 1200,
        }
        try:
            response = requests.post(
                f"{app.config['FLOUCI_API_BASE']}/generate_payment",
                json=payload,
                headers={"Authorization": flouci_authorization(), "Content-Type": "application/json"},
                timeout=20,
            )
            response.raise_for_status()
            api_data = response.json()
            result = api_data.get("result") or {}
            if not result.get("success") or not result.get("payment_id") or not result.get("link"):
                raise ValueError("Réponse Flouci invalide")
            from urllib.parse import urlparse
            checkout_url = urlparse(result["link"])
            if checkout_url.scheme != "https" or checkout_url.hostname != "checkout.flouci.com":
                raise ValueError("Unexpected Flouci checkout URL")
            submission.flouci_payment_id = result["payment_id"]
            submission.status = "pending"
            db.session.commit()
            return redirect(result["link"])
        except (requests.RequestException, ValueError, KeyError) as exc:
            app.logger.exception("Unable to create Flouci payment")
            submission.status = "gateway_error"
            db.session.commit()
            flash("Impossible de créer le paiement Flouci. Réessayez plus tard.", "danger")
            return redirect(url_for("booking_payment", booking_id=booking.id))
    return render_template("payment.html", booking=booking, payment=existing,
                           flouci_ready=flouci_credentials_ready())


@app.route("/payment/flouci/return/<int:booking_id>")
@login_required("client")
def flouci_return(booking_id):
    booking = db.session.get(Booking, booking_id)
    if not booking or booking.client_id != session["user_id"]:
        return "Réservation introuvable", 404
    tracking_id = request.args.get("tracking_id", "")
    payment = PaymentSubmission.query.filter_by(booking_id=booking.id, method="Flouci", developer_tracking_id=tracking_id).first() if tracking_id else PaymentSubmission.query.filter_by(booking_id=booking.id, method="Flouci").order_by(PaymentSubmission.created_at.desc()).first()
    if payment and apply_verified_flouci_payment(payment):
        flash("Paiement confirmé par Flouci. Votre réservation est confirmée.", "success")
    else:
        flash("Retour de Flouci reçu, mais le paiement n'est pas encore confirmé. Consultez le statut dans quelques instants.", "warning")
    return redirect(url_for("booking_payment", booking_id=booking.id))


@app.route("/payment/flouci/failed/<int:booking_id>")
@login_required("client")
def flouci_failed(booking_id):
    booking = db.session.get(Booking, booking_id)
    if not booking or booking.client_id != session["user_id"]:
        return "Réservation introuvable", 404
    flash("Le paiement Flouci a été annulé ou a échoué. Votre réservation n'est pas confirmée.", "warning")
    return redirect(url_for("booking_payment", booking_id=booking.id))


def verify_flouci_v2_signature(raw_body, signature_header, private_token, tolerance_seconds=300):
    try:
        parts = {key.strip(): value.strip() for key, value in (item.split("=", 1) for item in signature_header.split(","))}
        timestamp, received = parts["t"], parts["v1"]
        if abs(time.time() - int(timestamp)) > tolerance_seconds:
            return False
        signed = timestamp.encode() + b"." + raw_body
        expected = hmac.new(private_token.encode(), signed, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, received)
    except (ValueError, KeyError, AttributeError):
        return False


@app.route("/webhooks/flouci", methods=["POST"])
def flouci_webhook():
    if not flouci_credentials_ready():
        return jsonify(error="gateway_not_configured"), 503
    signature = request.headers.get("X-Flouci-Signature", "")
    raw_body = request.get_data(cache=True)
    if not verify_flouci_v2_signature(raw_body, signature, app.config["FLOUCI_PRIVATE_KEY"]):
        return jsonify(error="invalid_signature"), 401
    event = request.get_json(silent=True) or {}
    event_id = event.get("event_id")
    payment_id = event.get("payment_id")
    tracking_id = event.get("developer_tracking_id")
    if (not event_id or not payment_id or not tracking_id or
            event.get("event") not in ("payment.succeeded", "payment.failed") or
            request.headers.get("X-Flouci-Event", event.get("event")) != event.get("event")):
        return jsonify(error="invalid_event"), 400
    duplicate = PaymentSubmission.query.filter_by(event_id=event_id).first()
    if duplicate:
        return jsonify(received=True, duplicate=True), 200
    payment = PaymentSubmission.query.filter_by(developer_tracking_id=tracking_id, flouci_payment_id=payment_id).first()
    if not payment:
        return jsonify(error="payment_not_found"), 404
    # Always query Flouci before acting on a signed notification. If the provider
    # has not reached a final state yet, return non-2xx so Flouci retries it.
    try:
        verification = flouci_verify_payment(payment_id)
    except requests.RequestException:
        db.session.rollback()
        return jsonify(error="verification_unavailable"), 503
    if not verification:
        return jsonify(error="verification_unavailable"), 503
    provider_status = verification.get("status")
    if provider_status in ("FAILURE", "EXPIRED", "SYSTEM_FAILURE"):
        payment.status = "failed"
        payment.event_id = event_id
        db.session.commit()
        return jsonify(received=True, paid=False), 200
    if provider_status != "SUCCESS":
        return jsonify(error="payment_not_final_yet"), 503
    try:
        paid = apply_verified_flouci_payment(payment, verification=verification)
    except requests.RequestException:
        db.session.rollback()
        return jsonify(error="verification_unavailable"), 503
    if not paid:
        if payment.status in ("amount_mismatch", "tracking_mismatch"):
            payment.event_id = event_id
            db.session.commit()
            return jsonify(received=True, paid=False, review_required=True), 200
        db.session.rollback()
        return jsonify(error="payment_verification_failed"), 503
    payment.event_id = event_id
    db.session.commit()
    return jsonify(received=True, paid=True), 200


@app.cli.command("create-admin")
def create_admin():
    """Create or promote an administrator account interactively."""
    import getpass
    email = input("Admin email: ").strip().lower()
    password = getpass.getpass("Admin password (12+ characters): ")
    if len(password) < 12:
        raise SystemExit("Password must be at least 12 characters.")
    user = Owner.query.filter_by(email=email).first()
    if user is None:
        name = input("Admin display name: ").strip() or "FootBook Admin"
        user = Owner(name=name, email=email, password_hash=generate_password_hash(password), role="admin", language="en")
        db.session.add(user)
    else:
        user.role = "admin"
        user.password_hash = generate_password_hash(password)
    db.session.commit()
    print("Administrator account created/updated.")

@app.route("/admin")
@login_required("admin")
def admin_dashboard():
    identities = OwnerIdentityVerification.query.filter_by(status="pending_review").order_by(OwnerIdentityVerification.created_at.asc()).all()
    contracts = ContractReview.query.filter(ContractReview.status.in_(["pending_admin_review", "needs_review"])).order_by(ContractReview.created_at.asc()).all()
    refunds = PaymentSubmission.query.filter_by(status="paid_needs_refund").order_by(PaymentSubmission.paid_at.desc()).all()
    payment_issues = PaymentSubmission.query.filter(PaymentSubmission.status.in_(["amount_mismatch", "tracking_mismatch"])).order_by(PaymentSubmission.created_at.desc()).all()
    return render_template("admin.html", identities=identities, contracts=contracts, refunds=refunds, payment_issues=payment_issues)

@app.route("/admin/identity/<int:record_id>/<document>")
@login_required("admin")
def admin_identity_file(record_id, document):
    record = db.session.get(OwnerIdentityVerification, record_id)
    filename = {"front": record.id_front_file, "back": record.id_back_file, "selfie": record.selfie_file}.get(document) if record else None
    if not filename:
        abort(404)
    from flask import send_from_directory
    return send_from_directory(os.path.join(app.config["UPLOAD_FOLDER"], "identity"), filename, as_attachment=True)

@app.route("/admin/identity/<int:record_id>/decision", methods=["POST"])
@login_required("admin")
def admin_identity_decision(record_id):
    record = db.session.get(OwnerIdentityVerification, record_id)
    if not record:
        abort(404)
    decision = request.form.get("decision")
    if decision not in ("verified", "rejected"):
        abort(400)
    record.status = decision
    record.reviewed_at = datetime.utcnow()
    record.notes = (request.form.get("notes", "")[:1000] or ("Verified by administrator." if decision == "verified" else "Rejected by administrator."))
    db.session.commit()
    flash("Identity review saved.", "success")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/contract/<int:review_id>/file")
@login_required("admin")
def admin_contract_file(review_id):
    review = db.session.get(ContractReview, review_id)
    if not review:
        abort(404)
    from flask import send_from_directory
    return send_from_directory(os.path.join(app.config["UPLOAD_FOLDER"], "contracts"), review.filename, as_attachment=True)

@app.route("/admin/contract/<int:review_id>/decision", methods=["POST"])
@login_required("admin")
def admin_contract_decision(review_id):
    review = db.session.get(ContractReview, review_id)
    if not review:
        abort(404)
    decision = request.form.get("decision")
    if decision not in ("matched", "rejected", "needs_review"):
        abort(400)
    review.status = decision
    review.details = request.form.get("notes", "")[:1000]
    db.session.commit()
    flash("Contract review saved.", "success")
    return redirect(url_for("admin_dashboard"))

@app.route("/owner/booking/<int:booking_id>/onsite-paid", methods=["POST"])
@login_required("owner")
def owner_mark_onsite_paid(booking_id):
    booking = db.session.get(Booking, booking_id)
    if not booking or not Field.query.filter_by(id=booking.field_id, owner_id=session["user_id"]).first():
        abort(404)
    if booking.status != "confirmed" or booking.start_at + timedelta(hours=booking.duration_hours) > tunis_now():
        flash("The booking must be completed before recording the on-site balance.", "warning")
    else:
        booking.onsite_paid = True
        booking.status = "completed"
        db.session.commit()
        flash("On-site balance recorded.", "success")
    return redirect(url_for("owner_dashboard"))

@app.route("/my-bookings")
@login_required("client")
def my_bookings():
    expire_pending_holds()
    bookings = Booking.query.filter_by(client_id=session["user_id"]).order_by(Booking.start_at.desc()).all()
    return render_template("bookings.html", bookings=bookings, now_local_key=tunis_now().strftime("%Y%m%d%H%M"))


@app.route("/booking/<int:booking_id>/cancel", methods=["POST"])
@login_required()
def cancel_booking(booking_id):
    expire_pending_holds()
    booking = db.session.get(Booking, booking_id)
    if not booking:
        return "Not found", 404
    if booking.client_id != session["user_id"]:
        if session.get("role") != "owner" or not Field.query.filter_by(id=booking.field_id, owner_id=session["user_id"]).first():
            return "Unauthorized", 403
    if booking.status in ("cancelled", "completed", "expired") or booking.start_at <= tunis_now():
        flash("Cette réservation ne peut plus être annulée.", "warning")
    else:
        booking.status = "cancelled"
        if booking.advance_paid:
            for payment in booking.payments:
                if payment.status == "paid":
                    payment.status = "paid_needs_refund"
        db.session.commit()
        flash("Réservation annulée. Tout paiement déjà encaissé a été signalé à l'administration pour examen du remboursement.", "success")
    return redirect(url_for("my_bookings") if session.get("role") == "client" else url_for("owner_dashboard"))


@app.route("/booking/<int:booking_id>/change", methods=["POST"])
@login_required("client")
def change_booking(booking_id):
    expire_pending_holds()
    booking = db.session.get(Booking, booking_id)
    if not booking or booking.client_id != session["user_id"]:
        return ({"fr": "Non autorisé", "ar": "غير مصرح", "en": "Unauthorized"}.get(session.get("language", "en"), "Unauthorized")), 403
    try:
        new_start = datetime.strptime(request.form["start"], "%Y-%m-%dT%H:%M")
        duration = int(request.form.get("duration", booking.duration_hours))
    except (ValueError, KeyError):
        flash("Nouvelle date invalide.", "danger")
        return redirect(url_for("my_bookings"))
    result = booking_agent.check_and_change(booking, new_start, duration, session.get("language", "en"))
    if result["ok"]:
        db.session.commit()
        flash("Réservation modifiée.", "success")
    else:
        flash(result["message"], "danger")
    return redirect(url_for("my_bookings"))


@app.route("/favorites")
@login_required("client")
def favorites():
    saved = Favorite.query.filter_by(owner_id=session["user_id"]).order_by(Favorite.created_at.desc()).all()
    fields = [item.field for item in saved if item.field and item.field.is_published]
    return render_template("favorites.html", fields=fields, favorite_ids={f.id for f in fields})


@app.route("/favorite/<int:field_id>", methods=["POST"])
@login_required("client")
def toggle_favorite(field_id):
    field = db.session.get(Field, field_id)
    if not field or not field.is_published:
        return jsonify(error="Terrain introuvable"), 404
    saved = Favorite.query.filter_by(owner_id=session["user_id"], field_id=field_id).first()
    if saved:
        db.session.delete(saved)
        db.session.commit()
        return jsonify(saved=False)
    db.session.add(Favorite(owner_id=session["user_id"], field_id=field_id))
    db.session.commit()
    return jsonify(saved=True)


@app.route("/api/fields/<int:field_id>/availability")
def field_availability(field_id):
    expire_pending_holds()
    field = db.session.get(Field, field_id)
    if not field or not field.is_published:
        return jsonify(error="Terrain introuvable"), 404
    date_value = request.args.get("date", "")
    try:
        day = datetime.strptime(date_value, "%Y-%m-%d").date()
        duration = int(request.args.get("duration", "1"))
        if duration < 1 or duration > 5:
            raise ValueError("duration out of range")
    except (ValueError, TypeError):
        return jsonify(error="Date ou durée invalide"), 400
    schedule = FieldAvailability.query.filter_by(field_id=field_id, weekday=day.weekday()).first()
    if not schedule:
        return jsonify(date=date_value, slots=[], closed=True)
    open_min = int(schedule.opens_at[:2]) * 60 + int(schedule.opens_at[3:])
    close_min = int(schedule.closes_at[:2]) * 60 + int(schedule.closes_at[3:])
    if close_min == 0:
        close_min = 24 * 60
    existing = Booking.query.filter(Booking.field_id == field_id,
        Booking.status.in_(["pending_advance", "confirmed"]),
        Booking.start_at >= datetime.combine(day, datetime.min.time()),
        Booking.start_at < datetime.combine(day + timedelta(days=1), datetime.min.time())).all()
    hold_cutoff = datetime.utcnow() - timedelta(minutes=20)
    existing = [b for b in existing if b.status == "confirmed" or b.created_at >= hold_cutoff]
    slots = []
    for minute in range(open_min, close_min - duration * 60 + 1, 30):
        start = datetime.combine(day, datetime.min.time()) + timedelta(minutes=minute)
        end = start + timedelta(hours=duration)
        if start <= tunis_now():
            continue
        if any(start < b.start_at + timedelta(hours=b.duration_hours) and b.start_at < end for b in existing):
            continue
        slots.append(start.strftime("%H:%M"))
    return jsonify(date=date_value, slots=slots, opens=schedule.opens_at, closes=schedule.closes_at)


@app.route("/field/<int:field_id>/review", methods=["POST"])
@login_required("client")
def submit_review(field_id):
    try:
        booking_id = int(request.form.get("booking_id", "0"))
        rating = int(request.form.get("rating", "0"))
    except ValueError:
        flash("Évaluation invalide.", "danger")
        return redirect(url_for("field_detail", field_id=field_id))
    booking = Booking.query.filter(Booking.id == booking_id, Booking.field_id == field_id, Booking.client_id == session["user_id"], Booking.status.in_(["confirmed", "completed"])).first()
    if not booking or booking.start_at + timedelta(hours=booking.duration_hours) > tunis_now() or rating not in range(1, 6) or Review.query.filter_by(booking_id=booking_id).first():
        flash("Vous pouvez évaluer uniquement un terrain réservé après votre créneau, une seule fois.", "warning")
    else:
        db.session.add(Review(booking_id=booking_id, field_id=field_id, client_id=session["user_id"], rating=rating, comment=request.form.get("comment", "").strip()[:1200]))
        db.session.commit()
        flash("Merci pour votre avis !", "success")
    return redirect(url_for("field_detail", field_id=field_id))


@app.route("/api/chat", methods=["POST"])
def chat():
    if rate_limited("chat", 30, 600):
        return jsonify(error="Assistant request limit reached. Try again shortly."), 429
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    if len(message) > 1200:
        return jsonify(error="Message is too long."), 400
    language = data.get("language") or session.get("language") or "en"
    if language not in ("en", "fr", "ar"):
        language = "en"
    if not message:
        empty_messages = {"en": "Message is empty", "fr": "Le message est vide", "ar": "الرسالة فارغة"}
        return jsonify(error=empty_messages[language]), 400
    history = data.get("history", [])
    published_fields = Field.query.filter_by(is_published=True).order_by(Field.created_at.desc()).limit(40).all()
    field_context = [{"name": f.name, "city": f.city, "sport": f.field_type, "price_per_hour": f.price_tnd or 70,
                     "capacity": f.capacity, "address": f.address or ""} for f in published_fields]
    answer = master_agent.respond(message, history=history, language=language, fields=field_context)
    return jsonify(answer=answer, mode="local")


@app.route("/uploads/fields/<path:filename>")
def uploaded_field(filename):
    from flask import send_from_directory
    # Re-check legacy files on read too: old versions may have accepted SVG/HTML
    # or misleading extensions before upload validation was added.
    if os.path.basename(filename) != filename:
        abort(404)
    extension = os.path.splitext(filename)[1].lower()
    expected_format = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}.get(extension)
    if not expected_format:
        abort(404)
    path = os.path.join(app.config["UPLOAD_FOLDER"], "fields", filename)
    try:
        with Image.open(path) as image:
            image.verify()
            if image.format != expected_format:
                abort(404)
    except (FileNotFoundError, UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        abort(404)
    return send_from_directory(os.path.join(app.config["UPLOAD_FOLDER"], "fields"), filename)


@app.route("/offline")
def offline_page():
    return render_template("offline.html")

@app.route("/sw.js")
def service_worker():
    from flask import send_from_directory, make_response
    response = make_response(send_from_directory(os.path.join(BASE_DIR, "static"), "sw.js"))
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response

@app.route("/health")
def health():
    return jsonify(status="ok", database="sqlite", offline_first=True, features=["favorites", "reviews", "availability_calendar", "owner_analytics", "gps_map", "i18n"])


@app.cli.command("send-reminders")
def send_reminders():
    """Queue reminders for bookings starting in about 24 hours."""
    now = tunis_now()
    window_start, window_end = now + timedelta(hours=23, minutes=50), now + timedelta(hours=24, minutes=10)
    bookings = Booking.query.filter(Booking.start_at >= window_start,
                                    Booking.start_at <= window_end,
                                    Booking.status == "confirmed").all()
    queued = 0
    for booking in bookings:
        existing_notice = Notification.query.filter_by(booking_id=booking.id, kind="reminder_24h").first()
        if existing_notice and existing_notice.status == "sent":
            continue
        client = db.session.get(Owner, booking.client_id)
        if not client:
            continue
        lang = client.language or "en"
        if lang == "fr":
            subject = "Rappel : votre réservation FootBook est demain"
            body = (f"Bonjour {client.name},\n\nRappel de votre réservation pour {booking.field.name}.\n"
                    f"Date : {booking.start_at:%d/%m/%Y à %H:%M}\nDurée : {booking.duration_hours} heure(s).\n"
                    f"Joueurs : {booking.players}\n\nÀ bientôt sur le terrain !\nFootBook")
        elif lang == "ar":
            subject = "تذكير: حجزك في FootBook غداً"
            body = (f"مرحباً {client.name}،\n\nهذا تذكير بحجزك في {booking.field.name}.\n"
                    f"التاريخ: {booking.start_at:%d/%m/%Y الساعة %H:%M}\nالمدة: {booking.duration_hours} ساعة.\n"
                    f"عدد اللاعبين: {booking.players}\n\nنراك في الملعب!\nFootBook")
        else:
            subject = "Reminder: your FootBook booking is tomorrow"
            body = (f"Hello {client.name},\n\nThis is a reminder for {booking.field.name}.\n"
                    f"Date: {booking.start_at:%d/%m/%Y at %H:%M}\nDuration: {booking.duration_hours} hour(s).\n"
                    f"Players: {booking.players}\n\nSee you on the pitch!\nFootBook")
        sent = _send_email(client.email, subject, body)
        if existing_notice:
            existing_notice.recipient, existing_notice.subject = client.email, subject
            existing_notice.body, existing_notice.status = body, "sent" if sent else "failed"
        else:
            db.session.add(Notification(booking_id=booking.id, kind="reminder_24h", recipient=client.email,
                                        subject=subject, body=body, status="sent" if sent else "failed"))
        queued += 1
    db.session.commit()
    print(f"{queued} rappel(s) traité(s). Configurez SMTP pour l'envoi réel.")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=os.environ.get("FLASK_DEBUG") == "1")
