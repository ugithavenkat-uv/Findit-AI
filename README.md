# FindIt AI — Intelligent Image-Based Lost & Found Management System for College Campuses

A complete, genuinely AI-powered Flask web application implementing the attached Software Requirements Specification (SRS v1.0). Students report lost/found items, receive up to five ranked AI matches based on **MobileNetV2 image embeddings** and **Sentence Transformers text embeddings**, submit private ownership claims, and collect items through an administrator-verified signed single-use QR handover.

---

## 1. Features (mapped to SRS)

| Area | Implemented requirements |
|---|---|
| Accounts | Student registration, separate admin login, Flask-Login sessions, scrypt salted password hashes, login lockout, password reset via time-limited email link, profile/password update, admin deactivation (FR-01..09) |
| Reporting | Lost (optional photo) and found (mandatory photo) forms, category/location lookups, private identifying details, EXIF-stripped validated images, generated filenames, single-use form tokens preventing double submission, duplicate warning confirmation, reference number, edit/withdraw (FR-10..19) |
| Discovery | Keyword search, type/category/location/date/status filters, newest/oldest sort, pagination, public-only item details, admin photo hiding for sensitive categories (FR-20..24) |
| AI Matching | MobileNetV2 1280-D + all-MiniLM-L6-v2 384-D embeddings loaded **once at startup**, cosine similarity, configurable weighted score `0.50 image + 0.35 text + 0.10 category + 0.05 location`, threshold 0.60, top 5, opposite-type/open/date-tolerance eligibility, per-user "Not my item" dismissal, model-versioned embeddings, save-and-retry on AI failure (FR-25..32, §7) |
| Notifications | In-app notifications + best-effort Flask-Mail email for matches, new claims, claim decisions, handover and expiry reminders; failed emails logged without cancelling actions (FR-47..51, Appendix A) |
| Claims | Category-specific private verification questions, private proof files, finder cannot self-claim, one active claim per student per item, atomic admin approval/rejection/info-request with mandatory rejection reason, only one approved claim per found item enforced by a database partial unique index (FR-33..41, BR-04) |
| QR Handover | Signed, single-use, no-PII QR token containing only claim ID, nonce and expiry; admin-only verification; reissue replaces prior token; records date/time/administrator; sets status to Returned; awards finder points once per returned item (FR-42..46, FR-64/65) |
| Administration | Live dashboard, Chart.js analytics, students/reports/claims management, categories/locations CRUD, match & duplicate reports, recovered items, append-only audit log (SQLite triggers), archive without deleting history, audited status corrections with reasons (FR-52..60) |
| Chatbot | Natural-language read-only search over public reports using the loaded Sentence Transformer; asks for category/location on broad queries; refuses private data and claim approval (FR-61..63) |
| Security | CSRF protection (Flask-WTF), parameterised SQLAlchemy queries, Jinja autoescaping + CSP, HttpOnly/SameSite/Secure cookies, 30-minute idle session timeout, server-side role & ownership checks, protected private file routes, environment variables for all secrets (NFR-05..13) |

---

## 2. Tech stack & dependencies explained

| Package | Purpose |
|---|---|
| `Flask==3.1.1` | Web framework, routing, Jinja2 templates, CLI |
| `Flask-SQLAlchemy==3.1.1` | ORM over SQLite with foreign keys enabled |
| `Flask-WTF==1.2.2` / `WTForms==3.2.1` / `email-validator==2.3.0` | Forms, field validation, CSRF protection |
| `Flask-Login==0.6.3` | Session-based authentication and role guards |
| `Flask-Mail==0.10.0` | SMTP email notifications and password reset links |
| `python-dotenv==1.1.1` | Loads secrets/config from `.env` |
| `Pillow==11.3.0` | Image content verification, EXIF orientation and metadata stripping |
| `numpy==2.2.6` | Vector storage and cosine similarity |
| `torch==2.6.0+cpu` / `torchvision==0.21.0+cpu` | Pretrained MobileNetV2 (CPU-only wheels; smaller than CUDA builds) |
| `sentence-transformers==3.4.1` / `transformers==4.51.3` | `all-MiniLM-L6-v2` 384-D sentence embeddings |
| `qrcode[pil]==8.2` | QR PNG generation for signed handover links |
| `pytest==8.4.1` | Automated unit, integration and security tests |
| `waitress==3.0.2` | Production-grade WSGI server for Windows (optional) |

Chart.js 4.4.7 is loaded from jsDelivr in the analytics page (CSP allows that origin).

---

## 3. Windows setup (VS Code, Python 3.11–3.13)

```powershell
# 1. Open this folder in VS Code and open a PowerShell terminal
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# If PowerShell blocks scripts, run once:
# Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

# 2. Install pinned dependencies (CPU PyTorch ~200 MB)
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

# 3. Create your local environment file with random secrets
Copy-Item .env.example .env
python -c "import secrets,pathlib; p=pathlib.Path('.env'); t=p.read_text(); t=t.replace('replace-with-a-long-random-secret',secrets.token_hex(32)).replace('replace-with-another-long-random-secret',secrets.token_hex(32)); p.write_text(t)"
# Edit .env: set APP_BASE_URL=http://127.0.0.1:5000 and optionally SMTP settings.

# 4. Apply version-controlled migrations and seed default categories/locations
flask --app run db-upgrade
flask --app run seed

# 5. Create an administrator (NEVER possible through public registration)
$env:ADMIN_NAME='Campus Admin'
$env:ADMIN_EMAIL='admin@campus.edu'
$env:ADMIN_PASSWORD='ChooseAStrongAdminPassword!'
flask --app run create-admin
Remove-Item Env:\ADMIN_PASSWORD

# 6. Optional: load realistic demo students and reports (genuine AI embeddings)
flask --app run seed-demo

# 7. Start the local development server
python run.py
```

Open **http://127.0.0.1:5000** in Chrome/Edge/Firefox.
- Laptop LAN / Android phone on the same Wi‑Fi: **http://<YOUR_IPV4>:5000** (`python run.py` binds `0.0.0.0:5000`; find IPv4 with `ipconfig` and allow Python through Windows Firewall on Private networks).
- Health check: **http://127.0.0.1:5000/health**
- Admin portal: **http://127.0.0.1:5000/admin/login**
- Demo students (created by `seed-demo`): `aarav@campus.edu`, `priya@campus.edu`, `rohan@campus.edu` — password `DemoPass12345!`

For **full Windows local-network, Git, Render HTTPS deployment, persistent disk, backup/restore, and data migration instructions**, see **[DEPLOYMENT.md](DEPLOYMENT.md)**. Production uses `gunicorn --config gunicorn.conf.py run:app` with `FLASK_CONFIG=production`, `PORT` from the host, and SQLite/uploads on `/data`.

For a production-style Windows deployment with Waitress:
```powershell
python -m waitress --host=0.0.0.0 --port=8000 --app-factory=create_app --call run:app
```
Set `SECRET_KEY`, `QR_SIGNING_KEY`, `APP_BASE_URL` and `SESSION_COOKIE_SECURE=true` (behind HTTPS) in `.env`, and set `FLASK_DEBUG=0`.

---

## 4. Project structure

```
run.py                      Development entry point
config.py                   Environment-driven configuration (AI weights, expiry, security)
requirements.txt            Pinned dependencies
.env.example                Environment template
migrations/
  manager.py                Versioned SQL migration runner (schema_migrations + checksums)
  generate_initial.py       Regenerates 001 from SQLAlchemy metadata
  versions/001_initial_schema.sql
app/
  __init__.py               Application factory; AI models loaded once; error/timeout handlers
  extensions.py             Shared db, csrf, mail, login_manager
  models.py                 Normalized SQLAlchemy schema + append-only audit triggers
  ai/                       engine.py, image.py, text.py, scoring.py
  auth/                     routes.py, forms.py, service.py
  reports/                  routes.py, forms.py, service.py
  matching/                 routes.py, service.py
  claims/                   routes.py, forms.py, service.py, handover_service.py
  admin/                    routes.py, forms.py, service.py
  notifications/            routes.py, service.py
  chatbot/                  routes.py, service.py
  services/                 uploads.py, audit.py, lifecycle.py, task_service.py
  utils/decorators.py       admin_required, student_required
  templates/, static/       Jinja templates, CSS, JS
  cli.py, cli_extra.py      CLI commands
tests/                      pytest suite
uploads/{public,private,tmp}/   Local image/proof storage
instance/findit.db          SQLite database (created by db-upgrade)
backups/                    Timestamped database + uploads backups
```

---

## 5. Database design (SRS §8)

Tables: `users`, `categories`, `locations`, `reports`, `report_images`, `embeddings`, `matches`, `match_dismissals`, `claims`, `claim_evidence`, `handovers`, `notifications`, `status_history`, `audit_logs`, `reward_points`, `schema_migrations`.

Key integrity rules:
- `PRAGMA foreign_keys=ON` on every SQLite connection.
- Partial unique index `uq_one_approved_claim_per_found ON claims(found_report_id) WHERE status = 'Approved'` (BR-04).
- Unique `(report_id, kind, model_version)` on `embeddings` so model upgrades re-index cleanly.
- Unique `(match_id, user_id)` on `match_dismissals` for per-user dismissal.
- `BEFORE UPDATE` / `BEFORE DELETE` triggers on `audit_logs` enforce append-only logging.
- Every status transition inserts a `status_history` row in the same transaction (BR-08).

**Ambiguities resolved explicitly** (documented before implementation): withdrawal sets `status='Closed'` with `is_withdrawn=1`; admin approval sets `Verified` on the found report and any linked lost report; defaults from SRS §6/Appendix C (60-day expiry, 1-year retention, 0.60 threshold, stated weights, 0.50 image/0.35 text/0.10 category/0.05 location) are configurable in `config.py` and `.env`; `match_dismissals` supplements `matches.is_dismissed` to satisfy per-user dismissal.

---

## 6. Scheduled tasks, backups and restore

```powershell
# Run all maintenance: 7-day expiry reminders, auto-expiry, AI retries, archiving, backup
flask --app run tasks --job all

# Individual jobs: reminders | retry-ai | archive | backup
flask --app run tasks --job backup
```

**Daily Windows Task Scheduler setup**: create a Basic Task running daily with action
`Start a program`: `C:\...\New folder\.venv\Scripts\flask.exe`, arguments `--app run tasks --job all`, start in the project folder. Ensure `.env` is present so the same database is used.

**Backup & restore (SRS §8.4, TC-16)**: the backup job uses SQLite's online backup API and copies `uploads/` together into `backups\<UTC timestamp>\`. To restore, stop the server, copy `findit.db` over `instance/findit.db` and `uploads/` over the project `uploads/`, then start the server and verify counts in `/admin/analytics`.

---

## 7. AI evaluation (SRS §7.5)

Model weights download on first startup into the PyTorch/Hugging Face cache (Internet required once; afterwards offline). Both models are loaded once in `create_app()` and stored in `app.extensions['ai_engine']`.

To measure matching quality on your own labelled dataset of **at least 100 real campus pairs** (different phones, angles and lighting, plus unrelated items), prepare a CSV with columns:

```
lost_image,lost_title,lost_description,found_image,found_title,found_description,is_same
```

Then run:
```powershell
flask --app run evaluate-matching path\to\pairs.csv
```
This reports true-pair rate above threshold, unrelated-pair false-positive rate and matching time. Top-5/rank-1 recall against a full candidate pool and the 50-concurrent-user / 5-second benchmarks must be measured on your campus hardware and real dataset; they are **not fabricated** in this project. `seed-demo` uses synthetic illustrations for workflow demonstration only — not a substitute for real photo evaluation.

---

## 8. Testing

```powershell
.\.venv\Scripts\Activate.ps1
python -m pytest -q
```

The suite covers: duplicate registration (TC-01), role/access denial (TC-02), valid report & reference (TC-03), disguised non-image rejection (TC-04), double submit (TC-05), private-data isolation (TC-06), AI eligibility/scoring/dismissal/failure retry (TC-07/08/14), finder self-claim (TC-09), rejection reason (TC-10), one approved claim (TC-11), QR reuse (TC-12), email failure isolation (TC-13), audited status corrections (TC-15), append-only audit triggers, analytics from live DB, chatbot privacy safety, and backup creation.

---

## 9. Known limitations (honest disclosure)

- MobileNetV2 pretrained on general images can confuse identical mass-produced items (water bottles, earphones); vague descriptions and poor lighting lower accuracy. Administrator verification remains compulsory (SRS §7.6).
- SRS §7.5 targets (≥80% top-5 recall, ≥60% rank-1, ≤20% unrelated above threshold, <5 s for 1,000 reports) and NFR-01..04 require a real campus dataset and load testing to measure; synthetic demo images are not valid evaluation data.
- Email notifications require configured SMTP credentials in `.env`; when unconfigured, email status is recorded as `skipped` and in-app notifications still work (FR-51).
- OS-level daily scheduling and HTTPS termination are deployment configuration (Windows Task Scheduler / reverse proxy); the application provides the CLI command and secure-cookie flags.
