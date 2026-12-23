"""
Export Routes: CSV, Excel (.xlsx), JSON, and PDF Catalog / Product Sheets.
Strictly scoped to the authenticated user's products (or any if Admin).
Supports selective field groups (`fields=basic,description,attributes,seo`) and multi-ID selection.
"""
import io
from flask import Blueprint, g, jsonify, request, send_file
from werkzeug.utils import secure_filename

from config import Config
import database
from services.export_service import export_products_csv, export_products_excel, export_products_json
from services.pdf_service import generate_catalog_pdf, generate_single_product_pdf
from routes.helpers import can_access_product, login_required

export_bp = Blueprint("export_bp", __name__, url_prefix="/api/export")


def _parse_fields():
    raw = (request.args.get("fields") or "").strip()
    if not raw:
        return None
    return [f.strip().lower() for f in raw.split(",") if f.strip()]


def _collect_user_products():
    raw_ids = (request.args.get("ids") or "").strip()
    uid = None if g.current_user.get("role") == "admin" and request.args.get("scope") == "all" else g.current_user["id"]
    if raw_ids:
        id_list = [x.strip() for x in raw_ids.split(",") if x.strip().isdigit()]
        return database.get_products_by_ids(id_list, user_id=uid)
    res = database.get_products_paginated(
        user_id=uid,
        search=request.args.get("search"),
        category=request.args.get("category"),
        status=request.args.get("status"),
        sort=request.args.get("sort") or "newest",
        page=1,
        per_page=100,
    )
    return res["items"]


@export_bp.route("/csv", methods=["GET"])
@login_required
def export_csv():
    products = _collect_user_products()
    csv_bytes = export_products_csv(products, fields=_parse_fields())
    return send_file(
        io.BytesIO(csv_bytes),
        mimetype="text/csv",
        as_attachment=True,
        download_name="catalog_export.csv",
    )


@export_bp.route("/xlsx", methods=["GET"])
@login_required
def export_xlsx():
    products = _collect_user_products()
    settings = database.get_system_settings()
    xlsx_bytes = export_products_excel(products, branding=settings, fields=_parse_fields())
    return send_file(
        io.BytesIO(xlsx_bytes),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="catalog_export.xlsx",
    )


@export_bp.route("/json", methods=["GET"])
@login_required
def export_json():
    products = _collect_user_products()
    settings = database.get_system_settings()
    json_str = export_products_json(products, branding=settings, fields=_parse_fields())
    return send_file(
        io.BytesIO(json_str.encode("utf-8")),
        mimetype="application/json",
        as_attachment=True,
        download_name="catalog_export.json",
    )


@export_bp.route("/pdf", methods=["GET"])
@login_required
def export_pdf_catalog():
    products = _collect_user_products()
    settings = database.get_system_settings()
    template = request.args.get("template") or "executive"
    paper = request.args.get("paper") or "letter"
    pdf_bytes = generate_catalog_pdf(
        products,
        base_dir=Config.BASE_DIR,
        template=template,
        branding=settings,
        paper_size=paper,
        group_by_category=True,
    )
    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name="catalog_export.pdf",
    )


@export_bp.route("/pdf/<int:product_id>", methods=["GET"])
@login_required
def export_single_pdf(product_id):
    product = database.get_product_by_id(product_id)
    if not product:
        return jsonify({"success": False, "message": "Product not found."}), 404
    if not can_access_product(product, g.current_user):
        return jsonify({"success": False, "message": "Access denied."}), 403
    settings = database.get_system_settings()
    template = request.args.get("template") or "executive"
    paper = request.args.get("paper") or "letter"
    pdf_bytes = generate_single_product_pdf(
        product,
        base_dir=Config.BASE_DIR,
        template=template,
        branding=settings,
        paper_size=paper,
    )
    clean_name = secure_filename(product.get("product_name", "product"))[:32] or "product"
    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"{clean_name}_{product_id}.pdf",
    )
