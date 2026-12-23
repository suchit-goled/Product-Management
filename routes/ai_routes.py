"""
AI Generation Routes:
- Upload & validate product image
- Generate full structured product details from uploaded image + optional instructions
- Targeted section regeneration preserving manual edits
- Duplicate-request prevention, quota enforcement, rate limiting, and generation_logs telemetry
"""
import logging
import os
import time
from flask import Blueprint, g, jsonify, request

from config import Config
import database
from services import cache_service, gemini_service, groq_service, image_service, ocr_service, security_service
from routes.helpers import json_body, login_required, rate_limit_guard, request_dedup_key

logger = logging.getLogger("product_catalog.ai_routes")

ai_bp = Blueprint("ai_bp", __name__, url_prefix="/api/ai")


def _resolve_upload_abs_path(relative_url: str) -> str:
    clean_url, err = security_service.sanitize_catalog_image_path(relative_url)
    if err or not clean_url:
        return ""
    filename = clean_url[len("/static/uploads/"):]
    ok, abs_path = security_service.is_safe_contained_path(Config.UPLOAD_FOLDER, filename)
    if ok and os.path.isfile(abs_path):
        return abs_path
    ok_b, b_path = security_service.is_safe_contained_path(Config.BUNDLED_UPLOAD_FOLDER, filename)
    if ok_b and os.path.isfile(b_path):
        return b_path
    return ""


@ai_bp.route("/upload-image", methods=["POST"])
@login_required
@rate_limit_guard("upload_image", max_requests=40, window_seconds=300)
def upload_image():
    if "image" not in request.files:
        return jsonify({"success": False, "message": "No image file provided."}), 400
    image_file = request.files["image"]
    if not image_file or not image_file.filename:
        return jsonify({"success": False, "message": "Please select an image file."}), 400

    settings = database.get_system_settings()
    try:
        max_mb = max(1, min(16, int(settings.get("max_upload_mb", 16))))
    except (TypeError, ValueError):
        max_mb = 16

    # Check actual stream size against configured max_upload_mb
    image_file.stream.seek(0, os.SEEK_END)
    byte_size = image_file.stream.tell()
    image_file.stream.seek(0)
    if byte_size > max_mb * 1024 * 1024:
        return jsonify({"success": False, "message": f"Image exceeds maximum allowed size of {max_mb} MB."}), 413

    rel_url, _, img_meta, err = image_service.validate_and_save_image(image_file, Config.UPLOAD_FOLDER)
    if err:
        return jsonify({"success": False, "message": err}), 400

    return jsonify({
        "success": True,
        "image_path": rel_url,
        "image_metadata": img_meta,
    }), 200


@ai_bp.route("/generate", methods=["POST"])
@login_required
@rate_limit_guard("ai_generate", max_requests=20, window_seconds=300)
def generate_product_details():
    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400

    image_path = (data.get("image_path") or "").strip()
    instructions = security_service.sanitize_text_field(data.get("instructions"), 1200)
    settings = database.get_system_settings()
    default_model = settings.get("default_model") or Config.GEMINI_DEFAULT_MODEL
    selected_model = (data.get("model") or default_model).strip()
    if selected_model not in set(Config.GEMINI_ALLOWED_MODELS) | set(groq_service.GROQ_VISION_MODELS):
        selected_model = default_model

    abs_path = _resolve_upload_abs_path(image_path)
    if not abs_path:
        return jsonify({"success": False, "message": "Please upload a valid product image first."}), 400

    # Enforce user generation quota
    quota_ok, quota_msg = database.check_user_generation_quota(g.current_user["id"])
    if not quota_ok:
        return jsonify({"success": False, "message": quota_msg}), 429

    # Duplicate rapid-request guard (prevents double-click or page-refresh duplicate AI billing)
    dedup_k = request_dedup_key(g.current_user["id"], "generate", f"{image_path}:{instructions}:{selected_model}")
    if not data.get("force_regenerate"):
        cached = cache_service.cache_get(dedup_k)
        if cached is not None:
            return jsonify({**cached, "cached": True}), 200

    t0 = time.monotonic()
    try:
        ocr_result = ocr_service.run_ocr_pipeline(abs_path)
        if selected_model in groq_service.GROQ_VISION_MODELS and groq_service.is_groq_configured():
            extracted = groq_service.analyze_product_image_groq(abs_path, model_name=selected_model, ocr_result=ocr_result)
        else:
            extracted = gemini_service.analyze_product_image(
                abs_path,
                model_name=selected_model,
                ocr_result=ocr_result,
                instructions=instructions,
            )
            if extracted.get("extraction_source") == "offline_fallback" and groq_service.is_groq_configured():
                extracted = groq_service.analyze_product_image_groq(
                    abs_path, model_name=Config.GROQ_VISION_MODEL, ocr_result=ocr_result
                )

        duration_ms = int(extracted.get("duration_ms") or (time.monotonic() - t0) * 1000)
        usage = extracted.get("token_usage") or {}
        is_fallback = extracted.get("extraction_source") == "offline_fallback"
        used_model = extracted.get("ai_model") or selected_model

        if is_fallback:
            database.record_generation_log(
                user_id=g.current_user["id"],
                status="failed",
                ai_model=used_model,
                duration_ms=duration_ms,
                image_path=image_path,
                error_message=extracted.get("warning") or "AI provider unavailable",
            )
            return jsonify({
                "success": False,
                "message": extracted.get("warning") or "AI generation failed. Please try again.",
            }), 503

        extracted["image_path"] = image_path
        extracted["ai_model"] = used_model
        extracted["user_instructions"] = instructions

        database.increment_user_generations(g.current_user["id"])
        database.record_generation_log(
            user_id=g.current_user["id"],
            status="success",
            ai_model=used_model,
            duration_ms=duration_ms,
            image_path=image_path,
            prompt_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            total_tokens=usage.get("total_tokens", 0),
        )

        resp_payload = {
            "success": True,
            "product": extracted,
            "ai_model": used_model,
            "duration_ms": duration_ms,
            "token_usage": usage,
        }
        cache_service.cache_set(dedup_k, resp_payload, ttl_seconds=45)
        return jsonify(resp_payload), 200
    except Exception as exc:
        duration_ms = int((time.monotonic() - t0) * 1000)
        logger.error(f"AI generation error: {exc}", exc_info=True)
        database.record_generation_log(
            user_id=g.current_user["id"],
            status="failed",
            ai_model=selected_model,
            duration_ms=duration_ms,
            image_path=image_path,
            error_message=str(exc)[:300],
        )
        return jsonify({"success": False, "message": "Failed to analyze product image. Please try again."}), 500


@ai_bp.route("/regenerate-section", methods=["POST"])
@login_required
@rate_limit_guard("ai_section", max_requests=30, window_seconds=300)
def regenerate_section():
    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400

    section = (data.get("section") or "").strip().lower()
    if section not in ("basic", "description", "attributes", "seo"):
        return jsonify({"success": False, "message": "Section must be basic, description, attributes, or seo."}), 400

    quota_ok, quota_msg = database.check_user_generation_quota(g.current_user["id"])
    if not quota_ok:
        return jsonify({"success": False, "message": quota_msg}), 429

    current_product = data.get("product") or {}
    instructions = security_service.sanitize_text_field(data.get("instructions"), 800)
    image_path = (current_product.get("image_path") or data.get("image_path") or "").strip()
    abs_path = _resolve_upload_abs_path(image_path) if image_path else ""

    settings = database.get_system_settings()
    model = settings.get("default_model") or Config.GEMINI_DEFAULT_MODEL

    res = gemini_service.regenerate_product_section(
        section=section,
        current_product=current_product,
        instructions=instructions,
        image_path=abs_path,
        model_name=model,
    )
    if not res.get("success"):
        database.record_generation_log(
            user_id=g.current_user["id"],
            status="failed",
            ai_model=model,
            duration_ms=res.get("duration_ms", 0),
            image_path=image_path,
            error_message=res.get("error", "Section regeneration failed"),
        )
        return jsonify({"success": False, "message": res.get("error", "Section regeneration failed.")}), 503

    usage = res.get("token_usage") or {}
    database.increment_user_generations(g.current_user["id"])
    database.record_generation_log(
        user_id=g.current_user["id"],
        status="success",
        ai_model=res.get("ai_model", model),
        duration_ms=res.get("duration_ms", 0),
        image_path=image_path,
        prompt_tokens=usage.get("prompt_tokens", 0),
        output_tokens=usage.get("output_tokens", 0),
        total_tokens=usage.get("total_tokens", 0),
    )
    return jsonify(res), 200
