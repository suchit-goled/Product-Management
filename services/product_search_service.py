"""
ProductSearchService:
Executes real web searches to locate official brand pages, specification sheets,
and authorized/Indian retailer listings, with deduplication, authority ranking, and caching.
Supports:
- Gemini native Google Search grounding (types.Tool(google_search=types.GoogleSearch())) out-of-the-box
- Optional Tavily Search API (TAVILY_API_KEY)
- Optional Brave Search API (BRAVE_SEARCH_API_KEY)
- Optional SerpAPI Google Shopping / Search (SERPAPI_API_KEY)
"""
import hashlib
import logging
import re
from urllib.parse import urlparse
import requests

from config import Config
from services import cache_service, gemini_service

logger = logging.getLogger("product_catalog.search")

INDIAN_RETAIL_DOMAINS = (
    "amazon.in", "flipkart.com", "croma.com", "reliancedigital.in", "vijaysales.com",
    "nykaa.com", "myntra.com", "ajio.com", "tatacliq.com", "jiomart.com", "bigbasket.com",
    "blinkit.com", "zeptonow.com", "boat-lifestyle.com", "apple.com/in", "samsung.com/in",
    "mi.com/in", "oneplus.in", "realme.com/in", "nike.com/in", "adidas.co.in",
)

TECH_DB_DOMAINS = ("gsmarena.com", "91mobiles.com", "smartprix.com", "notebookcheck.net")


def classify_source_tier(url: str, brand_name: str = "") -> tuple:
    """Returns (tier_rank_int, source_label_str) prioritizing official brand -> Indian retailers -> DBs."""
    low_url = (url or "").lower()
    host = urlparse(low_url).netloc.replace("www.", "")
    clean_brand = re.sub(r"[^a-z0-9]", "", (brand_name or "").lower())

    if clean_brand and len(clean_brand) >= 3 and clean_brand in host.replace("-", ""):
        return 1, "Official Brand Information"
    if any(dom in low_url for dom in INDIAN_RETAIL_DOMAINS):
        return 2, "Retailer Information"
    if any(dom in host for dom in ("amazon.", "walmart.com", "bestbuy.com", "target.com", "sephora.")):
        return 3, "Retailer Information"
    if any(dom in host for dom in TECH_DB_DOMAINS):
        return 4, "Trusted Product Database"
    return 5, "Web Reference"


def _dedupe_results(items: list, brand_name: str = "") -> list:
    seen = set()
    out = []
    for it in items:
        url = (it.get("url") or "").strip()
        if not url or not url.startswith(("http://", "https://")):
            continue
        parsed = urlparse(url)
        canon = f"{parsed.netloc.lower()}{parsed.path.rstrip('/').lower()}"
        if canon in seen:
            continue
        seen.add(canon)
        tier, label = classify_source_tier(url, brand_name=brand_name)
        it["source_tier"] = tier
        it["source_label"] = label
        it["domain"] = parsed.netloc.replace("www.", "")
        out.append(it)
    out.sort(key=lambda x: x.get("source_tier", 9))
    return out


def _search_tavily(query: str) -> list:
    if not Config.TAVILY_API_KEY:
        return []
    try:
        r = requests.post(
            "https://api.tavily.com/search",
            json={"api_key": Config.TAVILY_API_KEY, "query": query, "search_depth": "basic", "max_results": 6},
            timeout=Config.SEARCH_TIMEOUT_SECONDS,
        )
        if not r.ok:
            return []
        return [
            {"title": res.get("title", ""), "url": res.get("url", ""), "snippet": res.get("content", "")[:500], "provider": "tavily"}
            for res in r.json().get("results", [])
        ]
    except Exception as exc:
        logger.debug(f"Tavily search skipped: {exc}")
        return []


def _search_brave(query: str) -> list:
    if not Config.BRAVE_SEARCH_API_KEY:
        return []
    try:
        r = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": 6, "country": "IN"},
            headers={"X-Subscription-Token": Config.BRAVE_SEARCH_API_KEY, "Accept": "application/json"},
            timeout=Config.SEARCH_TIMEOUT_SECONDS,
        )
        if not r.ok:
            return []
        web_items = r.json().get("web", {}).get("results", [])
        return [
            {"title": res.get("title", ""), "url": res.get("url", ""), "snippet": res.get("description", "")[:500], "provider": "brave"}
            for res in web_items
        ]
    except Exception as exc:
        logger.debug(f"Brave search skipped: {exc}")
        return []


def _search_serpapi(query: str) -> list:
    if not Config.SERPAPI_API_KEY:
        return []
    try:
        r = requests.get(
            "https://serpapi.com/search.json",
            params={"q": query, "gl": "in", "hl": "en", "api_key": Config.SERPAPI_API_KEY, "num": 6},
            timeout=Config.SEARCH_TIMEOUT_SECONDS,
        )
        if not r.ok:
            return []
        data = r.json()
        out = []
        for s in data.get("shopping_results", [])[:4]:
            if s.get("link"):
                out.append({
                    "title": s.get("title", ""),
                    "url": s.get("link", ""),
                    "snippet": f"Price: {s.get('price', '')} | Source: {s.get('source', '')}",
                    "price_hint": s.get("price", ""),
                    "thumbnail": s.get("thumbnail", ""),
                    "provider": "serpapi_shopping",
                })
        for org in data.get("organic_results", [])[:5]:
            if org.get("link"):
                out.append({
                    "title": org.get("title", ""),
                    "url": org.get("link", ""),
                    "snippet": org.get("snippet", "")[:500],
                    "provider": "serpapi",
                })
        return out
    except Exception as exc:
        logger.debug(f"SerpAPI search skipped: {exc}")
        return []


def _search_gemini_grounding(queries: list, brand_name: str = "") -> tuple:
    """
    Uses Gemini's native Google Search grounding tool to retrieve real live web results
    (grounding_chunks with verified URIs & titles) plus a grounded summary.
    """
    client = gemini_service.get_genai_client()
    if not client or not queries:
        return [], ""

    if cache_service.cache_get("gemini_gs_quota_exhausted"):
        return [], ""

    from google.genai import types
    joined_q = " | ".join(queries[:3])
    prompt = (
        f"Search the web for this commercial product: {joined_q}. "
        "Prioritize the official brand/manufacturer page, official technical specifications, "
        "and Indian retail pricing in INR (Amazon India, Flipkart, Croma, Reliance Digital, Vijay Sales, official store). "
        "Summarize the exact matching product models, variants, specifications, and verified prices found."
    )

    for model in Config.GEMINI_ALLOWED_MODELS:
        try:
            kwargs = {
                "tools": [types.Tool(google_search=types.GoogleSearch())],
                "temperature": 0.1,
                "max_output_tokens": 1800,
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
            summary_text = (resp.text or "").strip()
            results = []
            cands = getattr(resp, "candidates", None) or []
            if cands:
                gm = getattr(cands[0], "grounding_metadata", None)
                chunks = getattr(gm, "grounding_chunks", None) or []
                for ch in chunks:
                    web = getattr(ch, "web", None)
                    if web and getattr(web, "uri", None):
                        results.append({
                            "title": getattr(web, "title", "") or getattr(web, "domain", "") or "Web Source",
                            "url": web.uri,
                            "snippet": "",
                            "provider": f"google_search:{model}",
                        })
            return results, summary_text
        except Exception as exc:
            err_s = str(exc)
            logger.warning(f"Gemini google_search grounding failed on {model}: {err_s[:180]}")
            if gemini_service._is_auth_ai_error(err_s, exc=exc) or "429" in err_s or "RESOURCE_EXHAUSTED" in err_s or "quota" in err_s.lower():
                if "429" in err_s or "RESOURCE_EXHAUSTED" in err_s or "quota" in err_s.lower():
                    cache_service.cache_set("gemini_gs_quota_exhausted", True, ttl_seconds=300)
                break
            continue
    return [], ""


def _search_wikipedia(query: str) -> list:
    """Zero-key Wikipedia OpenSearch + full-text search + REST summary fallback."""
    if not query:
        return []
    try:
        from urllib.parse import quote
        titles = []
        urls = []
        r = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "opensearch", "search": query, "limit": 4, "format": "json"},
            headers={"User-Agent": "CatalogStudio/1.0"},
            timeout=Config.SEARCH_TIMEOUT_SECONDS,
        )
        if r.ok:
            data = r.json()
            if isinstance(data, list) and len(data) >= 4:
                titles, urls = data[1] or [], data[3] or []

        if not titles:
            sr = requests.get(
                "https://en.wikipedia.org/w/api.php",
                params={"action": "query", "list": "search", "srsearch": query, "srlimit": 3, "format": "json"},
                headers={"User-Agent": "CatalogStudio/1.0"},
                timeout=Config.SEARCH_TIMEOUT_SECONDS,
            )
            if sr.ok:
                hits = ((sr.json().get("query") or {}).get("search") or [])
                titles = [h.get("title", "") for h in hits if h.get("title")]
                urls = [f"https://en.wikipedia.org/wiki/{quote(t.replace(' ', '_'))}" for t in titles]

        out = []
        for t, u in zip(titles, urls):
            if u and u.startswith(("http://", "https://")):
                snippet = ""
                try:
                    sum_r = requests.get(
                        f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(str(t).replace(' ', '_'))}",
                        headers={"User-Agent": "CatalogStudio/1.0"},
                        timeout=min(5, Config.SEARCH_TIMEOUT_SECONDS),
                    )
                    if sum_r.ok:
                        snippet = (sum_r.json().get("extract") or "")[:400]
                except Exception:
                    pass
                out.append({"title": f"{t} - Wikipedia", "url": u, "snippet": snippet, "provider": "wikipedia"})
        return out
    except Exception:
        return []


def _search_wikidata(query: str) -> list:
    """Zero-key Wikidata entity search fallback."""
    if not query:
        return []
    try:
        r = requests.get(
            "https://www.wikidata.org/w/api.php",
            params={"action": "wbsearchentities", "search": query, "language": "en", "limit": 3, "format": "json"},
            headers={"User-Agent": "CatalogStudio/1.0"},
            timeout=Config.SEARCH_TIMEOUT_SECONDS,
        )
        if not r.ok:
            return []
        out = []
        for ent in (r.json().get("search") or []):
            eid = ent.get("id") or ""
            label = ent.get("label") or ""
            desc = ent.get("description") or ""
            if eid and label:
                out.append({
                    "title": f"{label} - Wikidata",
                    "url": f"https://www.wikidata.org/wiki/{eid}",
                    "snippet": desc[:300],
                    "provider": "wikidata",
                })
        return out
    except Exception:
        return []


def _search_duckduckgo_html(query: str) -> list:
    """Zero-key public web search fallback when Search APIs & Gemini Search Grounding are quota-limited."""
    if not query:
        return []
    try:
        from urllib.parse import parse_qs, unquote, urlparse
        r = requests.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query, "kl": "in-en"},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=Config.SEARCH_TIMEOUT_SECONDS,
        )
        if not r.ok:
            return []
        html = r.text
        out = []
        # Extract result links and titles cleanly without external bs4 dependency
        for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.IGNORECASE | re.DOTALL):
            raw_href = m.group(1)
            title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
            if "uddg=" in raw_href:
                qs = parse_qs(urlparse(raw_href).query)
                real_url = unquote(qs.get("uddg", [""])[0])
            else:
                real_url = raw_href
            if real_url.startswith(("http://", "https://")) and "duckduckgo.com" not in real_url:
                out.append({"title": title, "url": real_url, "snippet": "", "provider": "duckduckgo"})
            if len(out) >= 8:
                break
        return out
    except Exception as exc:
        logger.debug(f"DuckDuckGo HTML fallback skipped: {exc}")
        return []


def _search_openfoodfacts(barcode: str) -> list:
    if not barcode or not barcode.isdigit():
        return []
    try:
        r = requests.get(
            f"https://world.openfoodfacts.org/api/v0/product/{barcode}.json",
            timeout=Config.SEARCH_TIMEOUT_SECONDS,
        )
        if not r.ok:
            return []
        data = r.json()
        if data.get("status") != 1:
            return []
        prod = data.get("product") or {}
        name = prod.get("product_name") or ""
        brand = prod.get("brands") or ""
        qty = prod.get("quantity") or ""
        ing = prod.get("ingredients_text") or ""
        return [{
            "title": f"{brand} {name} {qty}".strip(),
            "url": f"https://world.openfoodfacts.org/product/{barcode}",
            "snippet": f"Ingredients: {ing[:240]}" if ing else f"Barcode {barcode} verified on OpenFoodFacts",
            "provider": "openfoodfacts",
        }]
    except Exception:
        return []


def search_product_online(
    queries: list,
    brand_name: str = "",
    barcode: str = "",
    product_url: str = "",
) -> dict:
    """
    Runs deduplicated, cached web search across configured providers (Tavily/Brave/SerpAPI +
    Gemini native Google Search grounding + DuckDuckGo/OpenFoodFacts fallback) and returns ranked sources.
    """
    clean_queries = [q.strip() for q in (queries or []) if q and q.strip()][:4]
    if barcode and barcode not in " ".join(clean_queries):
        clean_queries.insert(0, f"{barcode} product specifications price")

    if not clean_queries and not product_url:
        return {"results": [], "grounded_summary": "", "providers_used": []}

    cache_k = "search:" + hashlib.sha256(f"{brand_name}|{'|'.join(clean_queries)}|{product_url}".encode("utf-8")).hexdigest()[:24]
    cached = cache_service.cache_get(cache_k)
    if cached is not None:
        return cached

    raw_items = []
    providers_used = []
    if product_url and product_url.startswith(("http://", "https://")):
        raw_items.append({"title": "User Provided Product URL", "url": product_url, "snippet": "", "provider": "user_url"})
        providers_used.append("user_url")

    if barcode:
        off_hits = _search_openfoodfacts(barcode)
        if off_hits:
            raw_items.extend(off_hits)
            providers_used.append("openfoodfacts")

    primary_q = clean_queries[0] if clean_queries else ""
    if primary_q:
        for fn, name in ((_search_tavily, "tavily"), (_search_brave, "brave"), (_search_serpapi, "serpapi")):
            hits = fn(primary_q)
            if hits:
                raw_items.extend(hits)
                providers_used.append(name)

    gm_hits, grounded_summary = _search_gemini_grounding(clean_queries, brand_name=brand_name)
    if gm_hits or grounded_summary:
        raw_items.extend(gm_hits)
        providers_used.append("google_search")

    if not raw_items and primary_q:
        clean_wiki_q = re.sub(r"\b(official|specifications|specs|price|india|amazon|flipkart)\b", "", primary_q, flags=re.IGNORECASE).strip()
        clean_wiki_q = re.sub(r"\s+", " ", clean_wiki_q)
        if clean_wiki_q:
            wiki_hits = _search_wikipedia(clean_wiki_q)
            if wiki_hits:
                raw_items.extend(wiki_hits)
                providers_used.append("wikipedia")
            wd_hits = _search_wikidata(clean_wiki_q)
            if wd_hits:
                raw_items.extend(wd_hits)
                providers_used.append("wikidata")

    deduped = _dedupe_results(raw_items, brand_name=brand_name)
    payload = {
        "results": deduped[:15],
        "grounded_summary": grounded_summary,
        "providers_used": list(dict.fromkeys(providers_used)),
    }
    if deduped or grounded_summary:
        cache_service.cache_set(cache_k, payload, ttl_seconds=3600)
    return payload
