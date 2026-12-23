# Product Catalog

[![Python 3.14](https://img.shields.io/badge/Python-3.14-blue.svg)](https://www.python.org/)
[![Flask 3.1](https://img.shields.io/badge/Flask-3.1-black.svg)](https://palletsprojects.com/p/flask/)
[![Google GenAI](https://img.shields.io/badge/Google%20GenAI-Gemini%204%20%2F%203.8-4285F4.svg)](https://ai.google.dev/)
[![OpenCV + Pillow](https://img.shields.io/badge/Vision-OpenCV%205%20%2B%20Pillow-5C3EE8.svg)](https://opencv.org/)
[![ReportLab 5.0](https://img.shields.io/badge/PDF-ReportLab%205.0-red.svg)](https://www.reportlab.com/)
[![OpenPyXL](https://img.shields.io/badge/Excel-OpenPyXL-217346.svg)](https://openpyxl.readthedocs.io/)

**Product Catalog (v2.4.0)** is an enterprise-ready, multimodal AI-powered product cataloging platform that transforms product photographs, packaging labels, and technical briefs into verified, structured e-commerce catalog entries and multi-format publications.

Built on Python, Flask, SQLite (WAL), Google Gemini Multimodal AI, Google Cloud Vision OCR (optional), OpenCV + Pillow image preprocessing, ReportLab, and OpenPyXL, it combines automated extraction with strict anti-hallucination validation, human verification workflows, taxonomy governance, and branded exports.

---

## Key Capabilities

- **Multimodal AI & Grounded OCR Pipeline**:
  - **OpenCV + Pillow Image Engine** (`services/image_service.py`): Validates images, scrubs EXIF/XMP metadata, computes perceptual sharpness/brightness/contrast quality metrics, applies CLAHE local contrast + unsharp-mask OCR preprocessing, deduplicates via SHA-256 `image_hash`, and stores WebP + JPEG assets.
  - **OCR Signal Extraction** (`services/ocr_service.py`): Supports Google Cloud Vision (`DOCUMENT_TEXT_DETECTION`, `LOGO_DETECTION`, `LABEL_DETECTION`) when configured, plus deterministic regex extraction for prices, model numbers, physical dimensions, capacities, and regulatory marks.
  - **Structured Gemini & Groq Extraction** (`services/gemini_service.py`, `services/groq_service.py`): Enforces Pydantic structured output with retries and model fallback, prevents fabricated regulatory certifications when ungrounded in OCR/brief text, separates `verified_fields` vs `suggested_fields`, and scores extraction confidence.
- **Full Product Lifecycle & Governance**:
  - Status lifecycle (`active`, `draft`, `archived`), AI confidence badges, manual reviewer verification toggles, duplicate detection by image hash / model / title, immutable field-level `product_history` audit trail, taxonomy (`category` / `brand`) browser and batch rename, and atomic bulk operations.
  - Server-side search, category/brand/status/verification filtering, numeric `price_numeric` sorting, and pagination (`/gw/catalog?paginated=1`).
- **Branded Multi-Format Catalog Publishing**:
  - **PDF Books & Spec Sheets**: ReportLab layouts in 3 selectable templates (`executive`, `technical`, `compact`), Letter/A4 paper sizes, category section dividers, custom company colors, and uploaded PNG/JPEG logo headers.
  - **Excel (`.xlsx`) Workbooks**: Styled multi-sheet workbooks (`Catalog Products` + `Catalog Summary`) with frozen headers, auto-filters, and formula-injection neutralization.
  - **CSV & JSON Feeds**: UTF-8 BOM CSV and structured headless-CMS JSON feeds.
- **Security & Operations**:
  - Opaque HMAC sessions with User-Agent binding, CSRF token + `Origin` enforcement, strict CSP, role-based access (`admin`, `editor`, `user`), admin user management, online SQLite backups with retention pruning, rotating file logs, `/healthz` + `/readyz` probes, and authenticated staff OpenAPI spec (`/api/openapi.json`).

---

## Repository Architecture

```text
promothon-main/
├── app.py                      # Main Flask application, RBAC, middleware & API endpoints
├── config.py                   # Environment config, limits, AI/OCR timeouts & paths
├── database.py                 # SQLite WAL persistence, non-destructive migrations & queries
├── products.db                 # Persistent SQLite catalog database
├── docs/
│   ├── API.md                  # Endpoint & payload reference
│   └── DEPLOYMENT.md           # Production, WSGI, backup & recovery guide
├── services/
│   ├── gemini_service.py       # Google GenAI structured extraction, retries & guardrails
│   ├── groq_service.py         # Groq Vision & text fallback extraction
│   ├── ocr_service.py          # Google Cloud Vision OCR + deterministic token parser
│   ├── image_service.py        # OpenCV quality metrics, OCR preprocessing & Pillow sanitizer
│   ├── pdf_service.py          # Multi-template ReportLab PDF generator
│   ├── export_service.py       # Styled Excel (.xlsx), CSV (UTF-8 BOM) & JSON serializers
│   ├── backup_service.py       # Verified SQLite online backups & retention CLI
│   ├── cache_service.py        # L1/L2 cache, sessions & rate limiter
│   ├── queue_service.py        # Persistent async job queue & email outbox
│   ├── worker_service.py       # Background worker pool
│   └── security_service.py     # CSRF, Luhn, pricing, hex/status & path safety
├── static/
│   ├── css/style.css           # Responsive SaaS design system
│   ├── js/app.js               # Catalog explorer, pagination, branding, checkout & auth UI
│   ├── js/editor.js            # Role-gated AI Studio, Review UI, Taxonomy, Branding & Bulk ops
│   ├── js/admin.js             # Role-gated Admin console (users, activity, outbox, backups)
│   └── uploads/                # Sanitized product images & branding logo storage
├── templates/                  # Jinja2 templates (index.html, 404.html, 500.html)
├── tests/
│   ├── test_product_catalog.py # Security, RBAC, CSRF, checkout & core CRUD suite
│   └── test_catalog_upgrades.py# AI/OCR, OpenCV, pagination, bulk, branding & Excel/PDF suite
├── upload.py / get.py / getspci.py / put_update.py / del.py / populate_images.py
└── requirements.txt
```

---

## Quick Start

1. **Install dependencies**:
   ```bash
   .\.venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. **Configure `.env`** inside `promothon-main/` (see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for all variables).
3. **Run the server**:
   ```bash
   python app.py
   ```
   Open `http://127.0.0.1:5000`.

4. **Run the full automated test suite**:
   ```bash
   cd promothon-main
   ..\.venv\Scripts\python.exe -m unittest discover -s tests -v
   ```

5. **CLI Backups & API Docs**:
   - See [docs/API.md](docs/API.md) for complete REST endpoint documentation (`GET /api/openapi.json` for staff).
   - See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for WSGI deployment and `python -m services.backup_service` recovery commands.
