"""
Product Catalog - Image Processing, OpenCV Quality/OCR Enhancement & EXIF Stripping Service
Validates magic bytes via Pillow, auto-rotates EXIF, strips EXIF/XMP metadata,
computes SHA-256 content hashes for duplicate detection, creates JPEG/PNG + WebP assets,
and provides OpenCV image quality diagnostics + OCR contrast/sharpness preprocessing.
"""
import os
import io
import uuid
import hashlib
import logging
from PIL import Image, ImageOps
from werkzeug.utils import secure_filename

try:
    import cv2
    import numpy as np
    HAS_OPENCV = True
except ImportError:
    cv2 = None
    np = None
    HAS_OPENCV = False

logger = logging.getLogger("product_catalog.image")

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif", "bmp", "tiff"}
MAX_DIMENSION = 1920
MAX_FILE_SIZE = 16 * 1024 * 1024  # 16 MB
MAX_LOGO_SIZE = 2 * 1024 * 1024   # 2 MB


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def _compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def analyze_image_quality(image_path: str) -> dict:
    """
    Measures objective image quality metrics (sharpness/blur, brightness, contrast, resolution)
    using OpenCV when available, with Pillow fallback.
    """
    default_quality = {
        "quality_score": 75.0,
        "blur_score": 0.0,
        "brightness": 128.0,
        "contrast": 48.0,
        "is_blurry": False,
        "quality_notes": [],
        "opencv_enabled": HAS_OPENCV,
    }
    if not image_path or not os.path.isfile(image_path):
        return default_quality

    if HAS_OPENCV:
        try:
            raw_arr = np.fromfile(image_path, dtype=np.uint8)
            bgr = cv2.imdecode(raw_arr, cv2.IMREAD_COLOR)
            if bgr is not None:
                h, w = bgr.shape[:2]
                gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
                brightness = float(np.mean(gray))
                contrast = float(np.std(gray))

                notes = []
                score = 100.0
                is_blurry = lap_var < 45.0
                if lap_var < 25.0:
                    score -= 35.0
                    notes.append("Image appears significantly blurry; verify small label text manually.")
                elif lap_var < 60.0:
                    score -= 15.0
                    notes.append("Moderate sharpness; inspect model numbers carefully.")

                if brightness < 42.0:
                    score -= 18.0
                    notes.append("Underexposed / dark image; contrast enhancement applied for OCR.")
                elif brightness > 230.0:
                    score -= 15.0
                    notes.append("Overexposed highlights detected; printed text may be faint.")

                if contrast < 22.0:
                    score -= 15.0
                    notes.append("Low tonal contrast detected.")

                if min(w, h) < 300:
                    score -= 20.0
                    notes.append(f"Low resolution ({w}x{h}px); higher-res photo recommended for OCR.")

                score = max(10.0, min(100.0, round(score, 1)))
                return {
                    "quality_score": score,
                    "blur_score": round(lap_var, 2),
                    "brightness": round(brightness, 1),
                    "contrast": round(contrast, 1),
                    "is_blurry": is_blurry,
                    "quality_notes": notes,
                    "opencv_enabled": True,
                }
        except Exception as exc:
            logger.debug(f"OpenCV quality analysis skipped: {exc}")

    # Pillow fallback
    try:
        with Image.open(image_path) as img:
            gray = img.convert("L")
            extrema = gray.getextrema()
            w, h = img.size
            notes = []
            score = 80.0
            if min(w, h) < 300:
                score -= 20.0
                notes.append(f"Low resolution ({w}x{h}px).")
            if extrema[1] - extrema[0] < 40:
                score -= 20.0
                notes.append("Low tonal range detected.")
            return {
                "quality_score": max(10.0, min(100.0, score)),
                "blur_score": 0.0,
                "brightness": 128.0,
                "contrast": float(extrema[1] - extrema[0]),
                "is_blurry": False,
                "quality_notes": notes,
                "opencv_enabled": False,
            }
    except Exception:
        return default_quality


def detect_barcodes_and_qr(image_path: str) -> list:
    """
    Uses OpenCV QRCodeDetector and BarcodeDetector (when available) to extract
    deterministic QR payloads and EAN/UPC/Code128 barcodes from product packaging.
    """
    if not HAS_OPENCV or not image_path or not os.path.isfile(image_path):
        return []
    found = []
    seen = set()
    try:
        raw_arr = np.fromfile(image_path, dtype=np.uint8)
        bgr = cv2.imdecode(raw_arr, cv2.IMREAD_COLOR)
        if bgr is None:
            return []
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        candidates = [bgr, gray]

        # Also inspect upscaled variant for small packaging barcodes/QRs
        h, w = bgr.shape[:2]
        if min(w, h) < 900:
            up = cv2.resize(bgr, (min(1800, int(w * 1.6)), min(1800, int(h * 1.6))), interpolation=cv2.INTER_CUBIC)
            candidates.append(up)

        qr_det = cv2.QRCodeDetector() if hasattr(cv2, "QRCodeDetector") else None
        if qr_det is not None:
            for img_variant in candidates[:2]:
                try:
                    data, _, _ = qr_det.detectAndDecode(img_variant)
                    val = (data or "").strip()
                    if val and val not in seen:
                        seen.add(val)
                        found.append({"type": "QR", "value": val[:240]})
                except Exception:
                    pass

        bc_cls = getattr(getattr(cv2, "barcode", None), "BarcodeDetector", None) or getattr(cv2, "barcode_BarcodeDetector", None)
        if bc_cls is not None:
            try:
                bc_det = bc_cls()
                for img_variant in candidates:
                    res = bc_det.detectAndDecodeWithType(img_variant)
                    # OpenCV 4.x/5.x returns (retval, decoded_info, decoded_type, points) or (decoded_info, decoded_type, points)
                    if isinstance(res, tuple):
                        if len(res) == 4:
                            ok, infos, btypes, _ = res
                        elif len(res) == 3:
                            ok, infos, btypes = True, res[0], res[1]
                        else:
                            ok, infos, btypes = False, [], []
                        if ok and infos:
                            for idx, raw_info in enumerate(infos):
                                val = str(raw_info or "").strip()
                                btype = str(btypes[idx] if idx < len(btypes) else "BARCODE").strip() or "BARCODE"
                                if val and val not in seen:
                                    seen.add(val)
                                    found.append({"type": btype, "value": val[:120]})
            except Exception as exc:
                logger.debug(f"OpenCV barcode detection skipped: {exc}")
    except Exception as exc:
        logger.debug(f"Barcode/QR inspection skipped: {exc}")
    return found[:8]


def preprocess_image_for_ocr(image_path: str) -> tuple:
    """
    Builds an OCR-enhanced PNG byte buffer (upscaling small images, CLAHE local contrast,
    mild sharpening) while leaving the stored catalog photo untouched.
    Returns (png_bytes_or_None, quality_metrics_dict).
    """
    quality = analyze_image_quality(image_path)
    if not image_path or not os.path.isfile(image_path):
        return None, quality

    if HAS_OPENCV:
        try:
            raw_arr = np.fromfile(image_path, dtype=np.uint8)
            bgr = cv2.imdecode(raw_arr, cv2.IMREAD_COLOR)
            if bgr is not None:
                h, w = bgr.shape[:2]
                # Upscale small product photos so tiny packaging/label print is legible
                min_side = min(w, h)
                max_side = max(w, h)
                if min_side < 900 and max_side < 1800:
                    scale = min(2.0, 1100.0 / max(min_side, 1))
                    new_w = min(2000, int(w * scale))
                    new_h = min(2000, int(h * scale))
                    bgr = cv2.resize(bgr, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
                    quality["ocr_upscaled"] = True

                # CLAHE on L-channel in LAB space improves text contrast on glossy/dark boxes
                lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
                l_ch, a_ch, b_ch = cv2.split(lab)
                clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
                l_enhanced = clahe.apply(l_ch)
                merged = cv2.merge((l_enhanced, a_ch, b_ch))
                enhanced_bgr = cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)

                # Subtle unsharp mask for crisp printed characters
                blurred = cv2.GaussianBlur(enhanced_bgr, (0, 0), sigmaX=1.1)
                sharpened = cv2.addWeighted(enhanced_bgr, 1.35, blurred, -0.35, 0)

                ok, buf = cv2.imencode(".png", sharpened)
                if ok:
                    return buf.tobytes(), quality
        except Exception as exc:
            logger.debug(f"OpenCV OCR preprocessing fallback: {exc}")

    try:
        with open(image_path, "rb") as f:
            return f.read(), quality
    except OSError:
        return None, quality


def _sanitize_pil_image(file_storage, max_dim: int, max_size_bytes: int, preserve_alpha_for_png: bool = True):
    """Validates, verifies magic bytes, transposes EXIF, resizes, and strips metadata."""
    file_storage.stream.seek(0, os.SEEK_END)
    raw_size = file_storage.stream.tell()
    file_storage.stream.seek(0)
    if raw_size == 0:
        return None, None, "Uploaded image file is empty"
    if raw_size > max_size_bytes:
        limit_mb = max_size_bytes // (1024 * 1024)
        return None, None, f"Image exceeds maximum {limit_mb}MB file size limit"

    img = Image.open(file_storage.stream)
    img.verify()

    file_storage.stream.seek(0)
    img = Image.open(file_storage.stream)

    try:
        img = ImageOps.exif_transpose(img)
    except Exception as e:
        logger.debug(f"EXIF transpose skipped: {e}")

    orig_w, orig_h = img.size
    if orig_w * orig_h > 40_000_000:
        return None, None, "Image resolution exceeds 40 megapixels limit"

    if max(orig_w, orig_h) > max_dim:
        img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

    orig_filename = secure_filename(file_storage.filename)
    clean_mode = (
        "RGBA"
        if (preserve_alpha_for_png and img.mode in ("RGBA", "LA", "P") and orig_filename.lower().endswith((".png", ".webp")))
        else "RGB"
    )
    if img.mode == "P" and clean_mode == "RGBA":
        img = img.convert("RGBA")
    elif clean_mode == "RGB" and img.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        rgba = img.convert("RGBA")
        bg.paste(rgba, mask=rgba.split()[3])
        img = bg
    elif img.mode != clean_mode:
        img = img.convert(clean_mode)

    sanitized_img = Image.frombytes(img.mode, img.size, img.tobytes())
    return sanitized_img, orig_filename, None


def validate_and_save_image(file_storage, upload_folder: str, max_dim: int = MAX_DIMENSION, compress_quality: int = 88):
    """
    Validates uploaded image content, auto-orients EXIF, strips EXIF metadata
    for privacy/XSS safety, downscales oversized dimensions, computes content hash,
    measures image quality, and saves JPEG/PNG + WebP assets.
    """
    if not file_storage or file_storage.filename == "":
        return None, None, None, "No file provided"

    orig_filename = secure_filename(file_storage.filename)
    if not allowed_file(orig_filename):
        return None, None, None, f"Unsupported file type. Allowed formats: {', '.join(sorted(ALLOWED_EXTENSIONS))}"

    os.makedirs(upload_folder, exist_ok=True)

    try:
        sanitized_img, clean_orig, err = _sanitize_pil_image(
            file_storage, max_dim=max_dim, max_size_bytes=MAX_FILE_SIZE, preserve_alpha_for_png=True
        )
        if err:
            return None, None, None, err

        # Content hash of canonical RGB pixel bytes so identical uploads are detected regardless of filename
        rgb_for_hash = sanitized_img.convert("RGB")
        content_hash = _compute_sha256_bytes(rgb_for_hash.tobytes() + f"{rgb_for_hash.size}".encode("ascii"))

        unique_prefix = uuid.uuid4().hex[:10]
        ext = clean_orig.rsplit(".", 1)[1].lower() if "." in clean_orig else "jpg"
        if ext not in ALLOWED_EXTENSIONS:
            ext = "jpg"

        save_filename = f"prod_{unique_prefix}_{clean_orig}"
        if not save_filename.lower().endswith(f".{ext}"):
            save_filename = f"{save_filename}.{ext}"

        save_path = os.path.join(upload_folder, save_filename)
        save_format = "PNG" if ext == "png" else ("WEBP" if ext == "webp" else "JPEG")
        sanitized_img.save(save_path, format=save_format, quality=compress_quality, optimize=True)

        webp_filename = f"{os.path.splitext(save_filename)[0]}.webp"
        webp_path = os.path.join(upload_folder, webp_filename)
        if not os.path.exists(webp_path):
            try:
                sanitized_img.save(webp_path, format="WEBP", quality=compress_quality, method=6)
            except Exception as we:
                logger.debug(f"WebP compression optional: {we}")

        quality_metrics = analyze_image_quality(save_path)
        final_w, final_h = sanitized_img.size
        file_size = os.path.getsize(save_path)

        metadata = {
            "filename": save_filename,
            "original_filename": clean_orig,
            "width": final_w,
            "height": final_h,
            "aspect_ratio": round(final_w / max(final_h, 1), 2),
            "format": save_format,
            "exif_stripped": True,
            "image_hash": content_hash,
            "file_size_bytes": file_size,
            "file_size_formatted": f"{file_size / 1024:.1f} KB" if file_size < 1024 * 1024 else f"{file_size / (1024 * 1024):.2f} MB",
            "webp_available": os.path.exists(webp_path),
            **quality_metrics,
        }

        relative_url = f"/static/uploads/{save_filename}"
        return relative_url, save_path, metadata, None

    except Exception as e:
        logger.error(f"Image processing failed: {e}", exc_info=True)
        return None, None, None, "Invalid or corrupted image file"


def validate_and_save_logo(file_storage, upload_folder: str) -> tuple:
    """Validates and stores a company branding logo inside upload_folder (max 2MB, 512px)."""
    if not file_storage or not file_storage.filename:
        return None, None, "No logo file provided"

    orig_filename = secure_filename(file_storage.filename)
    if not allowed_file(orig_filename):
        return None, None, "Unsupported logo format. Use PNG, JPG, or WEBP."

    os.makedirs(upload_folder, exist_ok=True)
    try:
        sanitized_img, _, err = _sanitize_pil_image(
            file_storage, max_dim=512, max_size_bytes=MAX_LOGO_SIZE, preserve_alpha_for_png=True
        )
        if err:
            return None, None, err

        filename = f"brand_logo_{uuid.uuid4().hex[:10]}.png"
        save_path = os.path.join(upload_folder, filename)
        sanitized_img.save(save_path, format="PNG", optimize=True)
        return f"/static/uploads/{filename}", save_path, None
    except Exception as exc:
        logger.error(f"Logo processing failed: {exc}", exc_info=True)
        return None, None, "Invalid or corrupted logo image"
