"""
AI Generation Routes:
- Upload & validate product image
- Live 10-stage backend progress polling (/api/ai/progress/<job_id>)
- Commercial Product Identification + Web Search + Match Confidence + Candidate Selection +
  Verified Specification Research + Exact-Variant Price Comparison + Generic Fallback
- Targeted section regeneration preserving manual edits
"""
import logging
import os
import time
import uuid
from flask import Blueprint, g, jsonify, request

from config import Config
import database
from services import (
    cache_service,
    catalog_generation_service,
    gemini_service,
    image_service,
    security_service,
)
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


@ai_bp.route("/progress/<job_id>", methods=["GET"])
@login_required
def get_generation_progress(job_id):
    return jsonify({"success": True, **catalog_generation_service.get_progress(job_id)}), 200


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
@rate_limit_guard("ai_generate", max_requests=25, window_seconds=300)
def generate_product_details():
    data, err = json_body()
    if err:
        return jsonify({"success": False, "message": err}), 400

    image_path = (data.get("image_path") or "").strip()
    abs_path = _resolve_upload_abs_path(image_path)
    if not abs_path:
        return jsonify({"success": False, "message": "Please upload a valid product image first."}), 400

    quota_ok, quota_msg = database.check_user_generation_quota(g.current_user["id"])
    if not quota_ok:
        return jsonify({"success": False, "message": quota_msg}), 429

    job_id = security_service.sanitize_text_field(data.get("job_id") or str(uuid.uuid4())[:12], 64)
    hints = {
        "brand": security_service.sanitize_text_field(data.get("brand"), 120),
        "model_number": security_service.sanitize_text_field(data.get("model_number"), 120),
        "barcode": security_service.sanitize_text_field(data.get("barcode"), 64),
        "product_url": security_service.sanitize_text_field(data.get("product_url"), 400),
        "instructions": security_service.sanitize_text_field(data.get("instructions"), 1200),
    }
    selected_candidate = data.get("selected_candidate")
    research_session_id = (data.get("research_session_id") or "").strip()
    use_generic_fallback = bool(data.get("use_generic_fallback"))
    force_regenerate = bool(data.get("force_regenerate"))

    settings = database.get_system_settings()
    selected_model = (data.get("model") or settings.get("default_model") or Config.GEMINI_DEFAULT_MODEL).strip()
    if selected_model not in Config.GEMINI_ALLOWED_MODELS:
        selected_model = Config.GEMINI_DEFAULT_MODEL

    dedup_k = request_dedup_key(
        g.current_user["id"],
        "generate_v2",
        f"{image_path}:{hints}:{bool(selected_candidate)}:{use_generic_fallback}:{selected_model}",
    )
    if not force_regenerate and not selected_candidate and not use_generic_fallback:
        cached = cache_service.cache_get(dedup_k)
        if cached is not None:
            return jsonify({**cached, "cached": True}), 200

    t0 = time.monotonic()
    try:
        # Generic fallback mode explicitly requested by user
        if use_generic_fallback:
            catalog_generation_service.update_progress(job_id, 8, "Generating catalog content")
            generic = catalog_generation_service.generate_generic_fallback_catalog(
                abs_path, instructions=hints["instructions"], model_name=selected_model
            )
            generic["image_path"] = image_path
            catalog_generation_service.update_progress(job_id, 10, "Product catalog ready", done=True)
            duration_ms = int((time.monotonic() - t0) * 1000)
            database.increment_user_generations(g.current_user["id"])
            database.record_generation_log(
                user_id=g.current_user["id"],
                status="success",
                ai_model=selected_model,
                duration_ms=duration_ms,
                image_path=image_path,
            )
            return jsonify({"success": True, "mode": "generic_fallback", "product": generic, "duration_ms": duration_ms}), 200

        # Resume from cached identification/search session if user selected a candidate
        session_ctx = cache_service.cache_get(f"rsess:{research_session_id}") if research_session_id else None
        if not session_ctx:
            session_ctx = catalog_generation_service.run_identification_phase(
                abs_path, hints=hints, model_name=selected_model, job_id=job_id
            )
            research_session_id = uuid.uuid4().hex[:16]
            cache_service.cache_set(f"rsess:{research_session_id}", session_ctx, ttl_seconds=600)

        identification = session_ctx["identification"]
        if identification.get("is_product") is False and not use_generic_fallback:
            catalog_generation_service.update_progress(job_id, 2, "Not a product", done=True)
            return jsonify({
                "success": True,
                "not_a_product": True,
                "message": "Not a product",
                "reason": identification.get("non_product_reason") or "The uploaded image does not appear to be a product. Please upload a photo of a product.",
                "identification": identification,
            }), 200

        search_payload = session_ctx["search_payload"]
        matching = session_ctx["matching"]
        match_conf = matching.get("match_confidence", "LOW")
        candidates = matching.get("candidates") or []

        # If multiple candidates match (MEDIUM), let user pick the exact variant before researching
        if not selected_candidate and not data.get("auto_select"):
            if matching.get("needs_candidate_selection") and candidates:
                catalog_generation_service.update_progress(job_id, 4, "Select matching product variant", done=True)
                return jsonify({
                    "success": True,
                    "needs_candidate_selection": True,
                    "match_confidence": match_conf,
                    "reasoning": matching.get("reasoning", ""),
                    "identification": identification,
                    "candidates": candidates,
                    "research_session_id": research_session_id,
                }), 200

        # Run Stages 5-10: Official Specs, Real-Time Prices, Features, Source Verification
        res = catalog_generation_service.run_research_phase(
            abs_image_path=abs_path,
            relative_image_url=image_path,
            identification=identification,
            search_payload=search_payload,
            matching=matching,
            selected_candidate=selected_candidate,
            hints=hints,
            job_id=job_id,
            force_refresh=force_regenerate,
        )

        product = res["product"]
        duration_ms = int(res.get("duration_ms") or (time.monotonic() - t0) * 1000)
        usage = res.get("token_usage") or {}
        used_model = res.get("ai_model") or selected_model

        if product.get("extraction_source") == "offline_fallback":
            database.record_generation_log(
                user_id=g.current_user["id"],
                status="failed",
                ai_model=used_model,
                duration_ms=duration_ms,
                image_path=image_path,
                error_message=product.get("warning") or "AI provider unavailable",
            )
            return jsonify({"success": False, "message": product.get("warning") or "AI generation failed."}), 503

        product["user_instructions"] = hints["instructions"]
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
            "mode": res.get("mode", "verified_research"),
            "product": product,
            "ai_model": used_model,
            "duration_ms": duration_ms,
            "token_usage": usage,
        }
        cache_service.cache_set(dedup_k, resp_payload, ttl_seconds=45)
        return jsonify(resp_payload), 200
    except Exception as exc:
        duration_ms = int((time.monotonic() - t0) * 1000)
        logger.error(f"AI pipeline error: {exc}", exc_info=True)
        database.record_generation_log(
            user_id=g.current_user["id"],
            status="failed",
            ai_model=selected_model,
            duration_ms=duration_ms,
            image_path=image_path,
            error_message=str(exc)[:300],
        )
        return jsonify({"success": False, "message": "Failed to research and generate product details. Please try again."}), 500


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
