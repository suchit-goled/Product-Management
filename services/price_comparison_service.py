"""
PriceComparisonService:
Retrieves and normalizes real-time exact-variant pricing across Indian and official retailers
(Official Brand Store, Amazon India, Flipkart, Croma, Reliance Digital, Vijay Sales),
with dedicated short-TTL caching (PRICE_CACHE_TTL_SECONDS) separate from stable specs.
"""
from datetime import datetime
import hashlib
import json
import logging
from typing import List
from pydantic import BaseModel, Field

from config import Config
from services import cache_service, gemini_service

logger = logging.getLogger("product_catalog.pricing")


class PriceRowSchema(BaseModel):
    retailer: str = Field(description="Retailer name (e.g., Official Store, Amazon India, Flipkart, Croma, Reliance Digital, Vijay Sales).")
    mrp: str = Field(default="Unavailable", description="Maximum Retail Price with currency symbol or 'Unavailable'.")
    selling_price: str = Field(default="Price unavailable", description="Standard current selling price (excluding bank/exchange discounts) or 'Price unavailable'.")
    discount: str = Field(default="", description="Discount percentage if applicable, else empty.")
    availability: str = Field(default="Check retailer", description="In Stock / Out of Stock / Check retailer.")
    product_link: str = Field(default="", description="Exact URL from search results if available, else empty.")


class PriceComparisonResultSchema(BaseModel):
    currency: str = Field(default="INR")
    mrp: str = Field(default="Price unavailable")
    selling_price: str = Field(default="Price unavailable")
    discount_pct: str = Field(default="")
    lowest_verified_price: str = Field(default="Price unavailable")
    seller_name: str = Field(default="")
    availability: str = Field(default="Unavailable")
    pricing_source: str = Field(default="")
    rows: List[PriceRowSchema] = Field(default_factory=list)


def research_exact_variant_prices(
    brand: str,
    product_name: str,
    model_number: str = "",
    variant: str = "",
    search_results: list = None,
    force_refresh: bool = False,
) -> dict:
    """
    Researches exact-variant pricing (prioritizing INR / Indian retailers).
    Caches pricing separately using Config.PRICE_CACHE_TTL_SECONDS.
    Never invents prices; returns 'Price unavailable' if not verifiable.
    """
    query_key = f"{brand}|{product_name}|{model_number}|{variant}".lower().strip()
    cache_k = "price:" + hashlib.sha256(query_key.encode("utf-8")).hexdigest()[:24]
    if not force_refresh:
        cached = cache_service.cache_get(cache_k)
        if cached is not None:
            return cached

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    client = gemini_service.get_genai_client()
    if not client or not product_name or product_name.lower() in ("unidentified product", "unnamed product"):
        return {
            "currency": "INR",
            "mrp": "Price unavailable",
            "selling_price": "Price unavailable",
            "discount_pct": "",
            "lowest_verified_price": "Price unavailable",
            "seller_name": "",
            "availability": "Unavailable",
            "pricing_source": "",
            "price_last_updated": now_str,
            "price_comparison": [],
        }

    from google.genai import types
    sources_ctx = [
        {"title": r.get("title", ""), "url": r.get("url", ""), "price_hint": r.get("price_hint", ""), "snippet": r.get("snippet", "")[:200]}
        for r in (search_results or [])[:8]
    ]
    prompt = (
        "Find current verified retail pricing in India (INR, ₹) for this EXACT product & variant:\n"
        f"Brand: {brand} | Product: {product_name} | Model Number: {model_number or 'N/A'} | Variant: {variant or 'Standard'}\n\n"
        "STRICT PRICING RULES:\n"
        "1. Prioritize Official Brand Store, Amazon India, Flipkart, Croma, Reliance Digital, and Vijay Sales.\n"
        "2. Match the EXACT model and variant (do NOT mix different storage/RAM/size configurations).\n"
        "3. Exclude conditional bank card offers, EMI, or exchange discounts from selling_price.\n"
        "4. NEVER invent prices. If pricing cannot be verified, set 'Price unavailable'.\n"
        "5. Only put a `product_link` if it came from the search results or Google Search grounding.\n\n"
        f"EXISTING SEARCH CONTEXT: {json.dumps(sources_ctx, ensure_ascii=False)}"
    )

    tool_modes = (False,) if cache_service.cache_get("gemini_gs_quota_exhausted") else (True, False)
    for model in Config.GEMINI_ALLOWED_MODELS:
        if not model:
            continue
        for use_tools in tool_modes:
            try:
                kwargs = {
                    "response_mime_type": "application/json",
                    "response_schema": PriceComparisonResultSchema,
                    "temperature": 0.1,
                    "max_output_tokens": 1200,
                }
                if use_tools:
                    kwargs["tools"] = [types.Tool(google_search=types.GoogleSearch())]
                thinking_cls = getattr(types, "ThinkingConfig", None)
                if thinking_cls is not None:
                    level = "MINIMAL" if "flash-lite" in model.lower() else "LOW"
                    kwargs["thinking_config"] = thinking_cls(thinking_level=level)

                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**kwargs),
                )
                parsed = json.loads(gemini_service.clean_json_text(resp.text or ""))
                grounding_urls = []
                cands = getattr(resp, "candidates", None) or []
                if cands:
                    gm = getattr(cands[0], "grounding_metadata", None)
                    for ch in (getattr(gm, "grounding_chunks", None) or []):
                        w = getattr(ch, "web", None)
                        if w and getattr(w, "uri", None):
                            grounding_urls.append(w.uri)

                rows = []
                for row in (parsed.get("rows") or []):
                    row["last_checked"] = now_str
                    rows.append(row)

                out = {
                    "currency": parsed.get("currency") or "INR",
                    "mrp": parsed.get("mrp") or "Price unavailable",
                    "selling_price": parsed.get("selling_price") or "Price unavailable",
                    "discount_pct": parsed.get("discount_pct") or "",
                    "lowest_verified_price": parsed.get("lowest_verified_price") or parsed.get("selling_price") or "Price unavailable",
                    "seller_name": parsed.get("seller_name") or "",
                    "availability": parsed.get("availability") or "Unavailable",
                    "pricing_source": parsed.get("pricing_source") or "",
                    "price_last_updated": now_str,
                    "price_comparison": rows,
                    "grounding_urls": grounding_urls,
                }
                cache_service.cache_set(cache_k, out, ttl_seconds=Config.PRICE_CACHE_TTL_SECONDS)
                return out
            except Exception as exc:
                err_s = str(exc)
                logger.warning(f"Price comparison failed on {model} (tools={use_tools}): {err_s[:180]}")
                if gemini_service._is_auth_ai_error(err_s, exc=exc):
                    return {
                        "currency": "INR", "mrp": "Price unavailable", "selling_price": "Price unavailable",
                        "discount_pct": "", "lowest_verified_price": "Price unavailable", "seller_name": "",
                        "availability": "Unavailable", "pricing_source": "", "price_last_updated": now_str,
                        "price_comparison": [],
                    }
                if use_tools and ("429" in err_s or "RESOURCE_EXHAUSTED" in err_s):
                    cache_service.cache_set("gemini_gs_quota_exhausted", True, ttl_seconds=300)
                    tool_modes = (False,)
                    continue
                break

    return {
        "currency": "INR",
        "mrp": "Price unavailable",
        "selling_price": "Price unavailable",
        "discount_pct": "",
        "lowest_verified_price": "Price unavailable",
        "seller_name": "",
        "availability": "Unavailable",
        "pricing_source": "",
        "price_last_updated": now_str,
        "price_comparison": [],
    }
