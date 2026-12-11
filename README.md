# Product Catalog Studio

Flask application that turns a product image or text brief into an editable catalog draft and exports PDF, CSV or JSON.

[Hosted demo](https://product-management-ochre-eight.vercel.app) · [Two-minute walkthrough](docs/DEMO.md) · [Validation notes](docs/VALIDATION.md)

The hosted demo may run an older revision. Screenshots show the local application with synthetic product fixtures.

| Catalog | Editor studio | Mobile catalog |
|---|---|---|
| ![Catalog](docs/screenshots/review-catalog.png) | ![Editor studio](docs/screenshots/review-studio.png) | ![Mobile](docs/screenshots/review-mobile.png) |

## Implemented

- Flask/Jinja and JavaScript interface, SQLite persistence and role-gated CRUD.
- Pillow image integrity checks, orientation correction and image conversion.
- Optional Groq/Gemini image/text generation with a local draft fallback.
- Editable attributes, specifications and descriptions; ReportLab PDFs and CSV/JSON exports.
- Server-side sessions, CSRF checks, upload validation and role-denial tests.

## Demo and limitations

Bundled product records are synthetic examples; product claims and prices are not verified commercial specifications. AI output requires review. No extraction accuracy, latency, enterprise readiness or production certification is claimed.

`DEMO_MODE=true` seeds an empty database from `fixtures/demo_products.json` and creates known editor/admin demo accounts. It is off by default. Runtime databases, accounts and sessions are not included in this revision.

Serverless deployment uses temporary SQLite/upload storage. Data and sessions can disappear or differ across instances. Use durable shared storage before supporting real users. Background in-process workers are not a distributed job service. The checkout demonstration is not evidence of real gateway payment verification.

## Setup

Requirements: Python 3.12. No AI key is needed for local fallback drafts.

```bash
git clone https://github.com/suchit-goled/Product-Management.git
cd Product-Management
python -m venv .venv
source .venv/bin/activate
# Windows: .venv\Scripts\activate
pip install -r requirements-ci.txt
cp .env.example .env
```

Set a random `SECRET_KEY` using `python -c "import secrets; print(secrets.token_hex(32))"`. Set `DEMO_MODE=true` only for an isolated demonstration database. Optionally configure `GROQ_API_KEY` or `GEMINI_API_KEY` server-side.

```bash
python app.py
```

Open `http://127.0.0.1:5000`. For a non-demo admin account, run `python scripts/create_admin.py --username yourname --email you@example.com`; enter the password at the prompt.

## Tests

```bash
python -m unittest discover -s tests -v
```

The suite uses a disposable database and explicit demo fixtures. CI installs a tested dependency snapshot from `requirements-ci.txt`. See [validation notes](docs/VALIDATION.md).

## Architecture

`app.py`: HTTP routes; `database.py`: SQLite data layer; `config.py`: environment settings; `services/`: AI/image/export/session/queue helpers; `templates/` and `static/`: UI; `tests/`: tests. The older `my-project-folder/` tree is retained as historical code and is not the runtime entrypoint.

## My contribution and next steps

Built catalog ingestion, draft editing, persistence, export generation and frontend integration. Next: shared durable storage, real gateway integration if checkout is retained, and a larger annotated extraction evaluation. No license grant is claimed until a license is explicitly chosen.
