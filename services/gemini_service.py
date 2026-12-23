"""
Product Catalog - AI Extraction and Multimodal Generation Service
Integrates with Google GenAI SDK using structured Pydantic JSON schemas,
OpenCV + Google Cloud Vision OCR grounding, anti-hallucination checks,
calibrated confidence scoring, and resilient timeout/rate-limit retries.
"""
import os
import io
import re
import json
import time
import random
import logging
from typing import List, Optional
from PIL import Image
from pydantic import BaseModel, Field

from config import Config
from services import ocr_service, security_service

logger = logging.getLogger("product_catalog.gemini")

DEFAULT_MODELS = list(Config.GEMINI_ALLOWED_MODELS)


class SpecItem(BaseModel):
    key: str = Field(description="Specification attribute name (e.g., Connectivity, Material, Weight).")
    value: str = Field(description="Observed or brief-stated specification value.")


class ConfidenceItem(BaseModel):
    field: str = Field(description="Catalog field name (e.g., product_name, brand, model, price, dimensions).")
    score: float = Field(ge=0.0, le=1.0, description="Confidence between 0.0 and 1.0.")


class CatalogExtractionSchema(BaseModel):
    product_name: str = Field(description="Clear, accurate product name.")
    product_title: str = Field(default="", description="Marketable e-commerce listing title.")
    category: str = Field(description="Primary product category (e.g., Clothing, Electronics, Furniture, Beauty, Home).")
    subcategory: str = Field(default="", description="Specific product subcategory.")
    brand: str = Field(description="Identified brand/manufacturer ONLY if visible or provided, else 'Unspecified'.")
    product_type: str = Field(default="", description="Specific item type (e.g., Wireless Earbuds, Crewneck T-Shirt, Accent Chair).")
    model: Optional[str] = Field(default=None, description="Exact model number/SKU ONLY if readable, else null.")
    price: str = Field(default="Not Available", description="Observed price ONLY if visibly printed or provided, else 'Not Available'.")
    dimensions: str = Field(default="Not Available", description="Observed physical dimensions ONLY if visibly printed or provided, else 'Not Available'.")
    short_description: str = Field(description="Crisp 1-2 sentence product summary.")
    description: str = Field(description="Accurate 2-3 paragraph catalog overview grounded strictly in observed facts.")
    features: List[str] = Field(default_factory=list, description="Concise factual product feature bullets.")
    selling_points: List[str] = Field(default_factory=list, description="Key product highlights grounded in visible traits.")
    benefits: List[str] = Field(default_factory=list, description="Practical customer benefits.")
    use_cases: List[str] = Field(default_factory=list, description="Suggested real-world use cases.")
    color: str = Field(default="", description="Observed primary color(s).")
    material: str = Field(default="", description="Observed or clearly identifiable material ONLY if visually certain, else empty.")
    pattern: str = Field(default="", description="Observed pattern (e.g., Solid, Striped, Geometric) or empty.")
    style: str = Field(default="", description="Observed design style (e.g., Minimalist, Casual, Industrial).")
    shape: str = Field(default="", description="Observed form or silhouette.")
    finish: str = Field(default="", description="Observed surface finish (e.g., Matte, Glossy, Brushed, Textured).")
    specifications: List[SpecItem] = Field(default_factory=list, description="Category-specific observable attributes (e.g. Clothing: Fit, Sleeve Type, Neck Style; Electronics: Device Type, Visible Ports; Furniture: Furniture Type).")
    seo_title: str = Field(description="SEO-optimized title under 60 characters.")
    seo_description: str = Field(description="SEO meta description around 140-160 characters.")
    search_keywords: List[str] = Field(default_factory=list, description="Relevant search keywords.")
    tags: List[str] = Field(default_factory=list, description="Relevant lowercase product tags.")
    image_alt_text: str = Field(default="", description="Accessible descriptive alt text for the product image.")
    url_slug: str = Field(default="", description="Clean lowercase hyphenated URL slug.")
    visible_label_text: str = Field(default="", description="Verbatim printed text/labels visible on the product or packaging.")
    verified_fields: List[str] = Field(default_factory=list, description="Fields directly observed on product/packaging/brief.")
    suggested_fields: List[str] = Field(default_factory=list, description="Fields inferred or copywritten for user review.")
    field_confidence: List[ConfidenceItem] = Field(default_factory=list, description="Per-field confidence scores 0.0-1.0.")
    overall_confidence: float = Field(default=0.78, ge=0.0, le=1.0, description="Overall extraction confidence 0.0-1.0.")


CATALOG_EXTRACTION_PROMPT = """
You are Product Catalog AI, a precision multimodal product cataloging assistant for e-commerce teams.
Analyze the provided product image and optional user instructions to generate clean, structured catalog data.

CRITICAL ACCURACY & ANTI-HALLUCINATION RULES:
1. STRICT GROUNDING IN VISIBLE EVIDENCE:
   - Extract exact printed text visible on the product, tags, or packaging into `visible_label_text`.
   - Extract `brand`, `model`, `price`, and `dimensions` ONLY if visibly printed or explicitly provided in user instructions.
   - DO NOT fabricate price, weight, dimensions, warranty, brand, technical specs (mAh, wattage, chipset), material composition percentages, regulatory certifications (UL, CE, FCC, BIS, RoHS, ISO, IP68), or medical/safety claims.
   - If `price` or `dimensions` is NOT visible or provided, set `"Not Available"` (never invent prices or measurements).
   - If `brand` is not visible or provided, set `"Unspecified"`.
   - Leave uncertain attributes empty (`""`) rather than guessing.
2. CATEGORY-SPECIFIC ATTRIBUTES (`specifications`):
   - Clothing: include observable Fit, Sleeve Type, Neck Style, Occasion (only Fabric if stated or unmistakably clear).
   - Electronics: include Device Type, Visible Ports, Visible Features, Model (if readable).
   - Furniture: include Furniture Type, Design Style, Finish, Material (if visually clear).
   - Other categories: include relevant observable structural/visual attributes.
3. CONFIDENCE & VERIFICATION:
   - Put directly observed/printed fields in `verified_fields`.
   - Put copywritten or inferred fields in `suggested_fields`.
4. OUTPUT FORMAT:
   - Return ONLY valid JSON conforming strictly to the required schema.
"""

_CERT_GUARD_TOKENS = (
    "UL", "CE", "FCC", "BIS", "ROHS", "ISO 9001", "ISO9001", "ENERGY STAR",
    "IP68", "IP67", "IPX7", "IPX5", "IPX4",
)


def clean_json_text(text: str) -> str:
    """Extract clean JSON string from LLM response containing markdown or extra prose."""
    if not text:
        return ""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        text = text.strip()

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start:end + 1]
    return text


def get_genai_client(api_key: str = None):
    """Instantiate and return google-genai Client safely with millisecond timeout configuration."""
    key = (api_key or Config.GEMINI_API_KEY or os.getenv("GEMINI_API_KEY") or "").strip()
    if not key:
        return None
    try:
        from google import genai
        from google.genai import types

        timeout_secs = max(5, int(getattr(Config, "GEMINI_TIMEOUT_SECONDS", 45)))
        # Cap individual model HTTP wait at 16s so multi-model failover stays responsive
        timeout_ms = min(timeout_secs, 16) * 1000
        return genai.Client(api_key=key, http_options=types.HttpOptions(timeout=timeout_ms))
    except Exception as e:
        logger.warning(f"Failed to initialize GenAI client: {e}")
        return None


def test_gemini_connection(api_key: str = None) -> dict:
    """Test connectivity and validity of the server-configured Gemini API key."""
    key = (api_key or Config.GEMINI_API_KEY or os.getenv("GEMINI_API_KEY") or "").strip()
    if not key:
        return {
            "success": False,
            "message": "No Gemini API key configured on the server environment.",
            "code": "MISSING_KEY",
        }

    client = get_genai_client(key)
    if not client:
        return {
            "success": False,
            "message": "Unable to initialize Google GenAI SDK.",
            "code": "INIT_ERROR",
        }

    from google.genai import types
    for model in DEFAULT_MODELS:
        try:
            cfg = None
            thinking_cls = getattr(types, "ThinkingConfig", None)
            if thinking_cls is not None:
                level = "MINIMAL" if "flash-lite" in model.lower() else "LOW"
                cfg = types.GenerateContentConfig(thinking_config=thinking_cls(thinking_level=level), max_output_tokens=32)
            response = client.models.generate_content(
                model=model,
                contents="Respond with ONLY the word PONG",
                config=cfg,
            )
            resp_text = (response.text or "").strip()
            return {
                "success": True,
                "message": f"Connected successfully to {model}!",
                "model": model,
                "response": resp_text,
            }
        except Exception as e:
            err_msg = str(e)
            logger.debug(f"Test connection attempt with {model} failed: {err_msg}")
            if _is_auth_ai_error(err_msg, exc=e):
                return {
                    "success": False,
                    "message": "Server Gemini API key is invalid or has expired.",
                    "code": "INVALID_KEY",
                }

    return {
        "success": False,
        "message": "Could not connect to Gemini models from server.",
        "code": "MODEL_ERROR",
    }


def _is_model_overloaded_error(err_str: str, exc: Exception = None) -> bool:
    """True when an upstream model is congested/unavailable and we should failover immediately."""
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (503, 504):
        return True
    low = (err_str or "").lower()
    return any(tok in low for tok in ("503", "504", "unavailable", "high demand", "overloaded", "deadline_exceeded"))


def _is_retryable_ai_error(err_str: str, exc: Exception = None) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (408, 429, 500, 502, 503, 504):
        return True
    low = (err_str or "").lower()
    return any(
        tok in low
        for tok in (
            "429", "503", "504", "502",
            "unavailable", "resource_exhausted", "deadline_exceeded",
            "timeout", "timed out", "rate limit", "too many requests",
        )
    )


def _is_auth_ai_error(err_str: str, exc: Exception = None) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (401, 403):
        return True
    if code in (429, 500, 502, 503, 504):
        return False
    low = (err_str or "").lower()
    if any(tok in low for tok in ("resource_exhausted", "429 too many requests", "'code': 429", "\"code\": 429")):
        return False
    if any(tok in low for tok in ("api_key_invalid", "api key not valid", "permission_denied", "unauthenticated")):
        return True
    return bool(re.search(r"(?:^|\b(?:http/[\d.]+|status|code)\D{0,10})\b(401|403)\b", low))


def _build_gemini_config(types, model_name: str, temperature: float = 0.2):
    """Builds GenerateContentConfig with low/minimal thinking latency tuning and structured schema."""
    kwargs = {
        "system_instruction": CATALOG_EXTRACTION_PROMPT,
        "response_mime_type": "application/json",
        "response_schema": CatalogExtractionSchema,
        "temperature": temperature,
        "max_output_tokens": 4096,
    }
    try:
        thinking_cls = getattr(types, "ThinkingConfig", None)
        if thinking_cls is not None:
            level = "MINIMAL" if "flash-lite" in (model_name or "").lower() else "LOW"
            kwargs["thinking_config"] = thinking_cls(thinking_level=level)
    except Exception:
        pass
    return types.GenerateContentConfig(**kwargs)


def _build_ocr_prompt_block(ocr_result: dict) -> str:
    if not ocr_result:
        return ""
    parts = []
    raw_ocr = (ocr_result.get("ocr_text") or "").strip()
    if raw_ocr:
        parts.append(f"VERIFIED OCR LABEL TEXT (source={ocr_result.get('ocr_source')}):\n{raw_ocr[:1800]}")
    signals = ocr_result.get("signals") or {}
    if signals.get("prices"):
        parts.append(f"OCR Price Candidates: {', '.join(signals['prices'])}")
    if signals.get("models"):
        parts.append(f"OCR Model Candidates: {', '.join(signals['models'])}")
    if signals.get("dimensions"):
        parts.append(f"OCR Dimension Candidates: {', '.join(signals['dimensions'])}")
    if signals.get("capacities"):
        parts.append(f"OCR Spec Tokens: {', '.join(signals['capacities'])}")
    if signals.get("barcodes"):
        parts.append(f"Detected Barcode / QR Values: {', '.join(signals['barcodes'])}")
    if ocr_result.get("logos"):
        logo_names = ", ".join(l["brand"] for l in ocr_result["logos"] if l.get("brand"))
        if logo_names:
            parts.append(f"Detected Brand Logos: {logo_names}")
    if ocr_result.get("labels"):
        lbl_names = ", ".join(l["label"] for l in ocr_result["labels"][:6] if l.get("label"))
        if lbl_names:
            parts.append(f"Detected Visual Labels: {lbl_names}")
    if not parts:
        return ""
    return "\n\nGROUND-TRUTH OCR & VISION CONTEXT:\n" + "\n".join(parts)


def _extract_token_usage(response) -> dict:
    """Safely extracts token counts from a google-genai response when present."""
    usage = getattr(response, "usage_metadata", None)
    if not usage:
        return {"prompt_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    prompt_t = int(getattr(usage, "prompt_token_count", 0) or 0)
    cand_t = int(getattr(usage, "candidates_token_count", 0) or 0)
    total_t = int(getattr(usage, "total_token_count", 0) or (prompt_t + cand_t))
    return {"prompt_tokens": prompt_t, "output_tokens": cand_t, "total_tokens": total_t}


def analyze_product_image(
    image_path: str,
    model_name: str = None,
    api_key: str = None,
    ocr_result: dict = None,
    instructions: str = "",
) -> dict:
    """
    Analyzes a product image using OpenCV/Vision OCR grounding + Gemini Multimodal structured output.
    Retries transient rate-limit/503 errors and falls back across Gemini models and offline draft cleanly.
    """
    if not os.path.exists(image_path):
        return _generate_offline_fallback(image_path, "Uploaded image file could not be read.", ocr_result=ocr_result)

    ocr_data = ocr_result if ocr_result is not None else ocr_service.run_ocr_pipeline(image_path)

    client = get_genai_client(api_key)
    if not client:
        logger.info("No Gemini API key available. Generating local inspection fallback.")
        return _generate_offline_fallback(
            image_path,
            "AI enrichment is not configured on the server. A local catalog draft has been prepared for review.",
            ocr_result=ocr_data,
        )

    try:
        with Image.open(image_path) as img:
            img.load()
            pil_img = img.copy()
    except Exception as e:
        logger.warning(f"Failed to load image with PIL: {e}")
        return _generate_offline_fallback(
            image_path,
            "Unable to decode uploaded image for AI inspection. Local draft generated.",
            ocr_result=ocr_data,
        )

    from google.genai import types

    models_to_try = []
    if model_name:
        models_to_try.append(model_name)
    for m in DEFAULT_MODELS:
        if m not in models_to_try:
            models_to_try.append(m)

    # When Google Cloud Vision isn't configured and OpenCV produced an enhanced OCR view
    # (for low-contrast/dark/small images), include the enhanced image for label legibility.
    enhanced_pil = None
    quality_meta = ocr_data.get("quality") or {}
    needs_ocr_boost = (
        bool(ocr_data.get("enhanced_image_bytes"))
        and not ocr_data.get("ocr_source") == "google_cloud_vision"
        and (
            quality_meta.get("ocr_upscaled")
            or float(quality_meta.get("brightness", 128)) < 65
            or float(quality_meta.get("contrast", 48)) < 32
            or float(quality_meta.get("quality_score", 80)) < 75
        )
    )
    if needs_ocr_boost:
        try:
            with Image.open(io.BytesIO(ocr_data["enhanced_image_bytes"])) as enh_img:
                enh_img.load()
                enhanced_pil = enh_img.copy()
        except Exception:
            enhanced_pil = None

    ocr_block = _build_ocr_prompt_block(ocr_data)
    notes_block = ""
    if instructions and instructions.strip():
        notes_block = f"\n\nUSER SUPPLIED PRODUCT NOTES / INSTRUCTIONS:\n{instructions.strip()[:1200]}"
    if enhanced_pil is not None:
        prompt_with_ocr = (
            "Analyze this product photo and return ONLY the structured catalog JSON. "
            "Image 1 is the original product photo (use for colors and appearance); "
            "Image 2 is OpenCV contrast-enhanced for reading fine packaging/label print."
            + ocr_block
            + notes_block
        )
        contents_payload = [prompt_with_ocr, pil_img, enhanced_pil]
    else:
        prompt_with_ocr = "Analyze this product photo and return ONLY the structured catalog JSON." + ocr_block + notes_block
        contents_payload = [prompt_with_ocr, pil_img]

    last_error = None
    t0 = time.monotonic()
    deadline = t0 + float(max(25, int(getattr(Config, "GEMINI_TIMEOUT_SECONDS", 45))))

    for model in models_to_try:
        if not model:
            continue
        if time.monotonic() >= deadline and model != DEFAULT_MODELS[-1]:
            continue
        for attempt in range(2):
            try:
                logger.info(f"Analyzing product image with model={model} (attempt {attempt + 1})")
                response = client.models.generate_content(
                    model=model,
                    contents=contents_payload,
                    config=_build_gemini_config(types, model, temperature=0.2),
                )
                raw_text = response.text or ""
                cleaned_json = clean_json_text(raw_text)
                data = json.loads(cleaned_json)
                norm = _normalize_catalog_data(
                    data,
                    image_path,
                    source=f"gemini:{model}",
                    ocr_result=ocr_data,
                    input_brief=instructions or "",
                )
                norm["ai_model"] = model
                norm["duration_ms"] = int((time.monotonic() - t0) * 1000)
                norm["token_usage"] = _extract_token_usage(response)
                return norm
            except json.JSONDecodeError as jde:
                logger.warning(f"JSON decode failed for model {model}: {jde}")
                last_error = f"Invalid JSON returned by {model}"
                break
            except Exception as e:
                err_str = str(e)
                logger.warning(f"Gemini generation failed on model={model} attempt={attempt + 1}: {err_str[:220]}")
                last_error = err_str
                if _is_auth_ai_error(err_str, exc=e):
                    logger.warning("Gemini API authentication rejected; aborting retries.")
                    return _generate_offline_fallback(
                        image_path,
                        "Gemini API authentication failed on server. Local catalog draft generated for review.",
                        ocr_result=ocr_data,
                    )
                if _is_model_overloaded_error(err_str, exc=e):
                    # Move straight to next fallback model instead of retrying an overloaded one
                    break
                if _is_retryable_ai_error(err_str, exc=e) and attempt == 0 and (deadline - time.monotonic()) > 8.0:
                    time.sleep(0.5 + random.uniform(0.1, 0.4))
                    continue
                break

    logger.warning(f"All Gemini model attempts failed ({last_error}). Using local fallback.")
    return _generate_offline_fallback(
        image_path,
        "AI service temporarily unavailable or rate-limited. Local catalog draft generated for review.",
        ocr_result=ocr_data,
    )


def generate_catalog_from_prompt_gemini(
    prompt_text: str,
    brand_hint: str = "",
    category_hint: str = "",
    price_hint: str = "",
    model_name: str = None,
    api_key: str = None,
) -> dict:
    """Generates validated structured product catalog JSON from a text brief via Google GenAI."""
    client = get_genai_client(api_key)
    if not client:
        return {}

    from google.genai import types

    models_to_try = []
    if model_name:
        models_to_try.append(model_name)
    for m in DEFAULT_MODELS:
        if m not in models_to_try:
            models_to_try.append(m)

    hints = []
    if brand_hint:
        hints.append(f"Brand hint: {brand_hint}")
    if category_hint:
        hints.append(f"Category hint: {category_hint}")
    if price_hint:
        hints.append(f"Price hint: {price_hint}")
    hints_block = ("\nAdditional structured hints:\n- " + "\n- ".join(hints)) if hints else ""

    full_prompt = (
        f"PRODUCT BRIEF / INPUT TEXT (only state specifications grounded in the brief or unmistakably standard for the exact named model; mark unverified fields in suggested_fields):\n"
        f"{prompt_text}{hints_block}\n\nReturn ONLY a valid JSON object matching the schema."
    )

    deadline = time.monotonic() + float(max(25, int(getattr(Config, "GEMINI_TIMEOUT_SECONDS", 45))))
    for model in models_to_try:
        if not model:
            continue
        if time.monotonic() >= deadline and model != DEFAULT_MODELS[-1]:
            continue
        for attempt in range(2):
            try:
                logger.info(f"Generating catalog record from text brief with model={model} (attempt {attempt + 1})")
                response = client.models.generate_content(
                    model=model,
                    contents=full_prompt,
                    config=_build_gemini_config(types, model, temperature=0.25),
                )
                cleaned = clean_json_text(response.text or "")
                data = json.loads(cleaned)
                normalized = _normalize_catalog_data(data, "", source=f"gemini:{model}", input_brief=prompt_text)
                normalized["image_path"] = ""
                return normalized
            except Exception as exc:
                err_str = str(exc)
                logger.warning(f"Gemini text generation failed on {model}: {err_str[:220]}")
                if _is_auth_ai_error(err_str, exc=exc):
                    return {}
                if _is_model_overloaded_error(err_str, exc=exc):
                    break
                if _is_retryable_ai_error(err_str, exc=exc) and attempt == 0 and (deadline - time.monotonic()) > 8.0:
                    time.sleep(0.5 + random.uniform(0.1, 0.4))
                    continue
                break
    return {}


def generate_prompt_offline_fallback(
    prompt_text: str,
    brand_hint: str = "",
    category_hint: str = "",
    price_hint: str = "",
    reason: str = "",
) -> dict:
    """Produces a clean structured catalog draft from prompt hints when AI APIs are unavailable."""
    clean_prompt = security_service.sanitize_text_field(prompt_text, 400)
    short_title = (clean_prompt.split("\n")[0].split(",")[0].strip() or "Catalog Product")[:80]
    brand = security_service.sanitize_text_field(brand_hint, 100) or "Unspecified Brand"
    category = security_service.sanitize_text_field(category_hint, 100) or "General Merchandise"
    price = security_service.sanitize_text_field(price_hint, 60) or "Not Available"

    signals = ocr_service.extract_structured_ocr_signals(prompt_text)
    if price == "Not Available" and signals.get("prices"):
        price = signals["prices"][0]
    model = signals["models"][0] if signals.get("models") else None
    dims = signals["dimensions"][0] if signals.get("dimensions") else "Not Available"

    return {
        "product_name": short_title,
        "brand": brand,
        "model": model,
        "category": category,
        "price": price,
        "dimensions": dims,
        "short_description": f"{short_title} — {clean_prompt[:140]}",
        "description": f"Catalog listing generated from product brief: {clean_prompt}. Review and refine technical specifications before publishing.",
        "features": [
            "Pending detailed specification review",
            "Structured catalog metadata ready for editing",
        ],
        "specifications": {
            "Category": category,
            "Brand": brand,
            "Catalog Status": "Draft Ready for Review",
        },
        "selling_points": [
            "Ready for multi-channel catalog export",
        ],
        "tags": [
            "catalog",
            category.lower().replace(" ", "-"),
            short_title.lower().replace(" ", "-")[:32],
        ],
        "seo_title": f"{short_title} | {brand}"[:60],
        "seo_description": f"Explore specifications and commercial details for {short_title} by {brand}."[:160],
        "ocr_text": "",
        "ocr_source": "text_brief",
        "ocr_signals": signals,
        "verified_fields": ["price"] if signals.get("prices") else [],
        "suggested_fields": ["product_name", "description", "features", "specifications", "selling_points", "tags"],
        "field_confidence": {"product_name": 0.45, "brand": 0.7 if brand_hint else 0.15},
        "confidence_score": 0.4,
        "needs_verification": True,
        "extraction_source": "offline_fallback",
        "image_path": "",
        "warning": reason,
    }


def _generate_offline_fallback(image_path: str, reason: str, ocr_result: dict = None) -> dict:
    """
    Generates a clean, honest local catalog draft using image metadata and any OCR signals
    without inventing false technical specs.
    """
    filename = os.path.basename(image_path) if image_path else "product_image.jpg"
    base_name = os.path.splitext(filename)[0]
    clean_title = re.sub(r"^(?:suchit|prod)_[a-f0-9]+_", "", base_name)
    clean_title = re.sub(r"[-_]+", " ", clean_title).strip().title()
    if not clean_title or clean_title.lower() in ("product", "image", "upload"):
        clean_title = "New Product Catalog Item"

    ocr = ocr_result or {}
    ocr_text = (ocr.get("ocr_text") or "").strip()
    signals = ocr.get("signals") or {}
    logos = ocr.get("logos") or []
    quality = ocr.get("quality") or {}

    brand = logos[0]["brand"] if logos else "Unspecified Brand"
    price = signals["prices"][0] if signals.get("prices") else "Not Available"
    model = signals["models"][0] if signals.get("models") else None
    dims = signals["dimensions"][0] if signals.get("dimensions") else "Not Available"

    specifications = {}
    if image_path and os.path.exists(image_path):
        try:
            with Image.open(image_path) as img:
                specifications["Image Resolution"] = f"{img.width}x{img.height}"
                specifications["Color Mode"] = img.mode
                specifications["File Format"] = img.format or "JPEG"
        except Exception:
            pass
    if signals.get("capacities"):
        specifications["Detected Label Tokens"] = ", ".join(signals["capacities"][:5])
    if signals.get("barcodes"):
        specifications["Detected Barcodes / QR"] = ", ".join(signals["barcodes"][:4])

    verified_fields = []
    if logos:
        verified_fields.append("brand")
    if signals.get("prices"):
        verified_fields.append("price")
    if signals.get("models"):
        verified_fields.append("model")
    if signals.get("dimensions"):
        verified_fields.append("dimensions")

    return {
        "product_name": clean_title,
        "brand": brand,
        "model": model,
        "category": "General Merchandise",
        "price": price,
        "dimensions": dims,
        "short_description": f"Local catalog draft prepared for {clean_title}. Manual review recommended.",
        "description": f"Catalog draft generated locally for '{clean_title}'. Review and complete technical specifications, pricing, and brand details before publishing.",
        "features": [
            "Pending detailed specification review",
            "Verified local image media attached",
        ],
        "specifications": specifications or {"Review Status": "Draft Ready for Verification"},
        "selling_points": [
            "Ready for manual enrichment and verification",
        ],
        "tags": ["catalog", "draft", clean_title.lower().replace(" ", "-")],
        "seo_title": f"{clean_title} | Product Catalog"[:60],
        "seo_description": f"Explore catalog details and specifications for {clean_title}."[:160],
        "ocr_text": ocr_text,
        "ocr_source": ocr.get("ocr_source") or "local_opencv_metadata",
        "ocr_signals": signals,
        "verified_fields": verified_fields,
        "suggested_fields": ["product_name", "category", "features", "description", "selling_points"],
        "field_confidence": {
            "product_name": 0.35,
            "brand": 0.75 if logos else 0.15,
            "price": 0.7 if signals.get("prices") else 0.1,
            "model": 0.7 if signals.get("models") else 0.1,
        },
        "confidence_score": 0.35 if not ocr_text else 0.52,
        "needs_verification": True,
        "quality_score": quality.get("quality_score", 75.0),
        "quality_notes": quality.get("quality_notes", []),
        "extraction_source": "offline_fallback",
        "warning": reason,
    }


def _normalize_catalog_data(
    data: dict,
    image_path: str,
    source: str,
    ocr_result: dict = None,
    input_brief: str = "",
) -> dict:
    """
    Validates, sanitizes, and anti-hallucination checks AI-generated catalog payloads.
    Reconciles verified vs suggested fields and calibrates confidence scores.
    """
    product_name = str(data.get("product_name") or "Unnamed Product").strip()
    brand = str(data.get("brand") or "Unspecified Brand").strip()
    category = str(data.get("category") or "General Merchandise").strip()
    price = str(data.get("price") or "Not Available").strip()
    dimensions = str(data.get("dimensions") or "Not Available").strip()
    model = str(data.get("model")).strip() if data.get("model") else None

    short_desc = str(data.get("short_description") or f"{product_name} by {brand}.").strip()
    desc = str(data.get("description") or short_desc).strip()

    # Combine all textual ground truth (Cloud Vision OCR + Gemini visible_label_text + brief)
    ocr = ocr_result or {}
    cloud_ocr_text = (ocr.get("ocr_text") or "").strip()
    ai_visible_text = str(data.get("visible_label_text") or "").strip()
    combined_ocr = "\n".join(part for part in (cloud_ocr_text, ai_visible_text) if part).strip()
    ocr_source = ocr.get("ocr_source") or ("gemini_ocr" if ai_visible_text else "multimodal_vision")
    evidence_corpus = f"{combined_ocr}\n{input_brief}".upper()
    signals = ocr_service.extract_structured_ocr_signals(combined_ocr or input_brief)

    # Anti-hallucination guard on features, selling_points & specs (strip unprinted regulatory claims)
    check_grounding = bool(image_path or input_brief)
    raw_features = data.get("features", [])
    if isinstance(raw_features, str):
        raw_features = [f.strip() for f in raw_features.split(",") if f.strip()]
    features = []
    seen_features = set()
    hallucination_warnings = []
    for f in (raw_features if isinstance(raw_features, list) else []):
        f_txt = str(f).strip()
        if not f_txt:
            continue
        f_up = f_txt.upper()
        unverified_cert = next(
            (cert for cert in _CERT_GUARD_TOKENS if re.search(rf"\b{re.escape(cert)}\b", f_up) and cert not in evidence_corpus),
            None,
        )
        if unverified_cert and check_grounding:
            hallucination_warnings.append(f"Filtered unverified '{unverified_cert}' claim not found in source evidence.")
            continue
        if f_txt.lower() not in seen_features:
            seen_features.add(f_txt.lower())
            features.append(f_txt)
    if not features:
        features = ["Product features require manual confirmation"]

    # Normalize specifications (supports both dict and Pydantic SpecItem list)
    raw_specs = data.get("specifications", {})
    specifications = {}
    if isinstance(raw_specs, dict):
        for k, v in raw_specs.items():
            if k and v is not None and str(v).strip():
                specifications[str(k).strip()] = str(v).strip()
    elif isinstance(raw_specs, list):
        for item in raw_specs:
            if isinstance(item, dict):
                if "key" in item and "value" in item and str(item["key"]).strip():
                    specifications[str(item["key"]).strip()] = str(item["value"]).strip()
                else:
                    for k, v in item.items():
                        if k and v is not None:
                            specifications[str(k).strip()] = str(v).strip()

    # Guard certification / compliance / IP-rating keys in specifications
    for sk in list(specifications.keys()):
        val_up = f"{sk} {specifications[sk]}".upper()
        if any(tok in sk.upper() for tok in ("CERTIF", "COMPLIANCE", "WARRANTY")):
            if check_grounding and not any(cert in evidence_corpus for cert in _CERT_GUARD_TOKENS):
                if "unverified" not in specifications[sk].lower():
                    specifications[sk] = f"{specifications[sk]} (unverified)"
                    hallucination_warnings.append(f"Marked '{sk}' as unverified (not observed in source evidence).")
        else:
            unverified_spec_cert = next(
                (cert for cert in _CERT_GUARD_TOKENS if re.search(rf"\b{re.escape(cert)}\b", val_up) and cert not in evidence_corpus),
                None,
            )
            if unverified_spec_cert and check_grounding and "unverified" not in specifications[sk].lower():
                specifications[sk] = f"{specifications[sk]} (unverified)"
                hallucination_warnings.append(f"Marked '{unverified_spec_cert}' in '{sk}' as unverified.")

    raw_usp = data.get("selling_points", [])
    selling_points = []
    seen_usp = set()
    for u in (raw_usp if isinstance(raw_usp, list) else []):
        u_txt = str(u).strip()
        if not u_txt:
            continue
        u_up = u_txt.upper()
        unverified_usp_cert = next(
            (cert for cert in _CERT_GUARD_TOKENS if re.search(rf"\b{re.escape(cert)}\b", u_up) and cert not in evidence_corpus),
            None,
        )
        if unverified_usp_cert and check_grounding:
            hallucination_warnings.append(f"Filtered unverified '{unverified_usp_cert}' selling point.")
            continue
        if u_txt.lower() not in seen_usp:
            seen_usp.add(u_txt.lower())
            selling_points.append(u_txt)

    raw_tags = data.get("tags", [])
    if isinstance(raw_tags, list):
        tags = list(dict.fromkeys(str(t).strip().lower() for t in raw_tags if str(t).strip()))[:15]
    elif isinstance(raw_tags, str):
        tags = list(dict.fromkeys(t.strip().lower() for t in raw_tags.split(",") if t.strip()))[:15]
    else:
        tags = []

    raw_seo_title = str(data.get("seo_title") or f"{product_name} - {brand}").strip()
    seo_title = raw_seo_title[:60] if len(raw_seo_title) <= 60 else (raw_seo_title[:57].rsplit(" ", 1)[0] or raw_seo_title[:57])
    raw_seo_desc = str(data.get("seo_description") or short_desc).strip()
    seo_desc = raw_seo_desc[:160] if len(raw_seo_desc) <= 160 else (raw_seo_desc[:157].rsplit(" ", 1)[0] or raw_seo_desc[:157])

    # Normalize field_confidence (dict or list of ConfidenceItem)
    field_confidence = {}
    raw_fc = data.get("field_confidence")
    if isinstance(raw_fc, dict):
        for k, v in raw_fc.items():
            try:
                field_confidence[str(k)] = round(max(0.0, min(1.0, float(v))), 2)
            except (TypeError, ValueError):
                pass
    elif isinstance(raw_fc, list):
        for item in raw_fc:
            if isinstance(item, dict) and item.get("field") is not None:
                try:
                    field_confidence[str(item["field"])] = round(max(0.0, min(1.0, float(item["score"]))), 2)
                except (TypeError, ValueError):
                    pass

    verified_fields = [str(x).strip() for x in (data.get("verified_fields") or []) if str(x).strip()]
    suggested_fields = [str(x).strip() for x in (data.get("suggested_fields") or []) if str(x).strip()]

    # Reconcile: estimated or missing prices/dimensions cannot claim verified status
    for check_field, check_val in (("price", price), ("dimensions", dimensions), ("model", model or "")):
        low_v = check_val.lower()
        is_uncertain = (not check_val) or ("estimated" in low_v) or ("not available" in low_v) or (low_v == "n/a")
        if is_uncertain and check_field in verified_fields:
            verified_fields.remove(check_field)
            if check_field not in suggested_fields:
                suggested_fields.append(check_field)
        if is_uncertain and check_field in field_confidence:
            field_confidence[check_field] = min(field_confidence[check_field], 0.5)

    if brand.lower() in ("unspecified", "unspecified brand", "") and "brand" in verified_fields:
        verified_fields.remove("brand")

    # Calibrate overall confidence
    try:
        raw_conf = float(data.get("overall_confidence") or 0.78)
    except (TypeError, ValueError):
        raw_conf = 0.75
    raw_conf = max(0.0, min(1.0, raw_conf))

    quality = ocr.get("quality") or {}
    quality_score = float(quality.get("quality_score") or 80.0)
    if image_path and quality_score < 50.0:
        raw_conf = min(raw_conf, 0.72)
    if ocr.get("ocr_confidence"):
        raw_conf = round((raw_conf * 0.75) + (float(ocr["ocr_confidence"]) * 0.25), 2)
    else:
        raw_conf = round(raw_conf, 2)

    needs_verification = raw_conf < 0.8 or len(suggested_fields) >= len(verified_fields) or bool(hallucination_warnings)

    product_title = str(data.get("product_title") or product_name).strip()
    subcategory = str(data.get("subcategory") or "").strip()
    product_type = str(data.get("product_type") or "").strip()

    def _clean_str_list(val, max_items=10):
        if isinstance(val, str):
            items = [x.strip() for x in val.split(",") if x.strip()]
        elif isinstance(val, list):
            items = [str(x).strip() for x in val if str(x).strip()]
        else:
            items = []
        return list(dict.fromkeys(items))[:max_items]

    benefits = _clean_str_list(data.get("benefits", []), 8)
    use_cases = _clean_str_list(data.get("use_cases", []), 8)
    search_keywords = _clean_str_list(data.get("search_keywords", []), 15)
    color = str(data.get("color") or "").strip()
    material = str(data.get("material") or "").strip()
    pattern = str(data.get("pattern") or "").strip()
    style = str(data.get("style") or "").strip()
    shape = str(data.get("shape") or "").strip()
    finish = str(data.get("finish") or "").strip()
    image_alt_text = str(data.get("image_alt_text") or f"{product_name} product image").strip()[:200]
    raw_slug = str(data.get("url_slug") or product_name).strip().lower()
    url_slug = re.sub(r"[^a-z0-9]+", "-", raw_slug).strip("-")[:80] or "product"

    result = {
        "product_name": product_name,
        "product_title": product_title,
        "brand": brand,
        "model": model,
        "category": category,
        "subcategory": subcategory,
        "product_type": product_type,
        "price": price,
        "dimensions": dimensions,
        "short_description": short_desc,
        "description": desc,
        "features": features,
        "specifications": specifications,
        "selling_points": selling_points,
        "benefits": benefits,
        "use_cases": use_cases,
        "color": color,
        "material": material,
        "pattern": pattern,
        "style": style,
        "shape": shape,
        "finish": finish,
        "tags": tags,
        "search_keywords": search_keywords,
        "seo_title": seo_title,
        "seo_description": seo_desc,
        "image_alt_text": image_alt_text,
        "url_slug": url_slug,
        "ocr_text": combined_ocr,
        "ocr_source": ocr_source,
        "ocr_signals": signals,
        "verified_fields": verified_fields,
        "suggested_fields": suggested_fields,
        "field_confidence": field_confidence,
        "confidence_score": raw_conf,
        "needs_verification": needs_verification,
        "quality_score": quality_score,
        "quality_notes": quality.get("quality_notes", []),
        "extraction_source": source,
    }
    if hallucination_warnings:
        result["warning"] = " ".join(hallucination_warnings)
    return result


def regenerate_product_section(
    section: str,
    current_product: dict,
    instructions: str = "",
    image_path: str = "",
    model_name: str = None,
) -> dict:
    """
    Targeted regeneration of a single product section ('basic', 'description', 'attributes', 'seo')
    preserving unrelated manual edits and minimizing AI token consumption.
    """
    section = (section or "").strip().lower()
    if section not in ("basic", "description", "attributes", "seo"):
        raise ValueError("Invalid section for regeneration")

    client = get_genai_client()
    if not client:
        return {"success": False, "error": "Gemini AI key is not configured on the server."}

    from google.genai import types
    t0 = time.monotonic()

    section_prompts = {
        "basic": (
            "Return ONLY a JSON object with keys: product_name, product_title, category, subcategory, brand, product_type. "
            "Do not invent unprinted brand names."
        ),
        "description": (
            "Return ONLY a JSON object with keys: short_description, description, features (array of strings), "
            "selling_points (array of strings), benefits (array of strings), use_cases (array of strings). "
            "Ground strictly in existing facts and visible image traits; do not invent certifications or specs."
        ),
        "attributes": (
            "Return ONLY a JSON object with keys: color, material, pattern, style, shape, finish, "
            "specifications (array of {\"key\": string, \"value\": string}). Leave unobservable values empty."
        ),
        "seo": (
            "Return ONLY a JSON object with keys: seo_title (<=60 chars), seo_description (<=160 chars), "
            "search_keywords (array), tags (array), image_alt_text, url_slug."
        ),
    }

    context_summary = {
        "product_name": current_product.get("product_name", ""),
        "product_title": current_product.get("product_title", ""),
        "category": current_product.get("category", ""),
        "subcategory": current_product.get("subcategory", ""),
        "brand": current_product.get("brand", ""),
        "product_type": current_product.get("product_type", ""),
        "short_description": current_product.get("short_description", ""),
        "features": current_product.get("features", []),
        "color": current_product.get("color", ""),
        "material": current_product.get("material", ""),
    }
    prompt_text = (
        f"Regenerate ONLY the '{section}' section for this product.\n"
        f"{section_prompts[section]}\n"
        f"Current product context: {json.dumps(context_summary, ensure_ascii=False)}\n"
        f"Additional user instructions: {(instructions or 'None').strip()[:600]}"
    )

    contents = [prompt_text]
    pil_img = None
    if image_path and os.path.isfile(image_path):
        try:
            with Image.open(image_path) as raw_img:
                raw_img.load()
                pil_img = raw_img.copy()
            contents.append(pil_img)
        except Exception:
            pass

    models_to_try = [model_name] if model_name else []
    for m in DEFAULT_MODELS:
        if m not in models_to_try:
            models_to_try.append(m)

    for model in models_to_try:
        if not model:
            continue
        for attempt in range(2):
            try:
                kwargs = {
                    "system_instruction": CATALOG_EXTRACTION_PROMPT,
                    "response_mime_type": "application/json",
                    "temperature": 0.25,
                    "max_output_tokens": 1500,
                }
                thinking_cls = getattr(types, "ThinkingConfig", None)
                if thinking_cls is not None:
                    level = "MINIMAL" if "flash-lite" in model.lower() else "LOW"
                    kwargs["thinking_config"] = thinking_cls(thinking_level=level)

                resp = client.models.generate_content(
                    model=model,
                    contents=contents,
                    config=types.GenerateContentConfig(**kwargs),
                )
                parsed = json.loads(clean_json_text(resp.text or ""))
                # Normalize specifications if list of {key, value}
                if section == "attributes" and isinstance(parsed.get("specifications"), list):
                    spec_dict = {}
                    for it in parsed["specifications"]:
                        if isinstance(it, dict) and it.get("key"):
                            spec_dict[str(it["key"]).strip()] = str(it.get("value") or "").strip()
                    parsed["specifications"] = spec_dict
                if section == "seo" and parsed.get("url_slug"):
                    parsed["url_slug"] = re.sub(r"[^a-z0-9]+", "-", str(parsed["url_slug"]).lower()).strip("-")[:80]
                return {
                    "success": True,
                    "section": section,
                    "data": parsed,
                    "ai_model": model,
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                    "token_usage": _extract_token_usage(resp),
                }
            except Exception as exc:
                logger.warning(f"Section regeneration failed on {model} (attempt {attempt + 1}): {str(exc)[:180]}")
                if _is_auth_ai_error(str(exc), exc=exc):
                    return {"success": False, "error": "Gemini API authentication failed on server."}
                if _is_retryable_ai_error(str(exc), exc=exc) and attempt == 0:
                    time.sleep(0.6 + random.uniform(0.1, 0.3))
                    continue
                break

    return {"success": False, "error": "AI service temporarily unavailable for section regeneration."}
