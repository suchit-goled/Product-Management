# Catalog Studio — AI Product Catalog Generator

A focused, production-ready web application for transforming product photos into structured, editable, export-ready product catalogs.

**Core Workflow:** `Upload Product Image -> AI Analysis -> Review & Edit -> Save -> Export`

## Key Capabilities
- **Focused Product Generation Workspace:** Split 40/60 desktop layout with drag-and-drop image upload, live upload progress, image zoom/replace/remove, scanning & skeleton animations, and sequential section reveal.
- **Commercial Product Identification & Live Research:** Identifies brand, model, variant, and barcode via Gemini Vision (`gemini-3.8-flash`, `gemini-3.5-flash-lite`, `gemini-4-hydrogen`, `gemini-4-carbon`) + OpenCV/OCR, searches online sources (`Tavily`, `Brave Search`, `SerpAPI`, Gemini `google_search` grounding, plus `OpenFoodFacts`/`Wikipedia`/`Wikidata` fallbacks), evaluates match confidence (`HIGH`/`MEDIUM`/`LOW`) with candidate selection, extracts category-specific specs & brand-claimed features, retrieves Indian retailer INR price comparisons, verifies source links, and switches to generic catalog mode for unbranded/custom items.
- **Targeted Editing & Section Regeneration:** Inline editing across Basic Info, Descriptions, Features/Highlights/Use Cases, Product Attributes, and SEO Metadata, with undo history, copy buttons, and single-section AI regeneration.
- **User Catalog & Multi-Format Exports:** Searchable, filterable, paginated `My Catalog` with grid/list views, duplication, multi-select export to **PDF**, **CSV**, **Excel (.xlsx)**, **JSON**, and clipboard.
- **Role-Separated Experiences:** Strict `USER` isolation (users manage only their own products) and a dedicated `ADMIN` Console (`Overview` with 7d/30d/custom activity chart, `User Management`, `Product Catalogs`, `AI Generation Logs`, `System Settings`).

## Project Structure
```
promothon-main/
├── app.py                  # Flask entry point, security headers, page routes
├── config.py               # Environment configuration & defaults
├── database.py             # SQLite WAL schema, migrations & queries
├── routes/                 # Focused Flask blueprints (auth, ai, products, export, admin)
├── services/               # AI (Gemini), OpenCV/OCR, Security, Cache, PDF & Export
├── static/
│   ├── css/style.css       # Editorial SaaS design system
│   └── js/                 # Modular page scripts (common, auth, workspace, catalog, account, admin)
├── templates/              # Jinja2 views (base, auth, workspace, catalog, account, admin)
└── tests/                  # End-to-end automated test suite
```

## Environment Setup
Create a `.env` file in `promothon-main/`:
```env
GEMINI_API_KEY=your_google_gemini_api_key
SECRET_KEY=your_long_random_secret_key
DATABASE=products.db
UPLOAD_FOLDER=static/uploads
```
Optional variables: `GOOGLE_CLOUD_VISION_API_KEY`, `TAVILY_API_KEY`, `BRAVE_SEARCH_API_KEY`, `SERPAPI_API_KEY`, `GEMINI_DEFAULT_MODEL`, `DEFAULT_USER_GENERATION_LIMIT`, `SEARCH_TIMEOUT_SECONDS`, `SPEC_CACHE_TTL_SECONDS`, `PRICE_CACHE_TTL_SECONDS`.

## Running Locally
```powershell
& "C:\promothon-main\.venv\Scripts\python.exe" C:\promothon-main\promothon-main\app.py
```
Open `http://127.0.0.1:5000` in your browser.

## Running Automated Tests
```powershell
Set-Location C:\promothon-main\promothon-main
& "C:\promothon-main\.venv\Scripts\python.exe" -m unittest discover -s tests -v
```
