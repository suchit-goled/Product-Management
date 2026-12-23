"""
Product Catalog - Professional PDF Generation Service
Generates typeset single-product sheets and multi-product catalog books using ReportLab
with selectable templates (Executive Showcase, Technical Datasheet, Compact Directory),
company branding/logo configuration, category grouping, and crisp Pillow-verified artwork.
"""
import os
import io
import datetime
import logging
import threading
from xml.sax.saxutils import escape as xml_escape
from PIL import Image as PILImage

from reportlab.lib.pagesizes import letter, A4
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    Image as RLImage, KeepTogether, PageBreak, HRFlowable
)
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from services.security_service import sanitize_hex_color

logger = logging.getLogger("product_catalog.pdf")

TEXT_DARK = colors.HexColor("#171717")
TEXT_MUTED = colors.HexColor("#737373")
BG_LIGHT = colors.HexColor("#F7F8FA")
BG_ALT = colors.HexColor("#F3F4F6")
ACCENT_GREEN = colors.HexColor("#16803C")
BORDER_COLOR = colors.HexColor("#E5E7EB")

_FONT_LOCK = threading.Lock()
_FONT_INFO = None


def _ensure_pdf_fonts() -> dict:
    """
    Registers a Unicode TrueType font family (Segoe UI / Arial / DejaVu Sans) when available
    so symbols like '₹' and '€' render cleanly instead of missing-glyph boxes.
    """
    global _FONT_INFO
    if _FONT_INFO is not None:
        return _FONT_INFO
    with _FONT_LOCK:
        if _FONT_INFO is not None:
            return _FONT_INFO

        candidates = [
            (
                r"C:\Windows\Fonts\segoeui.ttf",
                r"C:\Windows\Fonts\segoeuib.ttf",
                r"C:\Windows\Fonts\segoeuii.ttf",
            ),
            (
                r"C:\Windows\Fonts\arial.ttf",
                r"C:\Windows\Fonts\arialbd.ttf",
                r"C:\Windows\Fonts\ariali.ttf",
            ),
            (
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
            ),
            (
                "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
            ),
        ]

        for reg_p, bold_p, ital_p in candidates:
            if os.path.isfile(reg_p):
                try:
                    reg_font = TTFont("CatalogSans", reg_p)
                    pdfmetrics.registerFont(reg_font)
                    bold_font_path = bold_p if os.path.isfile(bold_p) else reg_p
                    ital_font_path = ital_p if os.path.isfile(ital_p) else reg_p
                    pdfmetrics.registerFont(TTFont("CatalogSans-Bold", bold_font_path))
                    pdfmetrics.registerFont(TTFont("CatalogSans-Italic", ital_font_path))
                    pdfmetrics.registerFontFamily(
                        "CatalogSans",
                        normal="CatalogSans",
                        bold="CatalogSans-Bold",
                        italic="CatalogSans-Italic",
                        boldItalic="CatalogSans-Bold",
                    )
                    c2g = reg_font.face.charToGlyph
                    _FONT_INFO = {
                        "regular": "CatalogSans",
                        "bold": "CatalogSans-Bold",
                        "italic": "CatalogSans-Italic",
                        "supports_rupee": 0x20B9 in c2g,
                        "supports_check": 0x2713 in c2g,
                    }
                    return _FONT_INFO
                except Exception as exc:
                    logger.debug(f"Font registration skipped for {reg_p}: {exc}")

        _FONT_INFO = {
            "regular": "Helvetica",
            "bold": "Helvetica-Bold",
            "italic": "Helvetica-Oblique",
            "supports_rupee": False,
            "supports_check": False,
        }
        return _FONT_INFO


def _pdf_safe_text(val, fonts: dict) -> str:
    txt = str(val if val is not None else "")
    if not fonts.get("supports_rupee"):
        txt = txt.replace("₹", "Rs. ")
    if not fonts.get("supports_check"):
        txt = txt.replace("✓", "+")
    return txt


def _pdf_xml(val, fonts: dict) -> str:
    return xml_escape(_pdf_safe_text(val, fonts))


def _resolve_branding(branding: dict = None) -> dict:
    b = branding or {}
    primary_hex = sanitize_hex_color(b.get("brand_color"), "#18181b")
    secondary_hex = sanitize_hex_color(b.get("secondary_color"), "#2563eb")
    return {
        "company_name": str(b.get("app_name") or b.get("company_name") or "CATALOG STUDIO").strip(),
        "company_tagline": str(b.get("app_tagline") or b.get("company_tagline") or "PRODUCT CATALOG").strip(),
        "primary_color": colors.HexColor(primary_hex),
        "secondary_color": colors.HexColor(secondary_hex),
        "footer_text": str(b.get("footer_text") or "Generated by Catalog Studio").strip(),
        "contact_line": str(b.get("contact_line") or "").strip(),
        "logo_path": str(b.get("logo_path") or "").strip(),
    }


def _make_canvas_class(brand_cfg: dict, pagesize, fonts: dict):
    class BrandedNumberedCanvas(canvas.Canvas):
        """Two-pass canvas printing branded header/footer and 'Page X of Y'."""
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._saved_page_states = []

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            num_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self.draw_page_decorations(num_pages)
                super().showPage()
            super().save()

        def draw_page_decorations(self, total_pages):
            self.saveState()
            pw, ph = pagesize
            self.setFont(fonts["bold"], 8)
            self.setFillColor(brand_cfg["primary_color"])
            self.setStrokeColor(BORDER_COLOR)
            self.setLineWidth(0.6)
            self.line(40, ph - 36, pw - 40, ph - 36)
            self.drawString(40, ph - 29, _pdf_safe_text(brand_cfg["company_name"].upper()[:60], fonts))

            self.setFont(fonts["regular"], 8)
            self.setFillColor(TEXT_MUTED)
            date_str = datetime.datetime.now().strftime("%B %d, %Y")
            self.drawRightString(pw - 40, ph - 29, date_str)

            self.line(40, 40, pw - 40, 40)
            footer_left = brand_cfg["footer_text"][:75]
            if brand_cfg["contact_line"]:
                footer_left = f"{footer_left} • {brand_cfg['contact_line']}"[:90]
            self.drawString(40, 27, _pdf_safe_text(footer_left, fonts))
            self.drawRightString(pw - 40, 27, f"Page {self._pageNumber} of {total_pages}")
            self.restoreState()

    return BrandedNumberedCanvas


def get_styles(brand_cfg: dict, fonts: dict):
    base_styles = getSampleStyleSheet()
    primary = brand_cfg["primary_color"]
    styles = {}

    styles["Title"] = ParagraphStyle(
        "DocTitle", parent=base_styles["Normal"],
        fontName=fonts["bold"], fontSize=19, leading=23, textColor=primary, spaceAfter=4,
    )
    styles["Subtitle"] = ParagraphStyle(
        "DocSubtitle", parent=base_styles["Normal"],
        fontName=fonts["regular"], fontSize=10, leading=14, textColor=TEXT_MUTED, spaceAfter=10,
    )
    styles["SectionHeading"] = ParagraphStyle(
        "SectionHeading", parent=base_styles["Normal"],
        fontName=fonts["bold"], fontSize=12, leading=16, textColor=primary,
        spaceBefore=10, spaceAfter=5,
    )
    styles["CategoryBanner"] = ParagraphStyle(
        "CategoryBanner", parent=base_styles["Normal"],
        fontName=fonts["bold"], fontSize=13, leading=17, textColor=colors.white,
    )
    styles["Body"] = ParagraphStyle(
        "BodyText", parent=base_styles["Normal"],
        fontName=fonts["regular"], fontSize=9.5, leading=13.5, textColor=TEXT_DARK, spaceAfter=5,
    )
    styles["BodyMuted"] = ParagraphStyle(
        "BodyMuted", parent=base_styles["Normal"],
        fontName=fonts["regular"], fontSize=8.8, leading=12.5, textColor=TEXT_MUTED,
    )
    styles["Bullet"] = ParagraphStyle(
        "BulletText", parent=base_styles["Normal"],
        fontName=fonts["regular"], fontSize=9, leading=13, textColor=TEXT_DARK,
        leftIndent=14, firstLineIndent=-10, spaceAfter=3,
    )
    styles["TableHeader"] = ParagraphStyle(
        "TableHeader", parent=base_styles["Normal"],
        fontName=fonts["bold"], fontSize=8.8, leading=11, textColor=colors.white,
    )
    styles["TableCell"] = ParagraphStyle(
        "TableCell", parent=base_styles["Normal"],
        fontName=fonts["regular"], fontSize=8.5, leading=11.5, textColor=TEXT_DARK,
    )
    styles["PriceBadge"] = ParagraphStyle(
        "PriceBadge", parent=base_styles["Normal"],
        fontName=fonts["bold"], fontSize=14, leading=18, textColor=ACCENT_GREEN,
    )
    return styles


def _resolve_image_path(img_path: str, base_dir: str = None) -> str:
    if not img_path:
        return ""
    from config import Config as _Cfg
    img_basename = os.path.basename(img_path)
    candidates = [
        os.path.join(_Cfg.UPLOAD_FOLDER, img_basename) if img_basename else "",
        os.path.join(_Cfg.BUNDLED_UPLOAD_FOLDER, img_basename) if img_basename else "",
        img_path,
        os.path.join(base_dir or "", img_path.lstrip("/")),
        os.path.join(base_dir or "", "static", img_path.replace("/static/", "").lstrip("/")),
    ]
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return ""


def _load_reportlab_image(img_path: str, max_w: float, max_h: float, base_dir: str = None):
    """Loads any Pillow-readable image (including WebP/RGBA) cleanly with exact aspect ratio."""
    resolved = _resolve_image_path(img_path, base_dir=base_dir)
    if not resolved:
        return None
    try:
        with PILImage.open(resolved) as pil_img:
            if pil_img.mode not in ("RGB", "RGBA"):
                pil_img = pil_img.convert("RGB")
            orig_w, orig_h = pil_img.size
            if orig_w <= 0 or orig_h <= 0:
                return None

            scale = min(max_w / orig_w, max_h / orig_h)
            target_w = orig_w * scale
            target_h = orig_h * scale

            buf = io.BytesIO()
            if pil_img.mode == "RGBA":
                pil_img.save(buf, format="PNG")
            else:
                pil_img.save(buf, format="JPEG", quality=90)
            buf.seek(0)
            return RLImage(buf, width=target_w, height=target_h)
    except Exception as exc:
        logger.debug(f"Failed to load image for PDF ({resolved}): {exc}")
        return None


def _build_framed_image_box(img_path: str, box_w: float, box_h: float, styles: dict, base_dir: str = None):
    img_flow = _load_reportlab_image(img_path, max_w=box_w - 12, max_h=box_h - 12, base_dir=base_dir)
    content = img_flow if img_flow else Paragraph("<font color='#64748b'>No Image Available</font>", styles["BodyMuted"])
    frame = Table([[content]], colWidths=[box_w], rowHeights=[box_h])
    frame.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), BG_LIGHT),
        ("BOX", (0, 0), (-1, -1), 0.75, BORDER_COLOR),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]))
    return frame


def _build_product_story(
    product: dict,
    styles: dict,
    brand_cfg: dict,
    fonts: dict,
    content_w: float,
    base_dir: str = None,
    template: str = "executive",
    include_header_logo: bool = False,
) -> list:
    """Builds flowables for a single product in Executive or Technical Datasheet layout."""
    story = []
    primary = brand_cfg["primary_color"]
    secondary = brand_cfg["secondary_color"]

    pname = _pdf_xml(product.get("product_name") or "Unnamed Product", fonts)
    brand = _pdf_xml(product.get("brand") or "Unspecified Brand", fonts)
    category = _pdf_xml(product.get("category") or "General", fonts)
    price = _pdf_xml(product.get("price") or "N/A", fonts)
    dim = _pdf_xml(product.get("dimensions") or "N/A", fonts)
    short_desc = _pdf_xml(product.get("short_description") or "", fonts)
    desc = _pdf_xml(product.get("description") or "", fonts)
    features = product.get("features") or []
    specs = product.get("specifications") or {}
    usp = product.get("selling_points") or []
    tags = product.get("tags") or []
    img_path = product.get("image_path") or ""
    verified_txt = "Verified Record" if product.get("is_verified") else "Pending Manual Review"
    conf_val = product.get("confidence_score")
    conf_txt = f"{round(float(conf_val) * 100)}%" if isinstance(conf_val, (int, float)) and conf_val > 0 else "N/A"

    if include_header_logo and brand_cfg["logo_path"]:
        logo_img = _load_reportlab_image(brand_cfg["logo_path"], max_w=1.25 * inch, max_h=0.55 * inch, base_dir=base_dir)
        if logo_img:
            hdr = Table(
                [[Paragraph(pname, styles["Title"]), logo_img]],
                colWidths=[content_w - 1.35 * inch, 1.35 * inch],
            )
            hdr.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ]))
            story.append(Spacer(1, 4))
            story.append(hdr)
        else:
            story.append(Spacer(1, 6))
            story.append(Paragraph(pname, styles["Title"]))
    else:
        story.append(Spacer(1, 6))
        story.append(Paragraph(pname, styles["Title"]))

    sub_parts = [
        f"<b>Brand:</b> {brand}",
        f"<b>Category:</b> {category}",
        f"<b>SKU:</b> #{product.get('id', 'N/A')}",
    ]
    if product.get("model"):
        sub_parts.append(f"<b>Model:</b> {_pdf_xml(product['model'], fonts)}")
    story.append(Paragraph(" &nbsp;|&nbsp; ".join(sub_parts), styles["Subtitle"]))
    story.append(HRFlowable(width="100%", thickness=1.2, color=secondary, spaceBefore=0, spaceAfter=10))

    img_col_w = 2.55 * inch
    meta_col_w = content_w - img_col_w
    img_box = _build_framed_image_box(img_path, img_col_w - 0.1 * inch, 2.15 * inch, styles, base_dir=base_dir)

    right_meta = [
        [Paragraph("<b>List Price:</b>", styles["Body"]), Paragraph(f"<b>{price}</b>", styles["PriceBadge"])],
        [Paragraph("<b>Dimensions:</b>", styles["Body"]), Paragraph(dim, styles["Body"])],
        [Paragraph("<b>Verification:</b>", styles["Body"]), Paragraph(verified_txt, styles["BodyMuted"])],
    ]
    if template == "technical":
        right_meta.append([Paragraph("<b>AI Confidence:</b>", styles["Body"]), Paragraph(conf_txt, styles["BodyMuted"])])
        q_score = product.get("quality_score")
        if isinstance(q_score, (int, float)) and q_score > 0:
            right_meta.append([Paragraph("<b>Media Quality:</b>", styles["Body"]), Paragraph(f"{round(float(q_score), 1)}/100", styles["BodyMuted"])])
        right_meta.append([Paragraph("<b>Status:</b>", styles["Body"]), Paragraph(_pdf_xml(str(product.get("status") or "active").title(), fonts), styles["BodyMuted"])])

    meta_table = Table(right_meta, colWidths=[1.15 * inch, meta_col_w - 1.3 * inch])
    meta_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("LINEBELOW", (0, 0), (-1, -2), 0.3, BORDER_COLOR),
    ]))

    top_row = Table([[img_box, meta_table]], colWidths=[img_col_w, meta_col_w])
    top_row.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (1, 0), (1, 0), 12),
        ("RIGHTPADDING", (0, 0), (0, 0), 6),
    ]))
    story.append(top_row)
    story.append(Spacer(1, 10))

    if short_desc:
        callout_table = Table([[Paragraph(f"<i>{short_desc}</i>", styles["Body"])]], colWidths=[content_w])
        callout_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), BG_LIGHT),
            ("LINEBEFORE", (0, 0), (0, -1), 3, secondary),
            ("BOX", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ]))
        story.append(callout_table)
        story.append(Spacer(1, 8))

    if desc and desc != short_desc:
        story.append(Paragraph("Product Overview", styles["SectionHeading"]))
        story.append(Paragraph(desc.replace("\n", "<br/>"), styles["Body"]))
        story.append(Spacer(1, 6))

    if features:
        story.append(Paragraph("Key Features & Capabilities", styles["SectionHeading"]))
        for feat in features:
            story.append(Paragraph(f"• &nbsp; {_pdf_xml(feat, fonts)}", styles["Bullet"]))
        story.append(Spacer(1, 6))

    if specs or any(product.get(k) for k in ("color", "material", "pattern", "style", "shape", "finish")):
        story.append(Paragraph("Product Attributes & Specifications", styles["SectionHeading"]))
        spec_rows = [[
            Paragraph("Attribute", styles["TableHeader"]),
            Paragraph("Value", styles["TableHeader"]),
        ]]
        for attr_key, attr_label in (
            ("color", "Color"),
            ("material", "Material"),
            ("pattern", "Pattern"),
            ("style", "Style"),
            ("shape", "Shape"),
            ("finish", "Finish"),
        ):
            if product.get(attr_key):
                spec_rows.append([
                    Paragraph(f"<b>{attr_label}</b>", styles["TableCell"]),
                    Paragraph(_pdf_xml(product[attr_key], fonts), styles["TableCell"]),
                ])
        if isinstance(specs, dict):
            for k, v in specs.items():
                spec_rows.append([
                    Paragraph(f"<b>{_pdf_xml(k, fonts)}</b>", styles["TableCell"]),
                    Paragraph(_pdf_xml(v, fonts), styles["TableCell"]),
                ])

        attr_w = 2.15 * inch
        spec_table = Table(spec_rows, colWidths=[attr_w, content_w - attr_w], repeatRows=1)
        style_cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), primary),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ALIGN", (0, 0), (-1, -1), "LEFT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("GRID", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ]
        for idx in range(1, len(spec_rows)):
            if idx % 2 == 0:
                style_cmds.append(("BACKGROUND", (0, idx), (-1, idx), BG_LIGHT))
        spec_table.setStyle(TableStyle(style_cmds))
        story.append(spec_table)
        story.append(Spacer(1, 8))

    if usp:
        story.append(Paragraph("Commercial Selling Highlights", styles["SectionHeading"]))
        bullet_sym = "✓" if fonts.get("supports_check") else "•"
        for point in usp:
            story.append(Paragraph(f"{bullet_sym} &nbsp; <b>{_pdf_xml(point, fonts)}</b>", styles["Bullet"]))
        story.append(Spacer(1, 6))

    if tags:
        tag_str = ", ".join(_pdf_xml(t, fonts) for t in tags)
        story.append(Paragraph(f"<b>Catalog Keywords:</b> {tag_str}", styles["BodyMuted"]))

    return story


def _build_compact_card(product: dict, styles: dict, brand_cfg: dict, fonts: dict, content_w: float, base_dir: str = None):
    """Builds a compact horizontal product card for multi-product directory PDFs."""
    primary = brand_cfg["primary_color"]
    thumb_col = 1.75 * inch
    thumb = _build_framed_image_box(product.get("image_path") or "", 1.55 * inch, 1.35 * inch, styles, base_dir=base_dir)
    pname = _pdf_xml(product.get("product_name") or "Unnamed", fonts)
    brand = _pdf_xml(product.get("brand") or "Unspecified", fonts)
    cat = _pdf_xml(product.get("category") or "General", fonts)
    price = _pdf_xml(product.get("price") or "N/A", fonts)
    model = _pdf_xml(product.get("model") or "—", fonts)
    short_desc = _pdf_xml((product.get("short_description") or "")[:180], fonts)
    specs = product.get("specifications") or {}
    top_specs = " &bull; ".join(
        f"<b>{_pdf_xml(k, fonts)}:</b> {_pdf_xml(v, fonts)}"
        for k, v in list(specs.items())[:3]
    )

    info_html = (
        f"<font size='11' color='#0f172a'><b>{pname}</b></font><br/>"
        f"<font size='8.5' color='#475569'>{brand} &bull; {cat} &bull; Model: {model} &bull; SKU #{product.get('id', '')}</font><br/>"
        f"<font size='11' color='#059669'><b>{price}</b></font><br/>"
        f"<font size='8.5' color='#334155'>{short_desc}</font>"
    )
    if top_specs:
        info_html += f"<br/><font size='8' color='#475569'>{top_specs}</font>"

    card = Table([[thumb, Paragraph(info_html, styles["Body"])]], colWidths=[thumb_col, content_w - thumb_col])
    card.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOX", (0, 0), (-1, -1), 0.75, BORDER_COLOR),
        ("LINEABOVE", (0, 0), (-1, 0), 2.5, primary),
        ("BACKGROUND", (0, 0), (-1, -1), colors.white),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    return KeepTogether([card, Spacer(1, 10)])


def _resolve_page_size(paper_size: str):
    return A4 if (paper_size or "").strip().lower() == "a4" else letter


def generate_single_product_pdf(
    product: dict,
    base_dir: str = None,
    template: str = "executive",
    branding: dict = None,
    paper_size: str = "letter",
) -> bytes:
    """Generates PDF bytes for a single product catalog sheet."""
    fonts = _ensure_pdf_fonts()
    brand_cfg = _resolve_branding(branding)
    psize = _resolve_page_size(paper_size)
    content_w = psize[0] - 80
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=psize, leftMargin=40, rightMargin=40, topMargin=50, bottomMargin=50
    )
    styles = get_styles(brand_cfg, fonts)
    tpl = template if template in ("executive", "technical", "compact") else "executive"
    story = _build_product_story(
        product, styles, brand_cfg, fonts, content_w, base_dir=base_dir, template=tpl, include_header_logo=True
    )
    doc.build(story, canvasmaker=_make_canvas_class(brand_cfg, psize, fonts))
    buffer.seek(0)
    return buffer.getvalue()


def generate_catalog_pdf(
    products: list,
    base_dir: str = None,
    template: str = "executive",
    branding: dict = None,
    paper_size: str = "letter",
    group_by_category: bool = True,
) -> bytes:
    """Generates a multi-page branded PDF catalog book with selectable templates & category sections."""
    fonts = _ensure_pdf_fonts()
    brand_cfg = _resolve_branding(branding)
    psize = _resolve_page_size(paper_size)
    content_w = psize[0] - 80
    primary = brand_cfg["primary_color"]
    secondary = brand_cfg["secondary_color"]
    tpl = template if template in ("executive", "technical", "compact") else "executive"

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=psize, leftMargin=40, rightMargin=40, topMargin=50, bottomMargin=50
    )
    styles = get_styles(brand_cfg, fonts)
    story = []

    # Optional Company Logo on Cover
    if brand_cfg["logo_path"]:
        logo_img = _load_reportlab_image(brand_cfg["logo_path"], max_w=1.8 * inch, max_h=0.9 * inch, base_dir=base_dir)
        if logo_img:
            logo_tbl = Table([[logo_img]], colWidths=[content_w])
            logo_tbl.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER")]))
            story.append(logo_tbl)
            story.append(Spacer(1, 14))
    else:
        story.append(Spacer(1, 36))

    story.append(Paragraph(_pdf_xml(brand_cfg["company_name"].upper(), fonts), ParagraphStyle(
        "CoverBrand", parent=styles["Title"],
        fontName=fonts["bold"], fontSize=30, leading=36, textColor=primary, alignment=1,
    )))
    story.append(Paragraph(_pdf_xml(brand_cfg["company_tagline"].upper(), fonts), ParagraphStyle(
        "CoverSub", parent=styles["Subtitle"],
        fontName=fonts["bold"], fontSize=12.5, leading=18, textColor=secondary, alignment=1,
    )))
    story.append(Spacer(1, 14))
    story.append(HRFlowable(width="60%", thickness=2, color=secondary, spaceBefore=0, spaceAfter=16, hAlign="CENTER"))

    date_str = datetime.datetime.now().strftime("%B %Y")
    distinct_cats = len({p.get("category") or "General" for p in products})
    distinct_brands = len({p.get("brand") for p in products if p.get("brand") and p.get("brand") not in ("Unspecified", "Unspecified Brand")})
    cover_meta = (
        f"Template: {tpl.title()} Edition &nbsp;|&nbsp; Generated: {date_str}"
        f"<br/>Total SKUs: {len(products)} &nbsp;|&nbsp; Categories: {distinct_cats} &nbsp;|&nbsp; Brands: {distinct_brands}"
    )
    story.append(Paragraph(cover_meta, ParagraphStyle(
        "CoverMeta", parent=styles["BodyMuted"], fontSize=10.5, leading=16, alignment=1,
    )))
    story.append(Spacer(1, 24))

    if products:
        story.append(Paragraph("Catalog Index Summary", styles["SectionHeading"]))
        summary_rows = [[
            Paragraph("ID", styles["TableHeader"]),
            Paragraph("Product Name", styles["TableHeader"]),
            Paragraph("Brand", styles["TableHeader"]),
            Paragraph("Category", styles["TableHeader"]),
            Paragraph("Price", styles["TableHeader"]),
        ]]
        for idx, p in enumerate(products):
            summary_rows.append([
                Paragraph(f"#{p.get('id', idx + 1)}", styles["TableCell"]),
                Paragraph(f"<b>{_pdf_xml(p.get('product_name', 'Unnamed'), fonts)}</b>", styles["TableCell"]),
                Paragraph(_pdf_xml(p.get("brand", "Unspecified"), fonts), styles["TableCell"]),
                Paragraph(_pdf_xml(p.get("category", "General"), fonts), styles["TableCell"]),
                Paragraph(_pdf_xml(p.get("price", "-"), fonts), styles["TableCell"]),
            ])

        id_w = 0.55 * inch
        price_w = 1.05 * inch
        brand_w = 1.35 * inch
        cat_w = 1.4 * inch
        name_w = max(1.8 * inch, content_w - (id_w + price_w + brand_w + cat_w))
        sum_table = Table(summary_rows, colWidths=[id_w, name_w, brand_w, cat_w, price_w], repeatRows=1)
        sum_styles = [
            ("BACKGROUND", (0, 0), (-1, 0), primary),
            ("ALIGN", (0, 0), (-1, -1), "LEFT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("GRID", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]
        for idx in range(1, len(summary_rows)):
            if idx % 2 == 0:
                sum_styles.append(("BACKGROUND", (0, idx), (-1, idx), BG_LIGHT))
        sum_table.setStyle(TableStyle(sum_styles))
        story.append(sum_table)
    else:
        story.append(Paragraph("No products matched the selected filter criteria.", styles["BodyMuted"]))

    if products:
        story.append(PageBreak())

    ordered = list(products)
    if group_by_category:
        ordered.sort(key=lambda item: (str(item.get("category") or "General").lower(), str(item.get("product_name") or "").lower()))

    if tpl == "compact":
        current_cat = None
        for p in ordered:
            pcat = str(p.get("category") or "General")
            if group_by_category and pcat != current_cat:
                current_cat = pcat
                cat_bar = Table([[Paragraph(_pdf_xml(pcat.upper(), fonts), styles["CategoryBanner"])]], colWidths=[content_w])
                cat_bar.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, -1), primary),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]))
                story.append(cat_bar)
                story.append(Spacer(1, 8))
            story.append(_build_compact_card(p, styles, brand_cfg, fonts, content_w, base_dir=base_dir))
    else:
        current_cat = None
        for idx, product in enumerate(ordered):
            pcat = str(product.get("category") or "General")
            if group_by_category and pcat != current_cat:
                current_cat = pcat
                cat_bar = Table([[Paragraph(f"Category: {_pdf_xml(pcat, fonts)}", styles["CategoryBanner"])]], colWidths=[content_w])
                cat_bar.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, -1), primary),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]))
                story.append(cat_bar)
                story.append(Spacer(1, 4))

            story.extend(_build_product_story(product, styles, brand_cfg, fonts, content_w, base_dir=base_dir, template=tpl))
            if idx < len(ordered) - 1:
                story.append(PageBreak())

    doc.build(story, canvasmaker=_make_canvas_class(brand_cfg, psize, fonts))
    buffer.seek(0)
    return buffer.getvalue()
