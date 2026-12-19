from flask_sqlalchemy import SQLAlchemy
from datetime import datetime

db = SQLAlchemy()

class Owner(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(180), unique=True, nullable=False)
    national_id = db.Column(db.String(40))
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="client")
    email_verified = db.Column(db.Boolean, nullable=False, default=True)
    language = db.Column(db.String(2), nullable=False, default="en")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class OwnerIdentityVerification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("owner.id"), nullable=False, unique=True)
    id_front_file = db.Column(db.String(255), nullable=False)
    id_back_file = db.Column(db.String(255), nullable=False)
    selfie_file = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(30), nullable=False, default="pending_review")
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    reviewed_at = db.Column(db.DateTime)


class Field(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("owner.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    field_type = db.Column(db.String(50), default="Football")
    city = db.Column(db.String(100), nullable=False)
    address = db.Column(db.String(250))
    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)
    length_m = db.Column(db.Float, nullable=False)
    width_m = db.Column(db.Float, nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    price_tnd = db.Column(db.Integer, default=70)
    photo = db.Column(db.String(255))
    description = db.Column(db.Text)
    is_published = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class ContractReview(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("owner.id"), nullable=False)
    filename = db.Column(db.String(255), nullable=False)
    extracted_text = db.Column(db.Text)
    status = db.Column(db.String(30), nullable=False)
    details = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Booking(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    field_id = db.Column(db.Integer, db.ForeignKey("field.id"), nullable=False)
    client_id = db.Column(db.Integer, db.ForeignKey("owner.id"), nullable=False)
    start_at = db.Column(db.DateTime, nullable=False)
    duration_hours = db.Column(db.Integer, nullable=False, default=1)
    players = db.Column(db.Integer, nullable=False)
    total_tnd = db.Column(db.Integer, default=70)
    advance_tnd = db.Column(db.Integer, default=20)
    remaining_tnd = db.Column(db.Integer, default=50)
    advance_paid = db.Column(db.Boolean, default=False)
    onsite_paid = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(30), default="pending_advance")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    field = db.relationship("Field", lazy=True)
    client = db.relationship("Owner", foreign_keys=[client_id], lazy=True)
    payments = db.relationship("PaymentSubmission", back_populates="booking", lazy=True, order_by="PaymentSubmission.created_at")

class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("booking.id"), nullable=False)
    kind = db.Column(db.String(40), nullable=False)
    recipient = db.Column(db.String(180))
    subject = db.Column(db.String(200))
    body = db.Column(db.Text)
    status = db.Column(db.String(20), default="queued")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class PaymentSubmission(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("booking.id"), nullable=False)
    method = db.Column(db.String(40), nullable=False)
    transaction_reference = db.Column(db.String(120), nullable=False)
    receipt_file = db.Column(db.String(255))
    status = db.Column(db.String(30), nullable=False, default="pending_review")
    flouci_payment_id = db.Column(db.String(120), unique=True)
    expected_amount_millimes = db.Column(db.Integer)
    developer_tracking_id = db.Column(db.String(120), unique=True)
    event_id = db.Column(db.String(120), unique=True)
    paid_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    booking = db.relationship("Booking", back_populates="payments", lazy=True)


class FieldAvailability(db.Model):
    """Weekly opening hours configured by the field owner (weekday: Monday=0)."""
    id = db.Column(db.Integer, primary_key=True)
    field_id = db.Column(db.Integer, db.ForeignKey("field.id"), nullable=False, index=True)
    weekday = db.Column(db.Integer, nullable=False)
    opens_at = db.Column(db.String(5), nullable=False)
    closes_at = db.Column(db.String(5), nullable=False)
    __table_args__ = (db.UniqueConstraint("field_id", "weekday", name="uq_field_weekday"),)


class Favorite(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("owner.id"), nullable=False, index=True)
    field_id = db.Column(db.Integer, db.ForeignKey("field.id"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    field = db.relationship("Field", lazy=True)
    __table_args__ = (db.UniqueConstraint("owner_id", "field_id", name="uq_favorite_owner_field"),)


class Review(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("booking.id"), nullable=False, unique=True, index=True)
    field_id = db.Column(db.Integer, db.ForeignKey("field.id"), nullable=False, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("owner.id"), nullable=False, index=True)
    rating = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    field = db.relationship("Field", lazy=True)
    client = db.relationship("Owner", lazy=True)
    booking = db.relationship("Booking", lazy=True)


class RateLimitHit(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ip_fingerprint = db.Column(db.String(64), nullable=False, index=True)
    category = db.Column(db.String(40), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)


class AppMigration(db.Model):
    key = db.Column(db.String(120), primary_key=True)
    applied_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
