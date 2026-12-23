"""
Product Catalog - Export Service
Handles CSV (UTF-8 BOM, RFC 4180), styled Excel (.xlsx via openpyxl), and JSON exports
with Spreadsheet Formula / DDE Injection mitigation across every exported cell.
"""
import csv
import io
import json
import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from services.security_service import sanitize_csv_cell, sanitize_hex_color


def _format_product_export_row(p: dict) -> list:
    features = p.get("features", [])
    feat_str = "\n".join(f"• {f}" for f in features) if isinstance(features, list) else str(features or "")

    specs = p.get("specifications", {})
    specs_str = "\n".join(f"{k}: {v}" for k, v in specs.items()) if isinstance(specs, dict) else str(specs or "")

    usp = p.get("selling_points", [])
    usp_str = "\n".join(f"✓ {u}" for u in usp) if isinstance(usp, list) else str(usp or "")

    tags = p.get("tags", [])
    tags_str = ", ".join(tags) if isinstance(tags, list) else str(tags or "")

    conf = p.get("confidence_score")
    conf_str = f"{round(float(conf) * 100)}%" if isinstance(conf, (int, float)) and conf > 0 else "—"

    verified_label = "Verified" if p.get("is_verified") else "Needs Review"

    return [
        p.get("id", ""),
        p.get("product_name", ""),
        p.get("brand", ""),
        p.get("model", "") or "",
        p.get("category", ""),
        p.get("price", ""),
        p.get("dimensions", ""),
        p.get("status", "active"),
        verified_label,
        conf_str,
        p.get("short_description", ""),
        feat_str,
        specs_str,
        usp_str,
        tags_str,
        p.get("seo_title", ""),
        p.get("seo_description", ""),
        p.get("image_path", ""),
        p.get("created_at", ""),
        p.get("updated_at", ""),
    ]


EXPORT_HEADERS = [
    "ID", "Product Name", "Brand", "Model", "Category", "Price", "Dimensions",
    "Status", "Verification", "AI Confidence", "Short Description", "Features",
    "Specifications", "Selling Points", "Tags", "SEO Title", "SEO Description",
    "Image Path", "Created At", "Updated At"
]


def export_products_csv(products: list) -> bytes:
    """Exports products to RFC 4180 CSV with UTF-8 BOM and formula injection protection."""
    output = io.StringIO()
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(EXPORT_HEADERS)

    for p in products:
        raw_row = _format_product_export_row(p)
        writer.writerow([sanitize_csv_cell(cell) for cell in raw_row])

    return output.getvalue().encode("utf-8-sig")


def export_products_excel(products: list, branding: dict = None) -> bytes:
    """
    Exports products to a styled multi-sheet Excel (.xlsx) workbook with Summary Analytics,
    auto-sized columns, frozen header row, auto-filter, and formula-injection sanitization.
    """
    brand_cfg = branding or {}
    company_name = str(brand_cfg.get("company_name") or "Product Catalog")
    brand_hex = sanitize_hex_color(brand_cfg.get("brand_color"), "#1e3a8a").lstrip("#").upper()

    wb = Workbook()

    # Sheet 1: Catalog Items
    ws = wb.active
    ws.title = "Catalog Products"
    ws.views.sheetView[0].showGridLines = True

    header_fill = PatternFill(start_color=brand_hex, end_color=brand_hex, fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    alt_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    thin_side = Side(style="thin", color="CBD5E1")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ws.append(EXPORT_HEADERS)
    for col_idx in range(1, len(EXPORT_HEADERS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        cell.border = cell_border
    ws.row_dimensions[1].height = 26

    col_widths = [len(h) + 4 for h in EXPORT_HEADERS]

    for row_offset, p in enumerate(products, start=2):
        raw_row = _format_product_export_row(p)
        safe_row = []
        for idx, val in enumerate(raw_row):
            if idx == 0 and isinstance(val, int):
                safe_row.append(val)
            else:
                safe_val = sanitize_csv_cell(val)
                safe_row.append(safe_val)
                first_line_len = max((len(line) for line in str(safe_val).splitlines()), default=0)
                col_widths[idx] = min(46, max(col_widths[idx], first_line_len + 3))

        ws.append(safe_row)
        is_alt = row_offset % 2 == 1
        max_lines = max((max(1, len(str(v).splitlines())) for v in safe_row), default=1)
        ws.row_dimensions[row_offset].height = min(140, max(20, max_lines * 14 + 4))
        for col_idx in range(1, len(EXPORT_HEADERS) + 1):
            c = ws.cell(row=row_offset, column=col_idx)
            c.font = Font(name="Calibri", size=10, color="0F172A")
            c.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            c.border = cell_border
            if is_alt:
                c.fill = alt_fill

    for col_idx, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = max(10, width)

    ws.freeze_panes = "A2"
    if products:
        last_col = get_column_letter(len(EXPORT_HEADERS))
        ws.auto_filter.ref = f"A1:{last_col}{len(products) + 1}"

    # Sheet 2: Executive Summary
    summary = wb.create_sheet(title="Catalog Summary")
    summary["A1"] = sanitize_csv_cell(f"{company_name} — Catalog Export Summary")
    summary["A1"].font = Font(name="Calibri", size=15, bold=True, color=brand_hex)
    summary["A2"] = f"Generated: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    summary["A2"].font = Font(name="Calibri", size=10, color="475569")

    verified_count = sum(1 for p in products if p.get("is_verified"))
    brands = sorted({str(p.get("brand") or "").strip() for p in products if p.get("brand") and p.get("brand") != "Unspecified"})
    categories_map = {}
    for p in products:
        cat = str(p.get("category") or "General")
        entry = categories_map.setdefault(cat, {"total": 0, "verified": 0})
        entry["total"] += 1
        if p.get("is_verified"):
            entry["verified"] += 1

    metrics = [
        ("Total Products Exported", len(products)),
        ("Manually Verified Products", verified_count),
        ("Pending Verification", len(products) - verified_count),
        ("Distinct Brands", len(brands)),
        ("Distinct Categories", len(categories_map)),
    ]
    for idx, (label, val) in enumerate(metrics, start=4):
        summary.cell(row=idx, column=1, value=label).font = Font(name="Calibri", size=10, bold=True)
        summary.cell(row=idx, column=2, value=val).font = Font(name="Calibri", size=10)

    cat_start = 11
    for c_idx, title in enumerate(("Category", "Products", "Verified"), start=1):
        hc = summary.cell(row=cat_start, column=c_idx, value=title)
        hc.fill = header_fill
        hc.font = header_font
        hc.border = cell_border

    for offset, (cat, counts) in enumerate(sorted(categories_map.items()), start=1):
        r = cat_start + offset
        summary.cell(row=r, column=1, value=sanitize_csv_cell(cat)).border = cell_border
        summary.cell(row=r, column=2, value=counts["total"]).border = cell_border
        summary.cell(row=r, column=3, value=counts["verified"]).border = cell_border

    summary.column_dimensions["A"].width = 36
    summary.column_dimensions["B"].width = 18
    summary.column_dimensions["C"].width = 18

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def export_products_json(products: list, branding: dict = None) -> str:
    """Exports products as formatted JSON feed with catalog metadata."""
    brand_cfg = branding or {}
    payload = {
        "catalog_name": brand_cfg.get("company_name") or "Product Catalog",
        "export_timestamp": datetime.datetime.now().isoformat(),
        "total_items": len(products),
        "products": products,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)
