# Product Catalog API Reference (v2.4.0)

All mutating endpoints (`POST`, `PUT`, `DELETE`) enforce same-origin `Origin`/`Referer` checks and require the `X-CSRF-Token` header sourced from `<meta name="csrf-token">`. Staff endpoints require an authenticated `editor` or `admin` session; operations endpoints require `admin`.

Every response includes `X-Request-ID` and `X-Response-Time-Ms` headers for request tracing.

An interactive machine-readable OpenAPI 3.0.3 schema is available to authenticated staff (`editor` / `admin`) at `GET /api/openapi.json`.

---

## 1. Health & Readiness

| Method | Path | Access | Description |
|---|---|---|---|
| `GET` | `/healthz` | Public | Minimal liveness probe (`{"status": "ok"}`), exposes zero secrets |
| `GET` | `/readyz` | Public | Database readiness check (`200 {"status": "ready"}` or `503 {"status": "degraded"}`) |
| `GET` | `/gw/admin/diagnostics` (`alias /api/health`) | Admin | Runtime dependency health, DB stats, and masked provider availability |

---

## 2. Authentication & Session Governance

| Method | Path | Access | Description |
|---|---|---|---|
| `POST` | `/gw/auth/register` | Public | Register a `viewer` account; enqueues verification email job |
| `POST` | `/gw/auth/login` | Public | Authenticate via username or email; rotates session cookie & CSRF token |
| `POST` | `/gw/auth/logout` | Authenticated | Revokes server session and clears cookie |
| `GET` | `/gw/auth/me` | Public | Returns active user summary (`authenticated: false` if anonymous) |
| `POST` | `/gw/auth/verify-email` | Authenticated | Verifies email OTP code |
| `POST` | `/gw/auth/resend-verification` | Authenticated | Dispatches a new verification OTP via email worker |
| `GET` | `/gw/admin/users` | Admin | Lists accounts (excluding password hashes) |
| `PUT` | `/gw/admin/users/<id>` | Admin | Updates user `role` (`admin`/`editor`/`viewer`) or `is_active` (self-demotion blocked) |

---

## 3. Catalog Discovery, Search & Lifecycle

| Method | Path | Access | Description |
|---|---|---|---|
| `GET` | `/gw/catalog` (`alias /products`) | Public / Staff | Lists catalog products. Supports `search`, `category`, `brand`, `sort` (`newest`, `oldest`, `price_asc`, `price_desc`, `name_asc`, `name_desc`, `confidence_desc`), `verified`, `status` (staff-only), `paginated=1`, `page`, `per_page` (`1..100`). Public requests return only `active` products without internal audit columns. |
| `GET` | `/gw/catalog/summary` | Public / Staff | Lightweight `{id, product_name, brand, price, image_path, status}` selector list. |
| `GET` | `/gw/catalog/item/<id>` (`alias /product/<id>`) | Public / Staff | Retrieves a single product (`404` for non-active items when unauthenticated). |
| `POST` | `/gw/catalog/item` (`alias /product`) | Editor / Admin | Creates a new catalog record and records a `created` event in `product_history`. |
| `PUT` | `/gw/catalog/item/<id>` (`alias /product/<id>`) | Editor / Admin | Updates product details, verification state, or status (`active`/`draft`/`archived`) with field-level audit logging. |
| `DELETE` | `/gw/catalog/item/<id>` (`alias /product/<id>`) | Editor / Admin | Deletes a product record and records deletion event in `product_history`. |
| `GET` | `/gw/catalog/item/<id>/history` | Editor / Admin | Returns audit timeline (`action`, `actor`, `summary`, `changes`, `created_at`). |
| `POST` | `/gw/catalog/duplicates` | Editor / Admin | Checks for duplicate products matching `image_hash`, `model`, or normalized `(brand, product_name)`. |
| `POST` | `/gw/catalog/bulk` | Editor / Admin | Atomic batch operations on `product_ids`: `set_status` (`active`/`draft`/`archived`), `verify`, `unverify`, `set_category`, `set_brand`, `delete`. |

---

## 4. AI Vision, OCR & Brief Extraction

| Method | Path | Access | Description |
|---|---|---|---|
| `POST` | `/gw/studio/upload` (`alias /upload`) | Editor / Admin | Multipart upload (`image`, `model`, `save_immediately=true\|false`). Runs Pillow sanitization & EXIF scrubbing, OpenCV quality scoring, barcode/QR detection, & CLAHE/unsharp OCR preprocessing, optional Google Cloud Vision OCR + deterministic token extraction (`models`, `prices`, `dimensions`, `barcodes`, `certifications`), Gemini (`gemini-4-hydrogen` / fallback chain) or Groq Vision structured extraction, anti-hallucination verification, duplicate checks, and saves when `save_immediately=true` (or returns `draft` when `false`). |
| `POST` | `/gw/studio/upload-asset` | Editor / Admin | Sanitizes & saves a product image asset (EXIF scrubbed, WebP+JPEG, quality + duplicate hash check) for manual product creation or image replacement. |
| `POST` | `/gw/studio/batch` | Editor / Admin | Multipart upload (`images[]`, `model`, `save_immediately`). Enqueues up to 10 product images onto the background worker `job_queue` (`202 Accepted` with `job_id` list). |
| `GET` | `/gw/jobs/<job_id>` | Editor / Admin | Returns background job execution state (`pending`/`processing`/`completed`/`failed`) and result payload. |
| `POST` | `/gw/studio/generate` (`alias /api/catalog/generate`) | Editor / Admin | Generates a structured catalog draft from `prompt` (plus optional `brand`, `category`, `price`, `model`) using Gemini or Groq with anti-hallucination and confidence scoring. |

---

## 5. Taxonomy & Company Branding

| Method | Path | Access | Description |
|---|---|---|---|
| `GET` | `/gw/taxonomy` | Public | Returns aggregated category and brand counts (plus verification/status totals). |
| `POST` | `/gw/taxonomy/rename` | Editor / Admin | Renames a `category` or `brand` (`kind`, `old_name`, `new_name`) across all matching products. |
| `GET` | `/gw/branding` | Public | Returns current company name, tagline, brand hex colors, footer text, logo URL, and default PDF template. |
| `POST` | `/gw/branding` | Editor / Admin | Updates branding settings used in the web UI, PDFs, and Excel cover sheet. |
| `POST` | `/gw/branding/logo` | Editor / Admin | Uploads & sanitizes a PNG/JPEG company logo stored locally in `static/uploads/` and updates branding. |

---

## 6. Multi-Format Exports

All list export endpoints honor filter params (`search`, `category`, `brand`, `sort`, `ids=1,2,3`). Unauthenticated callers only export `active` products.

| Method | Path | Access | Description |
|---|---|---|---|
| `GET` | `/export/pdf` | Public / Staff | Generates ReportLab catalog PDF (`template=executive\|technical\|compact`, `paper=letter\|a4`, `group_by_category=true\|false`). |
| `GET` | `/export/pdf/<id>` | Public / Staff | Generates a single-product specification sheet PDF (`template`, `paper`). |
| `GET` | `/export/xlsx` (`alias /export/excel`) | Public / Staff | Downloads styled multi-sheet Excel workbook (`Catalog Products` + `Catalog Summary`) via `openpyxl` with formula-injection neutralization. |
| `GET` | `/export/csv` | Public / Staff | Downloads UTF-8 BOM CSV with formula-injection protection. |
| `GET` | `/export/json` | Public / Staff | Downloads structured JSON feed including active branding metadata. |

---

## 7. Commerce, Inquiries & Operations

| Method | Path | Access | Description |
|---|---|---|---|
| `POST` | `/gw/checkout` | Authenticated | Server-priced order checkout with Luhn validation & async receipt email job. |
| `GET` | `/gw/orders` | Authenticated | Lists orders (`admin` sees all redacted summaries; buyers see own orders). |
| `POST` | `/gw/contact` | Public | Validates inquiry payload and dispatches acknowledgment email job. |
| `GET` | `/gw/admin/inquiries` | Admin | Views redacted customer inquiries. |
| `GET` | `/gw/admin/outbox` | Admin | Inspects sandboxed email outbox dispatch logs. |
| `GET` | `/gw/admin/activity` | Editor / Admin | Returns recent product audit log events. |
| `GET` / `POST` | `/gw/admin/backups`, `/gw/admin/backups/create` | Admin | Lists or triggers online SQLite snapshots with automatic retention pruning. |
