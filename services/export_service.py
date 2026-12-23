"""
Product Catalog - Export Service
Supports CSV (UTF-8 BOM, RFC 4180), Excel (.xlsx via openpyxl), and JSON exports
with selectable field groups and Spreadsheet Formula Injection protection.
"""
import csv
import io
import json
import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from services.security_service import sanitize_csv_cell, sanitize_hex_color

FIELD_GROUPS = {
    "basic": [
        ("ID", lambda p: p.get("id", "")),
        ("Product Name", lambda p: p.get("product_name", "")),
        ("Product Title", lambda p: p.get("product_title") or p.get("product_name", "")),
        ("Category", lambda p: p.get("category", "")),
        ("Subcategory", lambda p: p.get("subcategory", "")),
        ("Brand", lambda p: p.get("brand", "")),
        ("Product Type", lambda p: p.get("product_type", "")),
        ("Model", lambda p: p.get("model") or ""),
        ("Status", lambda p: p.get("status", "completed")),
    ],
    "description": [
        ("Short Description", lambda p: p.get("short_description", "")),
        ("Detailed Description", lambda p: p.get("description", "")),
        ("Key Features", lambda p: "\n".join(p.get("features") or [])),
        ("Highlights", lambda p: "\n".join(p.get("selling_points") or [])),
        ("Benefits", lambda p: "\n".join(p.get("benefits") or [])),
        ("Use Cases", lambda p: "\n".join(p.get("use_cases") or [])),
    ],
    "attributes": [
        ("Color", lambda p: p.get("color", "")),
        ("Material", lambda p: p.get("material", "")),
        ("Pattern", lambda p: p.get("pattern", "")),
        ("Style", lambda p: p.get("style", "")),
        ("Shape", lambda p: p.get("shape", "")),
        ("Finish", lambda p: p.get("finish", "")),
        ("Specifications", lambda p: "\n".join(f"{k}: {v}" for k, v in (p.get("specifications") or {}).items())),
        ("Price", lambda p: p.get("price", "")),
        ("Dimensions", lambda p: p.get("dimensions", "")),
    ],
    "seo": [
        ("SEO Title", lambda p: p.get("seo_title", "")),
        ("Meta Description", lambda p: p.get("seo_description", "")),
        ("Search Keywords", lambda p: ", ".join(p.get("search_keywords") or [])),
        ("Tags", lambda p: ", ".join(p.get("tags") or [])),
        ("Image Alt Text", lambda p: p.get("image_alt_text", "")),
        ("URL Slug", lambda p: p.get("url_slug", "")),
        ("Image Path", lambda p: p.get("image_path", "")),
        ("Created At", lambda p: p.get("created_at", "")),
        ("Updated At", lambda p: p.get("updated_at", "")),
    ],
}


def resolve_export_columns(fields: list = None) -> list:
    if not fields:
        groups = ["basic", "description", "attributes", "seo"]
    else:
        groups = [g for g in fields if g in FIELD_GROUPS]
        if not groups:
            groups = ["basic", "description", "attributes", "seo"]
    cols = []
    for g in groups:
        cols.extend(FIELD_GROUPS[g])
    return cols


def export_products_csv(products: list, fields: list = None) -> bytes:
    cols = resolve_export_columns(fields)
    headers = [c[0] for c in cols]
    output = io.StringIO()
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(headers)

    for p in products:
        row = [sanitize_csv_cell(getter(p)) for _, getter in cols]
        writer.writerow(row)
    return output.getvalue().encode("utf-8-sig")


def export_products_excel(products: list, branding: dict = None, fields: list = None) -> bytes:
    brand_cfg = branding or {}
    app_name = str(brand_cfg.get("app_name") or brand_cfg.get("company_name") or "Catalog Studio")
    brand_hex = sanitize_hex_color(brand_cfg.get("brand_color"), "#18181b").lstrip("#").upper()

    cols = resolve_export_columns(fields)
    headers = [c[0] for c in cols]

    wb = Workbook()
    ws = wb.active
    ws.title = "Catalog Products"
    ws.views.sheetView[0].showGridLines = True

    header_fill = PatternFill(start_color=brand_hex, end_color=brand_hex, fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    alt_fill = PatternFill(start_color="F7F8FA", end_color="F7F8FA", fill_type="solid")
    thin_side = Side(style="thin", color="E5E7EB")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        cell.border = cell_border
    ws.row_dimensions[1].height = 26

    col_widths = [len(h) + 4 for h in headers]

    for row_offset, p in enumerate(products, start=2):
        safe_row = []
        for idx, (_, getter) in enumerate(cols):
            val = getter(p)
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
        for col_idx in range(1, len(headers) + 1):
            c = ws.cell(row=row_offset, column=col_idx)
            c.font = Font(name="Calibri", size=10, color="171717")
            c.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            c.border = cell_border
            if is_alt:
                c.fill = alt_fill

    for col_idx, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = max(10, width)

    ws.freeze_panes = "A2"
    if products:
        last_col = get_column_letter(len(headers))
        ws.auto_filter.ref = f"A1:{last_col}{len(products) + 1}"

    summary = wb.create_sheet(title="Export Summary")
    summary["A1"] = sanitize_csv_cell(f"{app_name} — Product Catalog Export")
    summary["A1"].font = Font(name="Calibri", size=14, bold=True, color=brand_hex)
    summary["A2"] = f"Generated: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    summary["A2"].font = Font(name="Calibri", size=10, color="737373")
    summary["A4"] = "Total Products Exported"
    summary["A4"].font = Font(name="Calibri", size=10, bold=True)
    summary["B4"] = len(products)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def export_products_json(products: list, branding: dict = None, fields: list = None) -> str:
    brand_cfg = branding or {}
    group_set = set(fields) if fields else {"basic", "description", "attributes", "seo"}
    items = []
    for p in products:
        entry = {"id": p.get("id")}
        if "basic" in group_set:
            entry.update({
                "product_name": p.get("product_name"),
                "product_title": p.get("product_title"),
                "category": p.get("category"),
                "subcategory": p.get("subcategory"),
                "brand": p.get("brand"),
                "product_type": p.get("product_type"),
                "model": p.get("model"),
                "status": p.get("status"),
            })
        if "description" in group_set:
            entry.update({
                "short_description": p.get("short_description"),
                "description": p.get("description"),
                "features": p.get("features", []),
                "selling_points": p.get("selling_points", []),
                "benefits": p.get("benefits", []),
                "use_cases": p.get("use_cases", []),
            })
        if "attributes" in group_set:
            entry.update({
                "color": p.get("color"),
                "material": p.get("material"),
                "pattern": p.get("pattern"),
                "style": p.get("style"),
                "shape": p.get("shape"),
                "finish": p.get("finish"),
                "specifications": p.get("specifications", {}),
                "price": p.get("price"),
                "dimensions": p.get("dimensions"),
            })
        if "seo" in group_set:
            entry.update({
                "seo_title": p.get("seo_title"),
                "seo_description": p.get("seo_description"),
                "search_keywords": p.get("search_keywords", []),
                "tags": p.get("tags", []),
                "image_alt_text": p.get("image_alt_text"),
                "url_slug": p.get("url_slug"),
                "image_path": p.get("image_path"),
                "created_at": p.get("created_at"),
                "updated_at": p.get("updated_at"),
            })
        items.append(entry)

    payload = {
        "application": brand_cfg.get("app_name") or "Catalog Studio",
        "generated_at": datetime.datetime.now().isoformat(),
        "total_products": len(items),
        "products": items,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)
