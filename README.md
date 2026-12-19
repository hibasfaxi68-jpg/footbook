# FootBook — field discovery and booking prototype

A Flask application for discovering sports fields, viewing weekly opening hours, reserving slots, owner identity/contract review, Flouci checkout, and an optional local Ollama assistant. It is a prototype, not a production-certified marketplace.

## 1. Install and run

Python 3.10+ is recommended.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env  # Windows; use cp on macOS/Linux
python app.py
```

Open `http://127.0.0.1:5000`. If `SECRET_KEY` is not set, the app creates a persistent random key at `instance/.secret_key`; back up that file along with the database. Demo venues are not created unless `SEED_DEMO=1` is explicitly set.

To fill an empty site with the sample catalogue (8 pitches across Tunisia, photos, opening hours and 10 reviews), run `python seed_demo.py` once. It does nothing when fields already exist. It prints the generated owner and player passwords one time. These are sample listings for demonstration: replace them with real verified venues before promoting the site to the public.

## 2. Roles and moderation

- Visitors can browse fields and try the rate-limited AI assistant.
- Clients can save fields, view availability, book, pay an advance, cancel eligible upcoming bookings, and review completed bookings.
- Owners submit identity images and a contract. An administrator must approve the identity and contract before a field can be published.
- Create the first administrator with `flask --app app create-admin`. Use a unique password of at least 12 characters.

## 3. Booking and pricing

- Owners set an hourly price for each field. Booking total = hourly price × selected duration (1–5 hours).
- The online advance is at least 20 DT, capped at the booking total. The remaining balance is due at the venue.
- Unpaid reservations hold a slot for 20 minutes; confirmed reservations do not expire automatically.
- Opening hours are weekly and same-day. A closing time of `00:00` means midnight at the end of that operating day. Overnight schedules such as 18:00–02:00 are not supported.
- Availability is checked in application code. Concurrent requests can still race; production needs PostgreSQL exclusion constraints or row-level locking and concurrency tests.

## 4. Flouci

Set `FLOUCI_PUBLIC_KEY`, `FLOUCI_PRIVATE_KEY`, and a public HTTPS `PUBLIC_BASE_URL`. Use Flouci test credentials before production. The current API v2 request and verification paths, Bearer credential format, webhook signature format, and response fields were checked against Flouci's current documentation. The app verifies status, exact amount, and developer tracking ID server-side before confirming a booking.

Flouci collects funds into the merchant account configured with Flouci. FootBook does not automatically split or transfer proceeds to field owners. Refund-required late payments and cancellations are surfaced in the admin review desk; actual refunds and owner settlements remain manual until an approved marketplace payout arrangement is implemented.

## 5. Optional AI assistant

Install Ollama separately and pull a model, for example:

```bash
ollama pull llama3.2:1b
ollama serve
```

The assistant receives the currently published field list and hourly prices, but not live slot availability. It must not be treated as the source of truth for bookings or payments. Slot availability and booking decisions remain server-side.

When Ollama is not reachable, the assistant uses a local fallback that answers from the same published field list (city, budget, format, booking steps) in EN, FR or AR. It never invents availability or confirms a booking.

## 6. Optional OCR

Install Tesseract and the French and Arabic language packs. PyMuPDF extracts text-layer PDFs; scanned PDFs fall back to OCR. An OCR name/ID match is only a preliminary signal: administrators must review the contract and identity documents manually.

## 7. PWA and offline behavior

The service worker is served from `/sw.js` with root scope. It caches versioned static assets and uses network-first navigation with a simple offline page. It deliberately does not cache authenticated pages, CSRF tokens, booking availability, or form submissions. An offline browser cannot confirm a reservation. Map tiles require an internet connection.

## 8. Security implemented in this update

- Persistent secret key; session cleared on login; CSRF protection on browser state changes.
- Database-backed rate limits for login, registration, password reset and public chat. IP addresses are stored only as keyed fingerprints.
- Security headers, friendly 400/404 pages, owner-scoped booking cancellation, one-use password reset tokens bound to the current password hash, and reset links built from `PUBLIC_BASE_URL` rather than the request Host header.
- Upload size limits, actual image/PDF content checks, random upload names, private identity/contract storage, and safe DOM text in map popups.
- Flouci signed webhook validation plus independent server-to-server verification and retry-safe event handling.

## 9. Known production blockers

- ID images, national ID values, and contract text are not encrypted at rest. Define retention/deletion, access audit, encryption/key management, and obtain Tunisian privacy/legal advice before collecting real documents.
- Booking overlap checks are not protected by database-level concurrency constraints.
- Email delivery is synchronous; use a queue/worker and avoid account-existence timing differences.
- Rate limits are persisted in SQLite, but high-traffic multi-worker deployment should move to PostgreSQL/Redis and apply proxy-aware IP handling.
- Hand-written SQLite schema additions remain; use Alembic migrations and back up before upgrades.
- Flouci webhook verification currently performs a provider request inline; move it to a durable queue/reconciliation worker to meet tight webhook response-time expectations. Test a real sandbox transaction and refund flow before accepting production payments.
- The app still needs production WSGI hosting, HTTPS/reverse-proxy configuration, backups, monitoring, log review, dependency scanning, accessibility testing, full Flask integration tests, and load/concurrency tests.
- Overnight opening hours, per-owner automated payouts, and full Flask-Babel localization are not implemented.

## 9b. Put it online

A public HTTPS link needs a host that can run Python and keep files (SQLite database, uploads). Freebuff Sites only serves static files and Workers, so it cannot run this Flask app.

- Quick temporary link from your computer: run `cloudflared tunnel --url http://127.0.0.1:5000` while `python app.py` runs. The link works only while the computer and the tunnel stay on.
- Lasting link on Render: push the project to a GitHub repository, then create a Blueprint on Render. `render.yaml` and `Procfile` are ready; the service is named `footbook` and its start command runs `seed_demo.py` first, so a fresh deploy gets the sample pitches when the database is empty. Set `PUBLIC_BASE_URL` to the public https URL. Render's free plan uses a temporary disk, so data resets on each restart or deploy; add a paid disk for the `instance` and `uploads` folders to keep bookings and files.
- Set `SECRET_KEY`, `COOKIE_SECURE=1`, and Flouci and mail values in the host's environment settings. Never commit `.env`.

## 9c. Merge with the FootBook platform build

The site name in the interface, page titles, emails, manifest and assistant is **FootBook**. The uploaded Next.js + PostgreSQL build (`footbook-ai-platform-development.zip`) needs Node.js and a PostgreSQL server. It was not run here. Its best working parts were merged into this Flask app instead:

- Sample catalogue: 8 fields, 3 owners, 2 players, opening hours and 10 reviews (`seed_demo.py`, photos in `seed_assets/fields/`).
- Homepage sections: real stats strip, city photo cards that filter the field grid, an assistant teaser with sample questions, and an owner call-to-action. All texts are translated in EN, FR and AR.
- Assistant fallback that answers from listed pitches when no AI model runs.
- CSP fix so OpenStreetMap map markers load on the public site.

Left out on purpose: the Three.js stadium intro and the FBX player model from the Next.js build. This site uses the MP4 opening film instead, with no WebGL on the page.

## 10. Tests

Run the pure booking-rule and OCR matching regression tests with:

```bash
python -m unittest discover -s tests -v
```

The Flask app's integration/browser suite still needs to be run in an environment with the requirements installed.


### Homepage opening film

The homepage opening is a looping goal film that plays automatically (muted, inline). `static/goal-story.js` steps the four story beats and the progress bar with the video time, pauses the film off-screen, and shows the paused poster with the first beat when the visitor prefers reduced motion. There is no WebGL, Three.js or model download on the page.

- `static/video/goal-film.mp4` — 15 s, 1280×720, 30 fps, H.264 (silent, fast start). Made from five football photos with slow zoom and pan moves and short fades between shots (about 3.6 s per photo). It follows the story beats in the overlay copy: pass, find the space, final run, goal, and win.
- `static/video/goal-poster.jpg` — poster shown while the video loads and for reduced-motion users.

The film follows the same four story beats as the overlay copy (pass, find the space, final run, goal). To replace the film, export an MP4 with the same path (H.264, `yuv420p`, fast start) and update `goal-poster.jpg` if the first shot changes. The service worker does not cache `/static/video/` so the browser can stream and seek it normally.
