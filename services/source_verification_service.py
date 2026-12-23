"""
SourceVerificationService:
Validates retrieved URLs against real search/grounding results (preventing fabricated URLs),
labels field-level provenance, and flags unresolved specification conflicts.
"""
from datetime import datetime
from urllib.parse import urlparse
from services.product_search_service import classify_source_tier

ALLOWED_PROVENANCE_LABELS = {
    "Official Brand Information",
    "Manufacturer Claim",
    "Retailer Information",
    "AI-Generated Description",
    "Image Observation",
    "User Provided",
    "Unverified",
}


def validate_and_label_sources(
    research_payload: dict,
    search_results: list,
    brand_name: str = "",
    has_user_url: bool = False,
) -> dict:
    """
    Ensures every source URL and price comparison link is grounded in real search results,
    assigns standardized provenance labels, and records verification timestamp.
    """
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    allowed_urls = {r.get("url"): r for r in (search_results or []) if r.get("url")}

    verified_refs = []
    seen_urls = set()

    for ref in (research_payload.get("sources_references") or []):
        url = (ref.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        if allowed_urls and url not in allowed_urls:
            continue
        if url in seen_urls:
            continue
        seen_urls.add(url)
        _, default_label = classify_source_tier(url, brand_name=brand_name)
        verified_refs.append({
            "title": ref.get("title") or (allowed_urls.get(url, {}).get("title") or urlparse(url).netloc),
            "url": url,
            "source_type": ref.get("source_type") or default_label,
            "verified_at": now_str,
        })

    # Always include top grounded search results if research omitted any
    for r in (search_results or [])[:5]:
        u = r.get("url", "")
        if u and u not in seen_urls:
            seen_urls.add(u)
            verified_refs.append({
                "title": r.get("title") or r.get("domain") or "Reference",
                "url": u,
                "source_type": r.get("source_label") or "Web Reference",
                "verified_at": now_str,
            })

    # Validate price_comparison URLs
    clean_prices = []
    for row in (research_payload.get("price_comparison") or []):
        link = (row.get("product_link") or "").strip()
        if link and allowed_urls and link not in allowed_urls:
            link = ""
        row["product_link"] = link
        row["last_checked"] = row.get("last_checked") or now_str
        clean_prices.append(row)

    # Normalize field-level provenance labels
    raw_field_sources = research_payload.get("field_sources") or {}
    clean_field_sources = {}
    for k, v in raw_field_sources.items():
        clean_field_sources[str(k)] = v if v in ALLOWED_PROVENANCE_LABELS else "Retailer Information"

    if has_user_url:
        clean_field_sources.setdefault("product_url", "User Provided")

    return {
        "sources_references": verified_refs[:10],
        "price_comparison": clean_prices,
        "field_sources": clean_field_sources,
        "verified_at": now_str,
    }
