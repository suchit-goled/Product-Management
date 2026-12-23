# Deployment, Operations & Recovery Guide

## 1. Environment Configuration

Copy/create `.env` inside `promothon-main/` (never commit `.env` to Git):

```env
# Required for production sessions & CSRF signing (64+ hex characters)
SECRET_KEY=replace_with_a_cryptographically_random_64_char_secret

# Primary Multimodal AI & Vision OCR
GEMINI_API_KEY=your_google_gemini_api_key
GEMINI_DEFAULT_MODEL=gemini-4-hydrogen
GEMINI_TIMEOUT_SECONDS=45

# Optional secondary vision/text fallback
GROQ_API_KEY=your_groq_api_key

# Optional Google Cloud Vision OCR (API key or service account JSON path)
GOOGLE_CLOUD_VISION_API_KEY=
# GOOGLE_APPLICATION_CREDENTIALS=/path/to/vision-service-account.json
VISION_OCR_TIMEOUT_SECONDS=15

# Persistence & Storage
DATABASE=products.db
UPLOAD_FOLDER=static/uploads
LOG_DIR=logs
MAX_BACKUP_RETENTION=15

# Optional Reverse Proxy / Production Host
TRUST_PROXY=false
ALLOWED_ORIGINS=https://your-domain.example
```

If `SECRET_KEY` is omitted during local development, `config.py` auto-generates and saves one into `.instance_secret` inside `promothon-main/`. In production (`FLASK_ENV=production` or `VERCEL=1`), always set `SECRET_KEY` explicitly via environment variables.

---

## 2. Running in Development

```bash
# From C:\promothon-main
.\.venv\Scripts\python.exe app.py
```

The root launcher [app.py](file:///C:/promothon-main/app.py) switches working directory cleanly to `promothon-main/` and starts Flask on `http://127.0.0.1:5000`.

---

## 3. Running in Production (WSGI)

On Linux/Unix hosts behind Nginx or Caddy:

```bash
cd promothon-main
export FLASK_ENV=production
export TRUST_PROXY=true
gunicorn --workers 2 --threads 4 --timeout 120 --bind 0.0.0.0:8000 app:app
```

Configure Nginx with `client_max_body_size 20M;` (to match Flask's `16MB` upload limit + overhead) and forward `Host`, `X-Forwarded-For`, and `X-Forwarded-Proto`.

Note on Vercel serverless (`vercel.json`): Vercel enforces a 250 MB bundle limit. `image_service.py` automatically degrades cleanly to Pillow-only processing if `opencv-python-headless` is excluded from serverless requirements, and `config.py` transparently routes SQLite/uploads to writable `/tmp` when `VERCEL=1`. For persistent production catalogs and uploaded images, deploy on a persistent VM, container volume, or managed disk host so `products.db`, `backups/`, `logs/`, and `static/uploads/` persist across restarts.

---

## 4. Database Migrations & Non-Destructive Schema Upgrades

`database.init_db()` runs idempotently at startup using SQLite WAL mode (`PRAGMA journal_mode=WAL`) and additive `ALTER TABLE` helpers (`_safe_add_columns`) so existing `products`, `users`, `orders`, `inquiries`, and `static/uploads/*` assets remain intact across version upgrades.

Key tables:
- `products`: catalog items, numeric `price_numeric` index, `status` (`active`/`draft`/`archived`), `image_hash`, `ocr_text`, `ocr_source`, `confidence_score`, `field_confidence`, `verified_fields`, `suggested_fields`, `is_verified`, `verified_by`, `verified_at`, `quality_score`, `quality_notes`.
- `product_history`: immutable audit trail of product creation, updates, taxonomy renames, and bulk actions.
- `catalog_settings`: persistent company branding and default PDF template settings.
- `users`, `sessions`, `rate_limits`, `cache_store`, `job_queue`, `email_outbox`, `orders`, `inquiries`.

---

## 5. Backup & Disaster Recovery

Manual or scheduled backups use SQLite's online backup API (`sqlite3.Connection.backup`) followed by `PRAGMA quick_check` integrity verification and automatic retention pruning (`MAX_BACKUP_RETENTION=15`).

CLI usage from `promothon-main/`:

```bash
# Create an immediate verified snapshot
python -m services.backup_service backup pre_release

# List available snapshots
python -m services.backup_service list

# Restore from a snapshot (creates a safety pre_restore snapshot automatically first)
python -m services.backup_service restore catalog_backup_pre_release_20261127_104500.db
```

Admins can also trigger and inspect backups from **Operations & Settings -> Snapshots & Backups** inside the web interface. Note that raw `.db` file HTTP download and remote HTTP restore are intentionally disabled for security.
