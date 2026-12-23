"""
Administrator Routes:
- Overview KPIs & generation activity chart (7d / 30d / custom range)
- User management (search, activate/deactivate, usage limits, roles)
- Product catalog oversight across users
- AI Generation logs (sanitized; zero API keys or secrets)
- System settings
"""
from flask import Blueprint, g, jsonify, request
from config import Config
import database
from routes.helpers import admin_required, json_body

admin_bp = Blueprint("admin_bp", __name__, url_prefix="/api/admin")


@admin_bp.route("/overview", methods=["GET"])
@admin_required
def overview():
    stats = database.get_admin_overview_stats()
    days = int(request.args.get("days") or 7)
    start_date = request.args.get("start")
    end_date = request.args.get("end")
    series = database.get_generation_activity_series(days=days, start_date=start_date, end_date=end_date)
    return jsonify({
        "success": True,
        "stats": stats,
        "chart": series,
        "ai_configured": bool(Config.GEMINI_API_KEY and len(Config.GEMINI_API_KEY) > 10),
    }), 200


@admin_bp.route("/users", methods=["GET"])
@admin_required
def list_users():
    search = request.args.get("search") or ""
    users = database.list_users_admin(search=search)
    return jsonify({"success": True, "users": users}), 200


@admin_bp.route("/users/<int:user_id>", methods=["PUT"])
@admin_required
def update_user(user_id):
    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400
    res = database.update_user_admin(user_id, data, acting_admin_id=g.current_user["id"])
    return jsonify(res), 200 if res.get("success") else 400


@admin_bp.route("/products", methods=["GET"])
@admin_required
def list_all_products():
    user_id_raw = request.args.get("user_id")
    user_id = int(user_id_raw) if user_id_raw and str(user_id_raw).isdigit() else None
    data = database.get_products_paginated(
        user_id=user_id,
        search=request.args.get("search"),
        category=request.args.get("category"),
        status=request.args.get("status"),
        sort=request.args.get("sort") or "newest",
        page=int(request.args.get("page") or 1),
        per_page=int(request.args.get("per_page") or 15),
        include_owner=True,
    )
    cats = database.get_user_categories(user_id=None)
    return jsonify({"success": True, "categories": cats, **data}), 200


@admin_bp.route("/products/<int:product_id>", methods=["DELETE"])
@admin_required
def delete_any_product(product_id):
    if not database.delete_product(product_id):
        return jsonify({"success": False, "message": "Product not found."}), 404
    return jsonify({"success": True, "message": "Product deleted by administrator."}), 200


@admin_bp.route("/logs", methods=["GET"])
@admin_required
def list_generation_logs():
    page = int(request.args.get("page") or 1)
    per_page = int(request.args.get("per_page") or 20)
    status = request.args.get("status") or "all"
    data = database.get_generation_logs_paginated(page=page, per_page=per_page, status=status)
    return jsonify({"success": True, **data}), 200


@admin_bp.route("/settings", methods=["GET"])
@admin_required
def get_settings():
    settings = database.get_system_settings()
    return jsonify({
        "success": True,
        "settings": settings,
        "allowed_models": list(Config.GEMINI_ALLOWED_MODELS),
        "ai_provider_configured": bool(Config.GEMINI_API_KEY and len(Config.GEMINI_API_KEY) > 10),
    }), 200


@admin_bp.route("/settings", methods=["PUT"])
@admin_required
def update_settings():
    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400
    updated = database.update_system_settings(data, actor=g.current_user["username"])
    return jsonify({"success": True, "settings": updated, "message": "System settings updated."}), 200
