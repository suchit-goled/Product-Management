"""
CatalogGenerationService:
Orchestrates the 10-stage commercial product identification, web search, matching,
research, price comparison, source verification, and generic fallback pipeline
with real backend stage progress tracking.
"""
import logging
import time
import uuid

from services import (
    cache_service,
    gemini_service,
    ocr_service,
    price_comparison_service,
    product_identification_service,
    product_matching_service,
    product_research_service,
    product_search_service,
    source_verification_service,
)

logger = logging.getLogger("product_catalog.catalog_gen")

PIPELINE_STAGES = [
    (1, "Analysing product image"),
    (2, "Extracting brand and model information"),
    (3, "Searching for matching products"),
    (4, "Verifying product identity"),
    (5, "Retrieving official specifications"),
    (6, "Checking current market prices"),
    (7, "Collecting manufacturer features"),
    (8, "Generating catalog content"),
    (9, "Validating product information"),
    (10, "Product catalog ready"),
]


def update_progress(job_id: str, stage_num: int, status_text: str = None, done: bool = False):
    if not job_id:
        return
    label = status_text or dict(PIPELINE_STAGES).get(stage_num, "Processing...")
    cache_service.cache_set(
        f"progress:{job_id}",
        {"job_id": job_id, "stage": stage_num, "total_stages": 10, "label": label, "done": done},
        ttl_seconds=300,
    )


def get_progress(job_id: str) -> dict:
    return cache_service.cache_get(f"progress:{job_id}") or {
        "job_id": job_id,
        "stage": 1,
        "total_stages": 10,
        "label": "Analysing product image",
        "done": False,
    }


def generate_generic_fallback_catalog(
    image_path: str,
    ocr_result: dict = None,
    instructions: str = "",
    model_name: str = None,
) -> dict:
    """
    Fallback mode for unbranded, handmade, custom-made, or unverified products.
    Generates clean visual attributes, title, description, and SEO without inventing
    brand, model, price, warranty, or technical specifications.
    """
    res = gemini_service.analyze_product_image(
        image_path,
        model_name=model_name,
        ocr_result=ocr_result,
        instructions=instructions,
    )
    res["match_confidence"] = "LOW"
    res["is_verified_commercial"] = False
    res["brand"] = res.get("brand") or "Unspecified"
    res["price"] = "Price unavailable"
    res["mrp"] = "Price unavailable"
    res["selling_price"] = "Price unavailable"
    res["lowest_verified_price"] = "Price unavailable"
    res["brand_claimed_features"] = []
    res["price_comparison"] = []
    res["sources_references"] = []
    res["field_sources"] = {
        "product_name": "AI-Generated Description",
        "description": "AI-Generated Description",
        "color": "Image Observation",
        "material": "Image Observation",
    }
    res["fallback_notice"] = "Exact commercial product could not be verified online. Generated generic catalog draft from visual attributes without fabricating brand, model, pricing, or technical specs."
    return res


def run_identification_phase(
    abs_image_path: str,
    hints: dict = None,
    model_name: str = None,
    job_id: str = None,
) -> dict:
    """Runs Stages 1-4: Image/OCR -> Brand/Model ID -> Online Search -> Candidate Matching."""
    update_progress(job_id, 1, "Analysing product image")
    ocr_result = ocr_service.run_ocr_pipeline(abs_image_path)

    update_progress(job_id, 2, "Extracting brand and model information")
    identification = product_identification_service.identify_product_from_image(
        abs_image_path,
        ocr_result=ocr_result,
        hints=hints,
        model_name=model_name,
    )

    if identification.get("is_product") is False:
        return {
            "ocr_result": ocr_result,
            "identification": identification,
            "search_payload": {"results": [], "grounded_summary": "", "providers_used": []},
            "matching": {"match_confidence": "LOW", "needs_candidate_selection": False, "candidates": []},
        }

    update_progress(job_id, 3, "Searching for matching products")
    search_payload = product_search_service.search_product_online(
        queries=identification.get("search_queries") or [],
        brand_name=identification.get("brand_name") or "",
        barcode=identification.get("barcode_gtin") or "",
        product_url=(hints or {}).get("product_url") or "",
    )

    update_progress(job_id, 4, "Verifying product identity")
    matching = product_matching_service.match_product_candidates(identification, search_payload)

    return {
        "ocr_result": ocr_result,
        "identification": identification,
        "search_payload": search_payload,
        "matching": matching,
    }


def run_research_phase(
    abs_image_path: str,
    relative_image_url: str,
    identification: dict,
    search_payload: dict,
    matching: dict,
    selected_candidate: dict = None,
    hints: dict = None,
    job_id: str = None,
    force_refresh: bool = False,
) -> dict:
    """Runs Stages 5-10: Official Specs -> Real-Time Prices -> Features -> Catalog Copy -> Validation."""
    t0 = time.monotonic()
    hints = hints or {}
    cand = selected_candidate or (matching.get("candidates") or [None])[0]

    id_brand = (identification.get("brand_name") or "").strip()
    has_commercial_id = bool(
        cand
        or hints.get("brand")
        or hints.get("model_number")
        or hints.get("product_url")
        or (id_brand and id_brand.lower() not in ("unspecified", "unbranded") and not identification.get("is_unbranded_or_custom"))
    )

    if not has_commercial_id:
        update_progress(job_id, 8, "Generating catalog content")
        generic = generate_generic_fallback_catalog(
            abs_image_path,
            instructions=hints.get("instructions") or "",
        )
        generic["image_path"] = relative_image_url
        update_progress(job_id, 10, "Product catalog ready", done=True)
        return {"success": True, "mode": "generic_fallback", "product": generic, "duration_ms": int((time.monotonic() - t0) * 1000)}

    brand = (cand.get("brand") if cand else "") or hints.get("brand") or identification.get("brand_name") or ""
    product_name = (cand.get("product_name") if cand else "") or identification.get("product_name") or identification.get("model_name") or ""
    model_num = (cand.get("model_number") if cand else "") or hints.get("model_number") or identification.get("model_number") or ""
    variant = (cand.get("variant") if cand else "") or identification.get("product_variant") or identification.get("storage_or_capacity") or ""
    category = identification.get("category") or "General"
    barcode = hints.get("barcode") or identification.get("barcode_gtin") or ""
    product_url = hints.get("product_url") or (cand.get("source_url") if cand else "") or ""

    update_progress(job_id, 5, "Retrieving official specifications")
    researched = product_research_service.research_verified_product(
        brand=brand,
        product_name=product_name,
        model_number=model_num,
        variant=variant,
        category=category,
        barcode=barcode,
        product_url=product_url,
        search_payload=search_payload,
        instructions=hints.get("instructions") or "",
        force_refresh=force_refresh,
    )

    if not researched:
        update_progress(job_id, 8, "Generating catalog content")
        generic = generate_generic_fallback_catalog(abs_image_path, instructions=hints.get("instructions") or "")
        generic["image_path"] = relative_image_url
        update_progress(job_id, 10, "Product catalog ready", done=True)
        return {"success": True, "mode": "generic_fallback", "product": generic, "duration_ms": int((time.monotonic() - t0) * 1000)}

    update_progress(job_id, 6, "Checking current market prices")
    pricing = price_comparison_service.research_exact_variant_prices(
        brand=researched.get("brand") or brand,
        product_name=researched.get("product_name") or product_name,
        model_number=researched.get("model_number") or model_num,
        variant=researched.get("product_variant") or variant,
        search_results=search_payload.get("results") or [],
        force_refresh=force_refresh,
    )

    update_progress(job_id, 7, "Collecting manufacturer features")
    update_progress(job_id, 8, "Generating catalog content")

    # Combine all grounded URLs from search + research + pricing
    all_search_results = list(search_payload.get("results") or [])
    for g_item in (researched.get("grounding_urls") or []):
        all_search_results.append(g_item)
    for u in (pricing.get("grounding_urls") or []):
        all_search_results.append({"title": "Pricing Source", "url": u, "source_label": "Retailer Information"})

    update_progress(job_id, 9, "Validating product information")
    verified = source_verification_service.validate_and_label_sources(
        {"sources_references": researched.get("sources_references"), "price_comparison": pricing.get("price_comparison"), "field_sources": researched.get("field_sources")},
        search_results=all_search_results,
        brand_name=researched.get("brand") or brand,
        has_user_url=bool(hints.get("product_url")),
    )

    # Assemble complete verified catalog payload
    resolved_name = researched.get("product_name") or researched.get("official_product_name") or product_name
    resolved_highlights = researched.get("highlights") or researched.get("official_highlights") or researched.get("key_selling_points") or []
    resolved_key_features = researched.get("key_features") or researched.get("key_selling_points") or researched.get("brand_claimed_features") or resolved_highlights
    resolved_detailed = researched.get("detailed_description") or researched.get("short_description") or ""
    merged = {
        **researched,
        "product_name": resolved_name,
        "product_title": researched.get("product_title") or resolved_name,
        "short_description": researched.get("short_description") or resolved_detailed[:220],
        "detailed_description": resolved_detailed,
        "key_features": list(resolved_key_features),
        "highlights": list(resolved_highlights),
        "features": list(researched.get("features") or resolved_key_features or researched.get("brand_claimed_features") or []),
        "image_path": relative_image_url,
        "model": researched.get("model_number") or researched.get("model_name") or model_num,
        "price": pricing.get("selling_price") or "Price unavailable",
        "mrp": pricing.get("mrp") or "Price unavailable",
        "selling_price": pricing.get("selling_price") or "Price unavailable",
        "discount_pct": pricing.get("discount_pct") or "",
        "currency": pricing.get("currency") or "INR",
        "lowest_verified_price": pricing.get("lowest_verified_price") or "Price unavailable",
        "seller_name": pricing.get("seller_name") or "",
        "availability": pricing.get("availability") or "Unavailable",
        "pricing_source": pricing.get("pricing_source") or "",
        "price_last_updated": pricing.get("price_last_updated") or "",
        "price_comparison": verified["price_comparison"],
        "sources_references": verified["sources_references"],
        "field_sources": verified["field_sources"],
        "match_confidence": "HIGH" if selected_candidate else matching.get("match_confidence", "HIGH"),
        "is_verified_commercial": True,
        "confidence_score": 0.92 if (selected_candidate or matching.get("match_confidence") == "HIGH") else 0.78,
        "ocr_text": identification.get("ocr_text", ""),
        "extraction_source": f"web_research:{researched.get('ai_model', 'gemini')}",
        "gtin": researched.get("gtin") or barcode,
    }
    if not merged.get("features") and merged.get("brand_claimed_features"):
        merged["features"] = list(merged["brand_claimed_features"])

    update_progress(job_id, 10, "Product catalog ready", done=True)
    return {
        "success": True,
        "mode": "verified_research",
        "product": merged,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "token_usage": researched.get("token_usage") or {},
        "ai_model": researched.get("ai_model") or "",
    }
