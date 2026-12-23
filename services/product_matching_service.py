"""
ProductMatchingService:
Compares visual/OCR identification against retrieved web search results to produce
HIGH / MEDIUM / LOW match confidence and up to 5 candidate product matches.
"""
import json
import logging
from typing import List
from pydantic import BaseModel, Field

from config import Config
from services import gemini_service

logger = logging.getLogger("product_catalog.matching")


class CandidateMatch(BaseModel):
    brand: str = Field(default="")
    product_name: str = Field(default="")
    model_number: str = Field(default="")
    variant: str = Field(default="")
    price: str = Field(default="Price unavailable")
    source_website: str = Field(default="")
    source_url: str = Field(default="")
    product_image: str = Field(default="")
    match_confidence: str = Field(default="MEDIUM", description="HIGH, MEDIUM, or LOW")
    match_reason: str = Field(default="")


class MatchingResultSchema(BaseModel):
    overall_confidence: str = Field(default="LOW", description="HIGH, MEDIUM, or LOW")
    needs_candidate_selection: bool = Field(default=False)
    reasoning: str = Field(default="")
    candidates: List[CandidateMatch] = Field(default_factory=list, description="Up to 5 matching commercial products.")


def match_product_candidates(identification: dict, search_payload: dict) -> dict:
    """
    Evaluates identification evidence vs web search results and returns:
    - match_confidence: HIGH | MEDIUM | LOW
    - needs_candidate_selection: bool
    - candidates: up to 5 structured candidates with real source URLs
    """
    is_unbranded = bool(identification.get("is_unbranded_or_custom"))
    results = search_payload.get("results") or []
    grounded_summary = search_payload.get("grounded_summary") or ""
    allowed_urls = {r.get("url") for r in results if r.get("url")}

    if is_unbranded or (not results and not grounded_summary):
        return {
            "match_confidence": "LOW",
            "needs_candidate_selection": False,
            "reasoning": "No verifiable commercial product match found online; generic catalog mode recommended.",
            "candidates": [],
        }

    client = gemini_service.get_genai_client()
    if not client:
        return {
            "match_confidence": "LOW",
            "needs_candidate_selection": False,
            "reasoning": "AI client unavailable for candidate verification.",
            "candidates": [],
        }

    from google.genai import types
    sources_brief = [
        {"title": r.get("title", ""), "url": r.get("url", ""), "domain": r.get("domain", ""), "snippet": r.get("snippet", "")[:240], "price_hint": r.get("price_hint", "")}
        for r in results[:10]
    ]
    prompt = (
        "Compare the visual/OCR product identification with the retrieved web search results.\n"
        "RULES:\n"
        "1. HIGH confidence ONLY when exact model number, verified barcode, or exact brand + variant is clearly confirmed by reliable sources.\n"
        "2. MEDIUM confidence when brand and series match, OR multiple variants/storage options exist (set needs_candidate_selection=true and list up to 5 distinct variants/models).\n"
        "3. LOW confidence when brand or model cannot be reliably confirmed.\n"
        "4. Every candidate `source_url` MUST be copied verbatim from the provided search results (never invent URLs).\n"
        "5. Never invent prices; use 'Price unavailable' if not stated in retrieved sources.\n\n"
        f"IDENTIFICATION: {json.dumps({k: identification.get(k) for k in ('brand_name', 'product_name', 'model_name', 'model_number', 'product_series', 'product_variant', 'storage_or_capacity', 'color_variant', 'barcode_gtin', 'identification_confidence')}, ensure_ascii=False)}\n\n"
        f"SEARCH RESULTS: {json.dumps(sources_brief, ensure_ascii=False)}\n\n"
        f"GROUNDED SUMMARY: {grounded_summary[:2000]}"
    )

    for model in Config.GEMINI_ALLOWED_MODELS:
        if not model:
            continue
        try:
            kwargs = {
                "response_mime_type": "application/json",
                "response_schema": MatchingResultSchema,
                "temperature": 0.1,
                "max_output_tokens": 1400,
            }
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
            cands = []
            for c in (parsed.get("candidates") or [])[:5]:
                src_url = (c.get("source_url") or "").strip()
                if allowed_urls and src_url not in allowed_urls:
                    src_url = next(iter(allowed_urls), "")
                c["source_url"] = src_url
                if not c.get("source_website") and src_url:
                    c["source_website"] = next((r["domain"] for r in results if r["url"] == src_url), "")
                conf = (c.get("match_confidence") or "MEDIUM").upper()
                c["match_confidence"] = conf if conf in ("HIGH", "MEDIUM", "LOW") else "MEDIUM"
                cands.append(c)

            overall = (parsed.get("overall_confidence") or "LOW").upper()
            if overall not in ("HIGH", "MEDIUM", "LOW"):
                overall = "LOW"
            if not cands:
                overall = "LOW"

            return {
                "match_confidence": overall,
                "needs_candidate_selection": bool(parsed.get("needs_candidate_selection")) or (overall == "MEDIUM" and len(cands) > 1),
                "reasoning": parsed.get("reasoning", ""),
                "candidates": cands,
            }
        except Exception as exc:
            logger.warning(f"Matching failed on {model}: {str(exc)[:180]}")
            if gemini_service._is_auth_ai_error(str(exc), exc=exc):
                break
            continue

    # Deterministic fallback if AI matching models hit quota/timeout but real search results exist
    if results:
        brand_l = (identification.get("brand_name") or "").lower()
        name_l = (identification.get("model_name") or identification.get("product_name") or "").lower()
        matched_cands = []
        for r in results[:5]:
            title_l = (r.get("title") or "").lower()
            if (brand_l and brand_l != "unspecified" and brand_l in title_l) or (name_l and any(w in title_l for w in name_l.split()[:2] if len(w) > 2)):
                matched_cands.append({
                    "product_name": r.get("title", "")[:120],
                    "brand": identification.get("brand_name", "Unspecified"),
                    "model_number": identification.get("model_number", ""),
                    "variant": identification.get("product_variant", ""),
                    "price": r.get("price_hint") or "Price unavailable",
                    "source_website": r.get("domain", ""),
                    "source_url": r.get("url", ""),
                    "match_confidence": "MEDIUM",
                })
        if matched_cands:
            return {
                "match_confidence": "MEDIUM",
                "needs_candidate_selection": len(matched_cands) > 1,
                "reasoning": "Matched against retrieved web sources.",
                "candidates": matched_cands,
            }

    return {
        "match_confidence": "LOW",
        "needs_candidate_selection": False,
        "reasoning": "Could not verify product match reliably.",
        "candidates": [],
    }
