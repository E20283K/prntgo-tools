"""
Client Approval Proof Sheet Generator Engine (Milestone 2C — Tasdiqlash Blankasi).

Generates executive-grade 100% vector A4 Landscape or A4 Portrait approval sheets
in Uzbek, Russian, or English featuring:
- Crisp vector PrintGoo logo (`printgoo_logo.svg` via PyMuPDF native SVG->PDF)
- Embedded 100% vector label/hangtag artwork (single page OR Front+Back side-by-side)
- CAD-style dimension arrows (`W x H mm`) + scale indicator (`1:1` / zoomed)
- Optional technical overlays (sewing allowance bands, fold crease line, TrimBox/Bleed)
- Auto-detected & editable CMYK/HEX/Spot color palette swatches
- Order specification table, localized approval disclaimer, signature block & contact footer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf

from app.config import BASE_DIR
from engines.color_studio.color_engine import hex_to_rgb01
from engines.design_extractor.extractor_engine import mm_to_pt, pt_to_mm
from engines.label_resizer.resizer_engine import ensure_font_cap_height
from engines.vdp.vdp_engine import resolve_font_path

PROOF_STRINGS: Dict[str, Dict[str, str]] = {
    "uz": {
        "doc_title": "TASDIQLASH MAKETI",
        "doc_subtitle": "Bosmadan oldingi texnik tekshiruv varaqasi",
        "order_no": "Buyurtma №",
        "date": "Sana",
        "version": "Versiya",
        "specs_title": "BUYURTMA MA'LUMOTLARI",
        "client": "Mijoz",
        "product": "Mahsulot / Artikul",
        "size": "Tayyor o'lcham",
        "material": "Material",
        "quantity": "Tiraj (soni)",
        "finishing": "Bukish / Kesish",
        "notes": "Izoh",
        "colors_title": "RANGLAR PALITRASI",
        "scale_label": "Masshtab",
        "scale_1_1": "1:1 (Haqiqiy o'lcham)",
        "scale_zoomed": "kattalashtirilgan",
        "scale_reduced": "kichraytirilgan",
        "front": "OLD TOMON",
        "back": "ORQA TOMON",
        "sew_zone": "Tikish joyi",
        "fold_line": "Bukish chizig'i",
        "bleed_line": "Kesim chegarasi (TrimBox)",
        "approval_title": "TASDIQLASH VA MAS'ULIYAT",
        "disclaimer": (
            "Diqqat! Matn imlosi, o'lchamlar, shtrixkod, tarkib va joylashuvni sinchiklab "
            "tekshiring. Maket tasdiqlangach bosmaga beriladi; tasdiqdan keyingi xatolar "
            "uchun mas'uliyat buyurtmachi zimmasida. Ekran ranglari bosma rangidan biroz "
            "farq qilishi mumkin."
        ),
        "approved_by": "Tasdiqladi (F.I.Sh / Imzo):",
        "approved_date": "Tasdiqlangan sana:",
        "page": "Bet",
    },
    "ru": {
        "doc_title": "МАКЕТ НА УТВЕРЖДЕНИЕ",
        "doc_subtitle": "Бланк согласования перед запуском в печать",
        "order_no": "Заказ №",
        "date": "Дата",
        "version": "Версия",
        "specs_title": "ПАРАМЕТРЫ ЗАКАЗА",
        "client": "Заказчик",
        "product": "Изделие / Артикул",
        "size": "Готовый размер",
        "material": "Материал",
        "quantity": "Тираж",
        "finishing": "Сгиб / Вырубка",
        "notes": "Примечание",
        "colors_title": "ПАЛИТРА ЦВЕТОВ",
        "scale_label": "Масштаб",
        "scale_1_1": "1:1 (Натуральный)",
        "scale_zoomed": "увеличено",
        "scale_reduced": "уменьшено",
        "front": "ЛИЦЕВАЯ",
        "back": "ОБОРОТ",
        "sew_zone": "Припуск на шов",
        "fold_line": "Линия сгиба",
        "bleed_line": "Линия реза (TrimBox)",
        "approval_title": "УТВЕРЖДЕНИЕ МАКЕТА",
        "disclaimer": (
            "Внимание! Пожалуйста, тщательно проверьте тексты, размеры, штрихкоды и "
            "расположение элементов. После утверждения макета ответственность за ошибки "
            "несет заказчик. Цветопередача экрана может незначительно отличаться от печати."
        ),
        "approved_by": "Утвердил (Ф.И.О. / Подпись):",
        "approved_date": "Дата утверждения:",
        "page": "Стр.",
    },
    "en": {
        "doc_title": "APPROVAL PROOF SHEET",
        "doc_subtitle": "Pre-production technical verification sheet",
        "order_no": "Order No.",
        "date": "Date",
        "version": "Rev.",
        "specs_title": "ORDER SPECIFICATIONS",
        "client": "Client",
        "product": "Product / SKU",
        "size": "Finished Size",
        "material": "Material",
        "quantity": "Quantity",
        "finishing": "Fold / Cut",
        "notes": "Notes",
        "colors_title": "COLOR PALETTE",
        "scale_label": "Scale",
        "scale_1_1": "1:1 (Actual Size)",
        "scale_zoomed": "enlarged",
        "scale_reduced": "scaled down",
        "front": "FRONT",
        "back": "BACK",
        "sew_zone": "Sew allowance",
        "fold_line": "Fold line",
        "bleed_line": "Trim line (TrimBox)",
        "approval_title": "CLIENT APPROVAL",
        "disclaimer": (
            "Please carefully verify all spelling, dimensions, barcodes, care symbols, and "
            "layout before approval. Production begins upon confirmation; errors missed after "
            "approval are client responsibility. Screen colors may vary slightly from print."
        ),
        "approved_by": "Approved by (Name / Signature):",
        "approved_date": "Approval Date:",
        "page": "Page",
    },
}


@dataclass
class ProofColorEntry:
    name: str
    hex: str
    cmyk_label: str = ""


@dataclass
class ProofSpec:
    language: str = "uz"  # "uz" | "ru" | "en"
    orientation: str = "landscape"  # "landscape" | "portrait"
    order_number: str = "№ 2026-001"
    revision: str = "v1"
    date_str: str = ""
    client_name: str = ""
    product_name: str = ""
    material: str = "Satin / Neylon"
    quantity: str = ""
    finishing: str = ""
    notes: str = ""
    contact_footer: str = "PrintGoo  •  @printgoo  •  Toshkent"
    pair_front_back: bool = True
    show_trimbox: bool = True
    sew_top_mm: float = 0.0
    sew_bottom_mm: float = 0.0
    sew_left_mm: float = 0.0
    sew_right_mm: float = 0.0
    fold_axis: str = "none"  # "none" | "horizontal" | "vertical"
    colors: List[ProofColorEntry] = field(default_factory=list)


def _find_logo_svg() -> Optional[Path]:
    for candidate in (
        BASE_DIR / "printgoo_logo.svg",
        BASE_DIR / "frontend" / "src" / "assets" / "printgoo_logo.svg",
    ):
        if candidate.is_file():
            return candidate
    return None


def _get_fonts() -> Tuple[Optional[str], Optional[str], Optional[pymupdf.Font], Optional[pymupdf.Font]]:
    reg_path = resolve_font_path("arial")
    bold_path = resolve_font_path("arial-bold") or reg_path
    reg_font = pymupdf.Font(fontfile=reg_path) if reg_path else None
    bold_font = pymupdf.Font(fontfile=bold_path) if bold_path else reg_font
    return reg_path, bold_path, reg_font, bold_font


def _measure_text(text: str, size: float, font_obj: Optional[pymupdf.Font]) -> float:
    if font_obj is not None:
        return float(font_obj.text_length(text, fontsize=size))
    return float(pymupdf.get_text_length(text, fontname="helv", fontsize=size))


def _wrap_text(text: str, max_w_pt: float, size: float, font_obj: Optional[pymupdf.Font]) -> List[str]:
    if not text:
        return []
    lines: List[str] = []
    for para in text.splitlines():
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for w in words[1:]:
            trial = f"{cur} {w}"
            if _measure_text(trial, size, font_obj) <= max_w_pt:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def _put_text(
    page: pymupdf.Page,
    x: float,
    y: float,
    text: str,
    size: float,
    color: Tuple[float, float, float] = (0.09, 0.11, 0.16),
    bold: bool = False,
    align: str = "left",
    reg_path: Optional[str] = None,
    bold_path: Optional[str] = None,
    reg_font: Optional[pymupdf.Font] = None,
    bold_font: Optional[pymupdf.Font] = None,
) -> None:
    if not text:
        return
    fpath = bold_path if bold else reg_path
    fobj = bold_font if bold else reg_font
    tw = _measure_text(text, size, fobj)
    px = x
    if align == "center":
        px = x - tw / 2.0
    elif align == "right":
        px = x - tw

    if fpath:
        fname = "F_PRF_B" if bold else "F_PRF_R"
        page.insert_text(
            pymupdf.Point(px, y),
            text,
            fontsize=size,
            fontname=fname,
            fontfile=fpath,
            color=color,
        )
    else:
        page.insert_text(
            pymupdf.Point(px, y),
            text,
            fontsize=size,
            fontname="hebo" if bold else "helv",
            color=color,
        )


def _draw_dim_arrow_h(
    page: pymupdf.Page,
    x0: float,
    x1: float,
    y_line: float,
    y_target: float,
    label: str,
    fonts: Tuple[Optional[str], Optional[str], Optional[pymupdf.Font], Optional[pymupdf.Font]],
) -> None:
    c = (0.28, 0.34, 0.42)
    s = page.new_shape()
    # Extension lines
    s.draw_line(pymupdf.Point(x0, y_target - 2.0), pymupdf.Point(x0, y_line - 3.0))
    s.draw_line(pymupdf.Point(x1, y_target - 2.0), pymupdf.Point(x1, y_line - 3.0))
    # Main horizontal line
    s.draw_line(pymupdf.Point(x0, y_line), pymupdf.Point(x1, y_line))
    # Left & right arrow heads
    arr = 3.5
    s.draw_polyline([pymupdf.Point(x0 + arr, y_line - 2.0), pymupdf.Point(x0, y_line), pymupdf.Point(x0 + arr, y_line + 2.0)])
    s.draw_polyline([pymupdf.Point(x1 - arr, y_line - 2.0), pymupdf.Point(x1, y_line), pymupdf.Point(x1 - arr, y_line + 2.0)])
    s.finish(color=c, width=0.65)
    s.commit()

    # Pill background behind dimension label
    reg_p, bold_p, reg_f, bold_f = fonts
    tw = _measure_text(label, 8.0, bold_f)
    cx = (x0 + x1) / 2.0
    bg = page.new_shape()
    bg.draw_rect(pymupdf.Rect(cx - tw / 2.0 - 4.0, y_line - 5.5, cx + tw / 2.0 + 4.0, y_line + 4.5))
    bg.finish(fill=(0.97, 0.98, 0.99), color=None)
    bg.commit()
    _put_text(page, cx, y_line + 2.4, label, 8.0, color=(0.08, 0.12, 0.18), bold=True, align="center",
              reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)


def _draw_dim_arrow_v(
    page: pymupdf.Page,
    y0: float,
    y1: float,
    x_line: float,
    x_target: float,
    label: str,
    fonts: Tuple[Optional[str], Optional[str], Optional[pymupdf.Font], Optional[pymupdf.Font]],
) -> None:
    c = (0.28, 0.34, 0.42)
    s = page.new_shape()
    s.draw_line(pymupdf.Point(x_target + 2.0, y0), pymupdf.Point(x_line + 3.0, y0))
    s.draw_line(pymupdf.Point(x_target + 2.0, y1), pymupdf.Point(x_line + 3.0, y1))
    s.draw_line(pymupdf.Point(x_line, y0), pymupdf.Point(x_line, y1))
    arr = 3.5
    s.draw_polyline([pymupdf.Point(x_line - 2.0, y0 + arr), pymupdf.Point(x_line, y0), pymupdf.Point(x_line + 2.0, y0 + arr)])
    s.draw_polyline([pymupdf.Point(x_line - 2.0, y1 - arr), pymupdf.Point(x_line, y1), pymupdf.Point(x_line + 2.0, y1 - arr)])
    s.finish(color=c, width=0.65)
    s.commit()

    reg_p, bold_p, reg_f, bold_f = fonts
    tw = _measure_text(label, 8.0, bold_f)
    cy = (y0 + y1) / 2.0
    bg = page.new_shape()
    bg.draw_rect(pymupdf.Rect(x_line - 4.0, cy - 5.5, x_line + tw + 6.0, cy + 4.5))
    bg.finish(fill=(0.97, 0.98, 0.99), color=None)
    bg.commit()
    _put_text(page, x_line + 1.0, cy + 2.4, label, 8.0, color=(0.08, 0.12, 0.18), bold=True, align="left",
              reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)


def _draw_artwork_overlays(
    page: pymupdf.Page,
    placed_rect: pymupdf.Rect,
    orig_w_mm: float,
    orig_h_mm: float,
    trim_rect_mm: Optional[Tuple[float, float, float, float]],
    spec: ProofSpec,
) -> None:
    scale_x = placed_rect.width / max(orig_w_mm, 0.1)
    scale_y = placed_rect.height / max(orig_h_mm, 0.1)

    # Sewing allowance translucent amber bands
    sew_bands: List[pymupdf.Rect] = []
    if spec.sew_top_mm > 0.2:
        h = min(placed_rect.height * 0.45, spec.sew_top_mm * scale_y)
        sew_bands.append(pymupdf.Rect(placed_rect.x0, placed_rect.y0, placed_rect.x1, placed_rect.y0 + h))
    if spec.sew_bottom_mm > 0.2:
        h = min(placed_rect.height * 0.45, spec.sew_bottom_mm * scale_y)
        sew_bands.append(pymupdf.Rect(placed_rect.x0, placed_rect.y1 - h, placed_rect.x1, placed_rect.y1))
    if spec.sew_left_mm > 0.2:
        w = min(placed_rect.width * 0.45, spec.sew_left_mm * scale_x)
        sew_bands.append(pymupdf.Rect(placed_rect.x0, placed_rect.y0, placed_rect.x0 + w, placed_rect.y1))
    if spec.sew_right_mm > 0.2:
        w = min(placed_rect.width * 0.45, spec.sew_right_mm * scale_x)
        sew_bands.append(pymupdf.Rect(placed_rect.x1 - w, placed_rect.y0, placed_rect.x1, placed_rect.y1))

    for sb in sew_bands:
        s = page.new_shape()
        s.draw_rect(sb)
        s.finish(fill=(0.96, 0.62, 0.04), fill_opacity=0.22, color=(0.85, 0.47, 0.02), width=0.6, dashes="[3 2]")
        s.commit()

    # TrimBox dashed green outline if TrimBox < MediaBox
    if spec.show_trimbox and trim_rect_mm is not None:
        tx0, ty0, tx1, ty1 = trim_rect_mm
        tr = pymupdf.Rect(
            placed_rect.x0 + tx0 * scale_x,
            placed_rect.y0 + ty0 * scale_y,
            placed_rect.x0 + tx1 * scale_x,
            placed_rect.y0 + ty1 * scale_y,
        )
        s = page.new_shape()
        s.draw_rect(tr)
        s.finish(color=(0.06, 0.62, 0.34), width=0.8, dashes="[4 2]")
        s.commit()

    # Fold crease red dashed centerline
    faxis = (spec.fold_axis or "none").strip().lower()
    if faxis == "horizontal":
        cy = (placed_rect.y0 + placed_rect.y1) / 2.0
        s = page.new_shape()
        s.draw_line(pymupdf.Point(placed_rect.x0 - 5, cy), pymupdf.Point(placed_rect.x1 + 5, cy))
        s.finish(color=(0.88, 0.14, 0.18), width=0.9, dashes="[4 3]")
        s.commit()
    elif faxis == "vertical":
        cx = (placed_rect.x0 + placed_rect.x1) / 2.0
        s = page.new_shape()
        s.draw_line(pymupdf.Point(cx, placed_rect.y0 - 5), pymupdf.Point(cx, placed_rect.y1 + 5))
        s.finish(color=(0.88, 0.14, 0.18), width=0.9, dashes="[4 3]")
        s.commit()


def build_proof_sheet_doc(
    source_pages: List[Tuple[Path, int, str]],
    spec: Optional[ProofSpec] = None,
) -> pymupdf.Document:
    """
    Builds a crisp multi-page (or paired Front+Back) A4 Client Approval Proof PDF.
    `source_pages`: list of `(pdf_path, page_index, label)`.
    """
    if not source_pages:
        raise ValueError("Tasdiqlash blankasi uchun kamida bitta dizayn sahifasi kerak.")

    s = spec or ProofSpec()
    lang = (s.language or "uz").strip().lower()
    if lang not in PROOF_STRINGS:
        lang = "uz"
    tr = PROOF_STRINGS[lang]

    orient = (s.orientation or "landscape").strip().lower()
    page_w_mm, page_h_mm = (210.0, 297.0) if orient == "portrait" else (297.0, 210.0)
    page_w_pt, page_h_pt = mm_to_pt(page_w_mm), mm_to_pt(page_h_mm)

    fonts = _get_fonts()
    reg_p, bold_p, reg_f, bold_f = fonts
    date_label = s.date_str.strip() or datetime.now().strftime("%d.%m.%Y")

    # Prepare PrintGoo vector logo PDF once
    logo_doc: Optional[pymupdf.Document] = None
    logo_svg = _find_logo_svg()
    if logo_svg is not None:
        try:
            svg_d = pymupdf.open(str(logo_svg))
            logo_bytes = svg_d.convert_to_pdf()
            svg_d.close()
            logo_doc = pymupdf.open("pdf", logo_bytes)
        except Exception:
            logo_doc = None

    # Group source pages into sheets (pair 2 per sheet if pair_front_back & >=2 pages)
    groups: List[List[Tuple[Path, int, str]]] = []
    if s.pair_front_back and len(source_pages) >= 2:
        for i in range(0, len(source_pages), 2):
            groups.append(source_pages[i : i + 2])
    else:
        groups = [[sp] for sp in source_pages]

    out_doc = pymupdf.open()
    try:
        total_sheets = len(groups)
        for sheet_idx, group in enumerate(groups, start=1):
            page = out_doc.new_page(width=page_w_pt, height=page_h_pt)

            # White clean sheet background
            bg = page.new_shape()
            bg.draw_rect(page.rect)
            bg.finish(fill=(1.0, 1.0, 1.0), color=None)
            bg.commit()

            m_mm = 11.0
            m_pt = mm_to_pt(m_mm)

            # ---- HEADER BANNER ----
            hdr_h = mm_to_pt(18.0)
            if logo_doc is not None:
                logo_rect = pymupdf.Rect(m_pt, mm_to_pt(7.0), m_pt + mm_to_pt(36.0), mm_to_pt(22.5))
                page.show_pdf_page(logo_rect, logo_doc, 0, keep_proportion=True)
            else:
                _put_text(page, m_pt, mm_to_pt(16.0), "PrintGoo", 16.0, bold=True,
                          reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)

            # Title block
            title_x = m_pt + mm_to_pt(42.0)
            _put_text(page, title_x, mm_to_pt(13.5), tr["doc_title"], 14.0, color=(0.07, 0.11, 0.18), bold=True,
                      reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)
            _put_text(page, title_x, mm_to_pt(18.8), tr["doc_subtitle"], 8.0, color=(0.42, 0.47, 0.55),
                      reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)

            # Order / Version / Date on right
            rx = page_w_pt - m_pt
            order_line = f"{tr['order_no']}: {s.order_number or '—'}   |   {tr['version']}: {s.revision or 'v1'}"
            date_line = f"{tr['date']}: {date_label}"
            _put_text(page, rx, mm_to_pt(13.0), order_line, 9.5, color=(0.09, 0.14, 0.24), bold=True, align="right",
                      reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)
            _put_text(page, rx, mm_to_pt(18.5), date_line, 8.5, color=(0.38, 0.44, 0.52), align="right",
                      reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)

            # Header accent divider
            hl = page.new_shape()
            hl.draw_line(pymupdf.Point(m_pt, mm_to_pt(24.0)), pymupdf.Point(page_w_pt - m_pt, mm_to_pt(24.0)))
            hl.finish(color=(0.12, 0.35, 0.68), width=1.4)
            hl.commit()

            # ---- LAYOUT REGIONS (Landscape vs Portrait) ----
            if orient == "landscape":
                stage_rect = pymupdf.Rect(m_pt, mm_to_pt(28.0), mm_to_pt(186.0), mm_to_pt(194.0))
                info_x0 = mm_to_pt(191.0)
                info_x1 = page_w_pt - m_pt
                spec_rect = pymupdf.Rect(info_x0, mm_to_pt(28.0), info_x1, mm_to_pt(108.0))
                colors_rect = pymupdf.Rect(info_x0, mm_to_pt(112.0), info_x1, mm_to_pt(150.0))
                approve_rect = pymupdf.Rect(info_x0, mm_to_pt(154.0), info_x1, mm_to_pt(194.0))
            else:
                stage_rect = pymupdf.Rect(m_pt, mm_to_pt(28.0), page_w_pt - m_pt, mm_to_pt(175.0))
                mid_x = page_w_pt * 0.56
                spec_rect = pymupdf.Rect(m_pt, mm_to_pt(180.0), mid_x - mm_to_pt(2.5), mm_to_pt(246.0))
                colors_rect = pymupdf.Rect(mid_x + mm_to_pt(2.5), mm_to_pt(180.0), page_w_pt - m_pt, mm_to_pt(246.0))
                approve_rect = pymupdf.Rect(m_pt, mm_to_pt(250.0), page_w_pt - m_pt, mm_to_pt(283.0))

            # ---- ARTWORK STAGE CARD ----
            st_shape = page.new_shape()
            st_shape.draw_rect(stage_rect)
            st_shape.finish(fill=(0.97, 0.98, 0.99), color=(0.82, 0.86, 0.91), width=0.8)
            st_shape.commit()

            # Place 1 or 2 panels inside stage_rect with crisp CAD dimension arrows
            dim_pad_top = mm_to_pt(16.0)
            dim_pad_right = mm_to_pt(22.0)
            dim_pad_left = mm_to_pt(10.0)
            dim_pad_bot = mm_to_pt(14.0)
            slot_gap = mm_to_pt(18.0) if len(group) > 1 else 0.0

            avail_w = stage_rect.width - dim_pad_left - dim_pad_right - slot_gap
            avail_h = stage_rect.height - dim_pad_top - dim_pad_bot
            slot_w = avail_w / len(group)

            size_labels: List[str] = []
            scale_summary = ""

            for idx_in_grp, (src_path, src_pno, src_lbl) in enumerate(group):
                sdoc = pymupdf.open(str(src_path))
                try:
                    spage = sdoc[src_pno]
                    sw_pt = float(spage.rect.width)
                    sh_pt = float(spage.rect.height)
                    sw_mm = pt_to_mm(sw_pt)
                    sh_mm = pt_to_mm(sh_pt)

                    tb = spage.trimbox
                    trim_mm_rel: Optional[Tuple[float, float, float, float]] = None
                    disp_w_mm, disp_h_mm = sw_mm, sh_mm
                    if tb and not tb.is_empty and (abs(tb.width - sw_pt) > 0.5 or abs(tb.height - sh_pt) > 0.5):
                        trim_mm_rel = (
                            pt_to_mm(tb.x0 - spage.rect.x0),
                            pt_to_mm(tb.y0 - spage.rect.y0),
                            pt_to_mm(tb.x1 - spage.rect.x0),
                            pt_to_mm(tb.y1 - spage.rect.y0),
                        )
                        disp_w_mm = pt_to_mm(tb.width)
                        disp_h_mm = pt_to_mm(tb.height)

                    size_labels.append(f"{disp_w_mm:.1f} × {disp_h_mm:.1f} mm")

                    # Fit inside slot keeping true aspect ratio (cap upscale at 3.5x so tiny tags look sharp)
                    fit_scale = min(slot_w / max(sw_pt, 1.0), avail_h / max(sh_pt, 1.0), 3.5)
                    # Snap near 1:1 if within 15% of 1:1 and fits cleanly
                    if 0.98 <= fit_scale <= 1.25 and sw_pt <= slot_w and sh_pt <= avail_h:
                        fit_scale = 1.0

                    dw = sw_pt * fit_scale
                    dh = sh_pt * fit_scale

                    slot_x0 = stage_rect.x0 + dim_pad_left + idx_in_grp * (slot_w + slot_gap)
                    px0 = slot_x0 + (slot_w - dw) / 2.0
                    py0 = stage_rect.y0 + dim_pad_top + (avail_h - dh) / 2.0
                    placed = pymupdf.Rect(px0, py0, px0 + dw, py0 + dh)

                    # Drop-shadow & crisp white paper mat under placed artwork
                    sh_box = page.new_shape()
                    sh_box.draw_rect(pymupdf.Rect(placed.x0 + 2.5, placed.y0 + 2.5, placed.x1 + 2.5, placed.y1 + 2.5))
                    sh_box.finish(fill=(0.86, 0.89, 0.93), color=None)
                    sh_box.commit()

                    mat = page.new_shape()
                    mat.draw_rect(placed)
                    mat.finish(fill=(1.0, 1.0, 1.0), color=(0.70, 0.75, 0.82), width=0.5)
                    mat.commit()

                    page.show_pdf_page(placed, sdoc, src_pno, keep_proportion=True)

                    _draw_artwork_overlays(page, placed, sw_mm, sh_mm, trim_mm_rel, s)

                    # CAD dimension arrows
                    _draw_dim_arrow_h(page, placed.x0, placed.x1, placed.y0 - mm_to_pt(6.0), placed.y0, f"{sw_mm:.1f} mm", fonts)
                    _draw_dim_arrow_v(page, placed.y0, placed.y1, placed.x1 + mm_to_pt(5.5), placed.x1, f"{sh_mm:.1f} mm", fonts)

                    if len(group) > 1:
                        side_tag = tr["front"] if idx_in_grp == 0 else tr["back"]
                        _put_text(page, (placed.x0 + placed.x1) / 2.0, placed.y1 + mm_to_pt(5.5), side_tag, 7.5,
                                  color=(0.30, 0.36, 0.44), bold=True, align="center",
                                  reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)

                    if idx_in_grp == 0:
                        if abs(fit_scale - 1.0) < 0.03:
                            scale_summary = f"{tr['scale_label']}: {tr['scale_1_1']}"
                        elif fit_scale > 1.0:
                            scale_summary = f"{tr['scale_label']}: {fit_scale:.1f}:1 ({round(fit_scale * 100)}% — {tr['scale_zoomed']})"
                        else:
                            scale_summary = f"{tr['scale_label']}: 1:{1.0 / fit_scale:.1f} ({round(fit_scale * 100)}% — {tr['scale_reduced']})"
                finally:
                    sdoc.close()

            # Stage bottom caption (Scale + guide legend)
            legend_parts = [scale_summary]
            if s.sew_top_mm > 0.2 or s.sew_bottom_mm > 0.2 or s.sew_left_mm > 0.2 or s.sew_right_mm > 0.2:
                legend_parts.append(f"■ {tr['sew_zone']}")
            if s.fold_axis in ("horizontal", "vertical"):
                legend_parts.append(f"--- {tr['fold_line']}")
            _put_text(
                page,
                stage_rect.x0 + mm_to_pt(4.0),
                stage_rect.y1 - mm_to_pt(3.0),
                "   •   ".join(p for p in legend_parts if p),
                7.2,
                color=(0.35, 0.42, 0.50),
                reg_path=reg_p,
                bold_path=bold_p,
                reg_font=reg_f,
                bold_font=bold_f,
            )

            # ---- SPECIFICATIONS CARD ----
            sp_box = page.new_shape()
            sp_box.draw_rect(spec_rect)
            sp_box.finish(fill=(1.0, 1.0, 1.0), color=(0.82, 0.86, 0.91), width=0.8)
            sp_box.commit()

            # Section header strip
            sh_hdr = page.new_shape()
            sh_hdr.draw_rect(pymupdf.Rect(spec_rect.x0, spec_rect.y0, spec_rect.x1, spec_rect.y0 + mm_to_pt(7.0)))
            sh_hdr.finish(fill=(0.12, 0.24, 0.45), color=None)
            sh_hdr.commit()
            _put_text(page, spec_rect.x0 + mm_to_pt(3.5), spec_rect.y0 + mm_to_pt(4.8), tr["specs_title"], 8.0,
                      color=(1.0, 1.0, 1.0), bold=True, reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)

            spec_rows = [
                (tr["client"], s.client_name or "—"),
                (tr["product"], s.product_name or group[0][2]),
                (tr["size"], size_labels[0] if size_labels else "—"),
                (tr["material"], s.material or "—"),
                (tr["quantity"], s.quantity or "—"),
                (tr["finishing"], s.finishing or "—"),
            ]
            cur_y = spec_rect.y0 + mm_to_pt(11.5)
            row_step = mm_to_pt(8.2)
            key_w = mm_to_pt(31.0)
            for r_i, (k_txt, v_txt) in enumerate(spec_rows):
                if cur_y > spec_rect.y1 - mm_to_pt(10.0):
                    break
                if r_i % 2 == 1:
                    alt = page.new_shape()
                    alt.draw_rect(pymupdf.Rect(spec_rect.x0 + 1, cur_y - mm_to_pt(5.2), spec_rect.x1 - 1, cur_y + mm_to_pt(2.6)))
                    alt.finish(fill=(0.97, 0.98, 0.99), color=None)
                    alt.commit()
                _put_text(page, spec_rect.x0 + mm_to_pt(3.2), cur_y, k_txt, 7.6, color=(0.40, 0.46, 0.54),
                          reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)
                # Clip long values cleanly
                val_str = str(v_txt)
                max_vw = spec_rect.width - key_w - mm_to_pt(5.5)
                while len(val_str) > 3 and _measure_text(val_str, 8.0, bold_f) > max_vw:
                    val_str = val_str[:-2] + "…"
                _put_text(page, spec_rect.x0 + key_w, cur_y, val_str, 8.0, color=(0.08, 0.11, 0.17), bold=True,
                          reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)
                cur_y += row_step

            if s.notes and cur_y <= spec_rect.y1 - mm_to_pt(3.0):
                _put_text(page, spec_rect.x0 + mm_to_pt(3.2), cur_y, f"{tr['notes']}:", 7.4, color=(0.40, 0.46, 0.54),
                          reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)
                note_lines = _wrap_text(s.notes, spec_rect.width - mm_to_pt(20.0), 7.5, reg_f)[:2]
                for nl in note_lines:
                    _put_text(page, spec_rect.x0 + mm_to_pt(18.0), cur_y, nl, 7.5, color=(0.15, 0.19, 0.26),
                              reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)
                    cur_y += mm_to_pt(3.8)

            # ---- COLOR PALETTE CARD ----
            cl_box = page.new_shape()
            cl_box.draw_rect(colors_rect)
            cl_box.finish(fill=(1.0, 1.0, 1.0), color=(0.82, 0.86, 0.91), width=0.8)
            cl_box.commit()

            cl_hdr = page.new_shape()
            cl_hdr.draw_rect(pymupdf.Rect(colors_rect.x0, colors_rect.y0, colors_rect.x1, colors_rect.y0 + mm_to_pt(6.5)))
            cl_hdr.finish(fill=(0.94, 0.96, 0.98), color=(0.82, 0.86, 0.91), width=0.5)
            cl_hdr.commit()
            _put_text(page, colors_rect.x0 + mm_to_pt(3.2), colors_rect.y0 + mm_to_pt(4.5),
                      f"{tr['colors_title']} ({len(s.colors)})", 7.5, color=(0.14, 0.22, 0.36), bold=True,
                      reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)

            cy = colors_rect.y0 + mm_to_pt(10.5)
            for col in s.colors[:6]:
                if cy > colors_rect.y1 - mm_to_pt(2.0):
                    break
                rgb = hex_to_rgb01(col.hex)
                sw_r = pymupdf.Rect(colors_rect.x0 + mm_to_pt(3.2), cy - mm_to_pt(3.4),
                                    colors_rect.x0 + mm_to_pt(7.2), cy + mm_to_pt(0.6))
                sw_s = page.new_shape()
                sw_s.draw_rect(sw_r)
                sw_s.finish(fill=rgb, color=(0.45, 0.50, 0.58), width=0.4)
                sw_s.commit()

                _put_text(page, colors_rect.x0 + mm_to_pt(9.5), cy, col.name[:26], 7.4, color=(0.10, 0.14, 0.20), bold=True,
                          reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)
                if col.cmyk_label:
                    _put_text(page, colors_rect.x1 - mm_to_pt(3.0), cy, col.cmyk_label, 6.8, color=(0.42, 0.48, 0.56), align="right",
                              reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)
                cy += mm_to_pt(5.0)

            # ---- APPROVAL & DISCLAIMER CARD ----
            ap_box = page.new_shape()
            ap_box.draw_rect(approve_rect)
            ap_box.finish(fill=(1.0, 0.99, 0.94), color=(0.90, 0.65, 0.16), width=0.8)
            ap_box.commit()

            _put_text(page, approve_rect.x0 + mm_to_pt(3.2), approve_rect.y0 + mm_to_pt(5.0), tr["approval_title"], 7.5,
                      color=(0.64, 0.36, 0.04), bold=True, reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)

            disc_lines = _wrap_text(tr["disclaimer"], approve_rect.width - mm_to_pt(6.4), 6.5, reg_f)[:4]
            dy = approve_rect.y0 + mm_to_pt(9.2)
            for dl in disc_lines:
                _put_text(page, approve_rect.x0 + mm_to_pt(3.2), dy, dl, 6.5, color=(0.30, 0.25, 0.18),
                          reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)
                dy += mm_to_pt(3.3)

            # Signature line
            sig_y = approve_rect.y1 - mm_to_pt(5.5)
            _put_text(page, approve_rect.x0 + mm_to_pt(3.2), sig_y, tr["approved_by"], 6.8, color=(0.25, 0.28, 0.34), bold=True,
                      reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)
            sig_line = page.new_shape()
            sig_line.draw_line(pymupdf.Point(approve_rect.x0 + mm_to_pt(46.0), sig_y + 1.0),
                               pymupdf.Point(approve_rect.x1 - mm_to_pt(3.2), sig_y + 1.0))
            sig_line.finish(color=(0.55, 0.58, 0.64), width=0.5)
            sig_line.commit()

            # ---- FOOTER ----
            fy = page_h_pt - mm_to_pt(5.5)
            _put_text(page, m_pt, fy, s.contact_footer or "PrintGoo", 7.2, color=(0.45, 0.50, 0.58),
                      reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)
            _put_text(page, page_w_pt - m_pt, fy, f"{tr['page']} {sheet_idx} / {total_sheets}", 7.2,
                      color=(0.45, 0.50, 0.58), align="right",
                      reg_path=reg_p, bold_path=bold_p, reg_font=reg_f, bold_font=bold_f)

        ensure_font_cap_height(out_doc)
        compact = out_doc.tobytes(garbage=3, deflate=True)
        return pymupdf.open("pdf", compact)
    finally:
        out_doc.close()
        if logo_doc is not None:
            logo_doc.close()
