"""
Product Catalog - Optical Character Recognition (OCR) & Label Verification Service
Combines OpenCV image preprocessing, Google Cloud Vision API (when configured via
GOOGLE_CLOUD_VISION_API_KEY or GOOGLE_APPLICATION_CREDENTIALS), and deterministic
regex signal parsing to ground AI extraction in verified printed evidence.
"""
import os
import re
import base64
import logging
import requests

from config import Config
from services.image_service import preprocess_image_for_ocr, detect_barcodes_and_qr

logger = logging.getLogger("product_catalog.ocr")

VISION_ANNOTATE_URL = "https://vision.googleapis.com/v1/images:annotate"

CERTIFICATION_TOKENS = (
    "CE", "FCC", "UL", "BIS", "ISO 9001", "ISO9001", "ROHS", "RoHS",
    "IPX4", "IPX5", "IPX7", "IP67", "IP68", "ENERGY STAR", "HDMI", "USB-C",
    "BLUETOOTH", "5G", "WI-FI", "WIFI", "NFC", "DOLBY", "HI-RES"
)

PRICE_PATTERN = re.compile(
    r"(?:MRP\s*[:\-]?\s*)?(?:₹|Rs\.?|INR|\$|€|£)\s*[0-9][0-9,]*(?:\.[0-9]{1,2})?",
    re.IGNORECASE,
)
MODEL_PATTERN = re.compile(
    r"\b(?:[A-Z]{1,5}[-_]?[0-9]{2,5}[A-Z0-9\-]*|[A-Z0-9]{2,4}-[A-Z0-9]{2,6})\b"
)
DIMENSION_PATTERN = re.compile(
    r"\b\d+(?:\.\d+)?\s*[x×]\s*\d+(?:\.\d+)?(?:\s*[x×]\s*\d+(?:\.\d+)?)?\s*(?:mm|cm|m|in|inch|inches)\b",
    re.IGNORECASE,
)
CAPACITY_PATTERN = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:mAh|Wh|W|V|A|Hz|GHz|MHz|GB|TB|MB|ml|L|kg|g|oz|lbs|hrs|hours|H|mm)\b",
    re.IGNORECASE,
)
BARCODE_TEXT_PATTERN = re.compile(r"\b(?:\d{8}|\d{12,14})\b")


def is_google_vision_configured() -> bool:
    """Returns True when either Vision API key or valid service-account JSON credentials exist."""
    if Config.GOOGLE_CLOUD_VISION_API_KEY and len(Config.GOOGLE_CLOUD_VISION_API_KEY) > 10:
        return True
    creds_path = Config.GOOGLE_APPLICATION_CREDENTIALS
    if creds_path and os.path.isfile(creds_path):
        return True
    return False


def _get_vision_auth() -> tuple:
    """Returns (request_url, headers) for Google Cloud Vision API without leaking credentials."""
    api_key = Config.GOOGLE_CLOUD_VISION_API_KEY
    if api_key and len(api_key) > 10:
        return f"{VISION_ANNOTATE_URL}?key={api_key}", {"Content-Type": "application/json"}

    creds_path = Config.GOOGLE_APPLICATION_CREDENTIALS
    if creds_path and os.path.isfile(creds_path):
        try:
            import google.auth
            from google.auth.transport.requests import Request as GoogleAuthRequest

            credentials, _ = google.auth.load_credentials_from_file(
                creds_path,
                scopes=["https://www.googleapis.com/auth/cloud-platform"],
            )
            credentials.refresh(GoogleAuthRequest())
            return VISION_ANNOTATE_URL, {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {credentials.token}",
            }
        except Exception as exc:
            logger.warning(f"Failed to load Google Cloud Vision service credentials: {exc}")
    return "", {}


def extract_structured_ocr_signals(raw_text: str) -> dict:
    """Extracts deterministic tokens (prices, model numbers, dimensions, capacities, barcodes, certs) from OCR text."""
    text = (raw_text or "").strip()
    if not text:
        return {
            "prices": [],
            "models": [],
            "dimensions": [],
            "capacities": [],
            "barcodes": [],
            "certifications": [],
            "lines": [],
        }

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()][:60]
    prices = list(dict.fromkeys(m.group(0).strip() for m in PRICE_PATTERN.finditer(text)))[:5]
    models = list(dict.fromkeys(
        m.group(0).strip() for m in MODEL_PATTERN.finditer(text)
        if not m.group(0).isdigit() and len(m.group(0)) >= 4
    ))[:8]
    dimensions = list(dict.fromkeys(m.group(0).strip() for m in DIMENSION_PATTERN.finditer(text)))[:5]
    capacities = list(dict.fromkeys(m.group(0).strip() for m in CAPACITY_PATTERN.finditer(text)))[:10]
    barcodes = list(dict.fromkeys(m.group(0).strip() for m in BARCODE_TEXT_PATTERN.finditer(text)))[:5]

    upper_text = text.upper()
    certs = []
    for token in CERTIFICATION_TOKENS:
        if re.search(rf"\b{re.escape(token.upper())}\b", upper_text):
            certs.append(token)

    return {
        "prices": prices,
        "models": models,
        "dimensions": dimensions,
        "capacities": capacities,
        "barcodes": barcodes,
        "certifications": certs,
        "lines": lines,
    }


def extract_text_google_vision(image_bytes: bytes) -> dict:
    """
    Calls Google Cloud Vision API (DOCUMENT_TEXT_DETECTION + LOGO_DETECTION + LABEL_DETECTION)
    on preprocessed image bytes. Returns structured OCR result or empty result on fallback.
    """
    url, headers = _get_vision_auth()
    if not url or not image_bytes:
        return {}

    payload = {
        "requests": [
            {
                "image": {"content": base64.b64encode(image_bytes).decode("ascii")},
                "features": [
                    {"type": "DOCUMENT_TEXT_DETECTION", "maxResults": 1},
                    {"type": "LOGO_DETECTION", "maxResults": 5},
                    {"type": "LABEL_DETECTION", "maxResults": 8},
                ],
            }
        ]
    }

    try:
        resp = requests.post(
            url,
            headers=headers,
            json=payload,
            timeout=Config.VISION_OCR_TIMEOUT_SECONDS,
        )
        if not resp.ok:
            logger.warning(f"Google Cloud Vision API returned HTTP {resp.status_code}")
            return {}

        data = resp.json()
        responses = data.get("responses") or []
        if not responses:
            return {}

        first = responses[0]
        if first.get("error"):
            logger.warning(f"Google Cloud Vision API error payload: {first['error'].get('message', 'unknown')}")
            return {}

        full_ann = first.get("fullTextAnnotation") or {}
        ocr_text = (full_ann.get("text") or "").strip()

        # Compute word-level average confidence when available
        confidences = []
        for page in full_ann.get("pages") or []:
            for block in page.get("blocks") or []:
                if isinstance(block.get("confidence"), (int, float)):
                    confidences.append(float(block["confidence"]))
        avg_conf = round(sum(confidences) / len(confidences), 3) if confidences else (0.9 if ocr_text else 0.0)

        logos = [
            {
                "brand": logo.get("description", ""),
                "score": round(float(logo.get("score", 0.0)), 3),
            }
            for logo in (first.get("logoAnnotations") or [])
            if logo.get("description")
        ]
        labels = [
            {
                "label": lbl.get("description", ""),
                "score": round(float(lbl.get("score", 0.0)), 3),
            }
            for lbl in (first.get("labelAnnotations") or [])
            if lbl.get("description")
        ]

        return {
            "ocr_text": ocr_text,
            "ocr_confidence": avg_conf,
            "ocr_source": "google_cloud_vision",
            "logos": logos,
            "labels": labels,
            "signals": extract_structured_ocr_signals(ocr_text),
        }
    except requests.Timeout:
        logger.warning("Google Cloud Vision OCR request timed out.")
        return {}
    except Exception as exc:
        logger.warning(f"Google Cloud Vision OCR failed: {exc}")
        return {}


def run_ocr_pipeline(image_path: str) -> dict:
    """
    Runs OpenCV quality analysis + barcode/QR scan + OCR enhancement followed by
    Google Cloud Vision OCR (when configured). Preserves enhanced OCR PNG bytes
    so multimodal AI models can inspect enhanced label text when Cloud Vision is absent.
    """
    enhanced_bytes, quality_metrics = preprocess_image_for_ocr(image_path)
    detected_codes = detect_barcodes_and_qr(image_path)

    vision_res = {}
    if enhanced_bytes and is_google_vision_configured():
        vision_res = extract_text_google_vision(enhanced_bytes)

    if vision_res:
        signals = dict(vision_res.get("signals") or extract_structured_ocr_signals(""))
        if detected_codes:
            existing_bc = set(signals.get("barcodes") or [])
            for c in detected_codes:
                val = c.get("value", "")
                if val and val not in existing_bc:
                    signals.setdefault("barcodes", []).append(f"{c['type']}: {val}")
                    existing_bc.add(val)
        return {
            **vision_res,
            "signals": signals,
            "barcodes": detected_codes,
            "quality": quality_metrics,
        }

    code_lines = [f"[{c['type']}] {c['value']}" for c in detected_codes]
    synthetic_ocr_text = "\n".join(code_lines)
    signals = extract_structured_ocr_signals(synthetic_ocr_text)
    if detected_codes:
        signals["barcodes"] = [f"{c['type']}: {c['value']}" for c in detected_codes]

    return {
        "ocr_text": synthetic_ocr_text,
        "ocr_confidence": 0.85 if detected_codes else 0.0,
        "ocr_source": "opencv_barcode_ocr" if detected_codes else ("multimodal_vision" if Config.GEMINI_API_KEY else "local_opencv_metadata"),
        "logos": [],
        "labels": [],
        "barcodes": detected_codes,
        "signals": signals,
        "quality": quality_metrics,
        "enhanced_image_bytes": enhanced_bytes,
    }
