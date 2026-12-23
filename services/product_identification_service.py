"""
ProductIdentificationService:
Extracts commercial product identity (brand, model name/number, series, variant,
storage/capacity, color variant, SKU, barcode/GTIN) from product image + OCR + user hints
and generates optimized web search queries.
"""
import json
import logging
import os
import time
from typing import List, Optional
from PIL import Image
from pydantic import BaseModel, Field

from config import Config
from services import gemini_service, ocr_service

logger = logging.getLogger("product_catalog.identify")


class ProductIdentificationSchema(BaseModel):
    brand_name: str = Field(default="Unspecified", description="Identified brand name if readable/recognizable, else 'Unspecified'.")
    product_name: str = Field(default="", description="Specific commercial product name if identifiable.")
    model_name: str = Field(default="", description="Official model name (e.g., iPhone 13, Airdopes 131 Pro, WH-1000XM5).")
    model_number: str = Field(default="", description="Exact model number/code if readable or unmistakably known (e.g., A2633, SM-S918B).")
    product_series: str = Field(default="", description="Product line/series (e.g., Galaxy S, Airdopes, ThinkPad).")
    manufacturer: str = Field(default="", description="Manufacturer or parent company if known.")
    category: str = Field(default="General", description="Primary product category (e.g., Smartphones, Laptops, Headphones & Earbuds, Skincare & Cosmetics, Clothing, Home Appliances, Food Products).")
    subcategory: str = Field(default="", description="Specific subcategory.")
    product_variant: str = Field(default="", description="Identified variant (e.g., 128GB Midnight, Pro, TWS).")
    storage_or_capacity: str = Field(default="", description="Storage, RAM, volume, or capacity if visible/known (e.g., 128GB, 200ml).")
    color_variant: str = Field(default="", description="Official or observed color variant.")
    sku: str = Field(default="", description="SKU or product code if visible on label/packaging.")
    barcode_gtin: str = Field(default="", description="EAN/UPC/GTIN barcode digits if visible or detected.")
    distinguishing_features: List[str] = Field(default_factory=list, description="Key visual identifiers (logo, camera layout, port style, label text).")
    is_product: bool = Field(default=True, description="True if image shows a sellable commercial or handmade product. False if image is a person/selfie, animal, landscape, screenshot/UI, meme, document, or non-product scene.")
    non_product_reason: str = Field(default="", description="Brief explanation if is_product is false.")
    is_unbranded_or_custom: bool = Field(default=False, description="True if item appears handmade, generic, unbranded, or custom-made.")
    identification_confidence: float = Field(default=0.5, ge=0.0, le=1.0, description="Confidence 0.0-1.0 in commercial product identity.")
    search_queries: List[str] = Field(default_factory=list, description="2-4 targeted web search queries to find the exact official product page and Indian retail pricing.")


IDENTIFICATION_PROMPT = """
You are an expert commercial product identification specialist.
Analyze the product image, OCR label/barcode signals, and any user-provided hints to IDENTIFY the exact commercial product.
Focus on:
0. PRODUCT CHECK: First verify whether the image depicts an actual sellable product (commercial or handmade item). If the image is a person/selfie/portrait, animal, nature/landscape, software screenshot, document/text-only, meme, or non-product scene, set `is_product = false`, explain briefly in `non_product_reason`, and leave `search_queries` empty.
1. Brand logos, printed model names, model numbers, serial/SKU codes, and barcodes/GTINs.
2. Exact hardware/packaging visual signatures and physical form factor (e.g., over-ear headphones vs neckband vs TWS earbuds, camera module layout, bottle typography, sneaker silhouette).
3. CRITICAL FORM-FACTOR CONSISTENCY: Never guess a model whose form factor contradicts the image (e.g., never name an in-ear/neckband model for over-ear headphones). If the exact model number is not printed or 100% certain, leave `model_number = ""` and set `product_name` to the accurate commercial brand + series/type (e.g., "boAt Rockerz Over-Ear Wireless Headphones with RGB LED").
4. If the product is clearly unbranded, handmade, artwork, or custom-made (and IS a sellable product), set `is_unbranded_or_custom = true` and `brand_name = "Unspecified"`.
5. Never invent a model number or brand if not supported by visual/OCR/user evidence.
6. Generate 2-4 crisp `search_queries` (including official spec query and India price query when commercial).
Return ONLY valid JSON matching the schema.
"""


def identify_product_from_image(
    image_path: str,
    ocr_result: dict = None,
    hints: dict = None,
    model_name: str = None,
) -> dict:
    t0 = time.monotonic()
    hints = hints or {}
    ocr_data = ocr_result if ocr_result is not None else ocr_service.run_ocr_pipeline(image_path)
    signals = ocr_data.get("signals") or {}

    hint_brand = (hints.get("brand") or "").strip()
    hint_model = (hints.get("model_number") or "").strip()
    hint_barcode = (hints.get("barcode") or "").strip()
    hint_url = (hints.get("product_url") or "").strip()
    hint_notes = (hints.get("instructions") or "").strip()

    if not hint_barcode and signals.get("barcodes"):
        hint_barcode = signals["barcodes"][0]

    client = gemini_service.get_genai_client()
    if not client or not image_path or not os.path.isfile(image_path):
        fallback_name = " ".join(p for p in (hint_brand, hint_model) if p).strip() or "Unidentified Product"
        queries = [q for q in (f"{fallback_name} official specifications", f"{fallback_name} price India") if fallback_name != "Unidentified Product"]
        return {
            "brand_name": hint_brand or "Unspecified",
            "product_name": fallback_name,
            "model_name": hint_model,
            "model_number": hint_model,
            "product_series": "",
            "manufacturer": hint_brand,
            "category": "General",
            "subcategory": "",
            "product_variant": "",
            "storage_or_capacity": "",
            "color_variant": "",
            "sku": "",
            "barcode_gtin": hint_barcode,
            "distinguishing_features": [],
            "is_unbranded_or_custom": not bool(hint_brand or hint_model or hint_barcode),
            "identification_confidence": 0.65 if (hint_brand and hint_model) else 0.25,
            "search_queries": queries,
            "ocr_text": ocr_data.get("ocr_text", ""),
            "ocr_signals": signals,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "token_usage": {"prompt_tokens": 0, "output_tokens": 0, "total_tokens": 0},
        }

    from google.genai import types
    with Image.open(image_path) as raw_img:
        raw_img.load()
        pil_img = raw_img.copy()

    prompt_parts = [IDENTIFICATION_PROMPT]
    if ocr_data.get("ocr_text"):
        prompt_parts.append(f"OCR LABEL TEXT:\n{ocr_data['ocr_text'][:1400]}")
    if signals:
        prompt_parts.append(f"OCR SIGNALS: models={signals.get('models', [])}, barcodes={signals.get('barcodes', [])}")
    if any((hint_brand, hint_model, hint_barcode, hint_url, hint_notes)):
        prompt_parts.append(
            f"USER HINTS: brand={hint_brand!r}, model_number={hint_model!r}, barcode={hint_barcode!r}, url={hint_url!r}, notes={hint_notes!r}"
        )

    models_to_try = [model_name] if model_name else []
    for m in Config.GEMINI_ALLOWED_MODELS:
        if m not in models_to_try:
            models_to_try.append(m)

    for model in models_to_try:
        if not model:
            continue
        for attempt in range(2):
            try:
                kwargs = {
                    "response_mime_type": "application/json",
                    "response_schema": ProductIdentificationSchema,
                    "temperature": 0.15,
                    "max_output_tokens": 1200,
                }
                thinking_cls = getattr(types, "ThinkingConfig", None)
                if thinking_cls is not None:
                    level = "MINIMAL" if "flash-lite" in model.lower() else "LOW"
                    kwargs["thinking_config"] = thinking_cls(thinking_level=level)

                resp = client.models.generate_content(
                    model=model,
                    contents=["\n\n".join(prompt_parts), pil_img],
                    config=types.GenerateContentConfig(**kwargs),
                )
                parsed = json.loads(gemini_service.clean_json_text(resp.text or ""))
                # Apply explicit user overrides cleanly
                if hint_brand and parsed.get("brand_name", "").lower() in ("", "unspecified"):
                    parsed["brand_name"] = hint_brand
                if hint_model and not parsed.get("model_number"):
                    parsed["model_number"] = hint_model
                if hint_barcode and not parsed.get("barcode_gtin"):
                    parsed["barcode_gtin"] = hint_barcode

                if not parsed.get("search_queries"):
                    base_q = " ".join(
                        p for p in (parsed.get("brand_name"), parsed.get("model_name") or parsed.get("product_name"), parsed.get("model_number"))
                        if p and p.lower() != "unspecified"
                    ).strip()
                    if base_q:
                        parsed["search_queries"] = [
                            f"{base_q} official specifications",
                            f"{base_q} price India amazon flipkart",
                        ]

                parsed["ocr_text"] = ocr_data.get("ocr_text", "")
                parsed["ocr_signals"] = signals
                parsed["duration_ms"] = int((time.monotonic() - t0) * 1000)
                parsed["token_usage"] = gemini_service._extract_token_usage(resp)
                parsed["ai_model"] = model
                return parsed
            except Exception as exc:
                err_s = str(exc)
                logger.warning(f"Identification failed on {model} (attempt {attempt + 1}): {err_s[:180]}")
                if gemini_service._is_auth_ai_error(err_s, exc=exc):
                    break
                if gemini_service._is_model_overloaded_error(err_s, exc=exc) or "429" in err_s or "RESOURCE_EXHAUSTED" in err_s:
                    break
                if gemini_service._is_retryable_ai_error(err_s, exc=exc) and attempt == 0:
                    time.sleep(0.4)
                    continue
                break

    return {
        "brand_name": hint_brand or "Unspecified",
        "product_name": hint_model or "Unidentified Product",
        "model_name": hint_model,
        "model_number": hint_model,
        "category": "General",
        "barcode_gtin": hint_barcode,
        "is_unbranded_or_custom": True,
        "identification_confidence": 0.2,
        "search_queries": [],
        "ocr_text": ocr_data.get("ocr_text", ""),
        "ocr_signals": signals,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "token_usage": {"prompt_tokens": 0, "output_tokens": 0, "total_tokens": 0},
    }
