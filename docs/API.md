# Catalog Studio API Reference

All API routes return JSON and enforce opaque `HttpOnly` session cookies plus `X-CSRF-Token` and `Origin` validation on state-changing requests (`POST`, `PUT`, `DELETE`).

## Authentication (`/api/auth`)
- `GET /api/auth/me` — Current session summary & CSRF token.
- `POST /api/auth/register` — Create a `user` account (public registration never permits `admin`).
- `POST /api/auth/login` — Authenticate and issue rotated session cookie.
- `POST /api/auth/logout` — Revoke current session.
- `POST /api/auth/forgot-password` — Generate time-limited password reset token.
- `POST /api/auth/reset-password` — Reset password using email + token.
- `POST /api/auth/change-password` — Change password for signed-in user.

## AI Product Generation (`/api/ai`)
- `POST /api/ai/upload-image` — Multipart `image` upload (`PNG`, `JPG`, `JPEG`, `WEBP`), EXIF scrubbing, WebP optimization.
- `GET /api/ai/progress/<job_id>` — Live 10-stage research pipeline progress polling endpoint.
- `POST /api/ai/generate` — Identify commercial product via Vision + OCR, search official/retailer sources (`Tavily`/`Brave`/`SerpAPI`/Gemini `google_search` grounding + Wikipedia/Wikidata/OpenFoodFacts fallback), evaluate match confidence (`HIGH`/`MEDIUM`/`LOW`, candidate selection or manual recovery), research official specs + brand-claimed features + Indian retailer INR pricing, and verify sources (or run generic fallback for unbranded items).
- `POST /api/ai/regenerate-section` — Regenerate a single section (`basic`, `description`, `attributes`, `seo`) while preserving unrelated manual edits.

## My Catalog (`/api/products`)
- `GET /api/products` — Paginated list of the current user's products (`search`, `category`, `status`, `sort`, `page`, `per_page`).
- `GET /api/products/categories` — Distinct categories for the current user's catalog.
- `POST /api/products` — Save a new product record (`draft` or `completed`).
- `GET /api/products/<id>` — Retrieve single owned product.
- `PUT /api/products/<id>` — Update owned product.
- `POST /api/products/<id>/duplicate` — Duplicate owned product as a draft.
- `DELETE /api/products/<id>` — Delete owned product.

## Exports (`/api/export`)
- `GET /api/export/csv` — UTF-8 BOM CSV with formula-injection protection (`ids`, `fields`).
- `GET /api/export/xlsx` — Styled Excel workbook (`ids`, `fields`).
- `GET /api/export/json` — Structured JSON feed (`ids`, `fields`).
- `GET /api/export/pdf` — Multi-product PDF catalog (`ids`).
- `GET /api/export/pdf/<id>` — Single-product PDF sheet.

## Administrator Console (`/api/admin`, Admin Role Only)
- `GET /api/admin/overview` — KPI totals + generation activity series (`days=7|30` or `start` & `end`).
- `GET /api/admin/users` — Searchable user directory with generation counts and limits.
- `PUT /api/admin/users/<id>` — Update user `role`, `is_active`, or `generation_limit`.
- `GET /api/admin/products` — Cross-user catalog oversight (`user_id`, `category`, `status`, `search`).
- `DELETE /api/admin/products/<id>` — Remove invalid product record.
- `GET /api/admin/logs` — Paginated AI generation telemetry (`status`, `page`).
- `GET /api/admin/settings` / `PUT /api/admin/settings` — Read/update app name, default model, upload limits, and user quotas.

## Health Checks
- `GET /healthz` — Basic process liveness check (`200 ok`).
- `GET /readyz` — SQLite readiness check (`200 ready` / `503 unavailable`).
