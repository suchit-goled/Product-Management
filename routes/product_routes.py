"""
User Product Catalog CRUD Routes (strictly user-scoped; Admin can access any).
"""
from flask import Blueprint, g, jsonify, request
import database
from routes.helpers import can_access_product, json_body, login_required

products_bp = Blueprint("products_bp", __name__, url_prefix="/api/products")


@products_bp.route("", methods=["GET"])
@login_required
def list_my_products():
    page = int(request.args.get("page") or 1)
    per_page = int(request.args.get("per_page") or 12)
    search = request.args.get("search")
    category = request.args.get("category")
    status = request.args.get("status")
    sort = request.args.get("sort") or "newest"

    data = database.get_products_paginated(
        user_id=g.current_user["id"],
        search=search,
        category=category,
        status=status,
        sort=sort,
        page=page,
        per_page=per_page,
    )
    return jsonify({"success": True, **data}), 200


@products_bp.route("/categories", methods=["GET"])
@login_required
def list_my_categories():
    cats = database.get_user_categories(user_id=g.current_user["id"])
    return jsonify({"success": True, "categories": cats}), 200


@products_bp.route("", methods=["POST"])
@login_required
def create_product():
    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400
    if not (data.get("product_name") or data.get("product_title")):
        return jsonify({"success": False, "message": "Product name is required."}), 400
    try:
        pid = database.insert_product(data, user_id=g.current_user["id"])
        product = database.get_product_by_id(pid)
        return jsonify({"success": True, "id": pid, "product": product, "message": "Product saved to catalog."}), 201
    except ValueError as ve:
        return jsonify({"success": False, "message": str(ve)}), 400


@products_bp.route("/<int:product_id>", methods=["GET"])
@login_required
def get_product(product_id):
    product = database.get_product_by_id(product_id)
    if not product:
        return jsonify({"success": False, "message": "Product not found."}), 404
    if not can_access_product(product, g.current_user):
        return jsonify({"success": False, "message": "You do not have permission to view this product."}), 403
    return jsonify({"success": True, "product": product}), 200


@products_bp.route("/<int:product_id>", methods=["PUT"])
@login_required
def update_product(product_id):
    product = database.get_product_by_id(product_id)
    if not product:
        return jsonify({"success": False, "message": "Product not found."}), 404
    if not can_access_product(product, g.current_user):
        return jsonify({"success": False, "message": "You do not have permission to edit this product."}), 403

    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400
    try:
        database.update_product(product_id, data)
        updated = database.get_product_by_id(product_id)
        return jsonify({"success": True, "product": updated, "message": "Product updated."}), 200
    except ValueError as ve:
        return jsonify({"success": False, "message": str(ve)}), 400


@products_bp.route("/<int:product_id>/duplicate", methods=["POST"])
@login_required
def duplicate_product(product_id):
    product = database.get_product_by_id(product_id)
    if not product:
        return jsonify({"success": False, "message": "Product not found."}), 404
    if not can_access_product(product, g.current_user):
        return jsonify({"success": False, "message": "You do not have permission to duplicate this product."}), 403

    new_id = database.duplicate_product(product_id, user_id=g.current_user["id"])
    return jsonify({
        "success": True,
        "id": new_id,
        "product": database.get_product_by_id(new_id),
        "message": "Product duplicated as draft.",
    }), 201


@products_bp.route("/<int:product_id>", methods=["DELETE"])
@login_required
def delete_product(product_id):
    product = database.get_product_by_id(product_id)
    if not product:
        return jsonify({"success": False, "message": "Product not found."}), 404
    if not can_access_product(product, g.current_user):
        return jsonify({"success": False, "message": "You do not have permission to delete this product."}), 403

    database.delete_product(product_id)
    return jsonify({"success": True, "message": "Product deleted."}), 200
