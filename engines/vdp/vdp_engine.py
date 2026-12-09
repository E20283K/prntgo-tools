"""
Universal Variable Data Printing (VDP) Engine (Milestone 1D).

Supports:
1. Auto-detecting `{{TAG}}` placeholders inside any template PDF (even when split across spans).
2. Visual zone replacement (`cover_existing=True`) with automatic background color sampling
   so existing sizes, articles, or barcodes on client PDFs are cleanly replaced.
3. 100% vector text rendering with custom/system TTF fonts (Unicode Cyrillic/Uzbek support),
   auto-shrink-to-fit, alignment, and 0/90/180/270° rotation.
4. 100% vector barcodes (EAN-13, EAN-8, Code128, QR, ECC200 DataMatrix / Asl Belgisi).
5. Optional post-processing to convert text to curves via Ghostscript (`gs_runner.py`).
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf

from app.config import FONTS_DIR
from engines.design_extractor.extractor_engine import mm_to_pt, pt_to_mm
from engines.label_resizer.resizer_engine import (
    ensure_font_cap_height,
    strip_clip_paths_from_stream,
)
from engines.vdp.barcode_vector import SUPPORTED_BARCODE_TYPES, draw_barcode_in_rect

PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_\-]+)\s*\}\}")
FORMULA_TOKEN_RE = re.compile(r"\{([A-Za-z0-9_\-]+)\}")


@dataclass
class VdpFieldSpec:
    id: str
    name: str
    field_type: str = "text"  # "text" | "ean13" | "ean8" | "code128" | "qr" | "datamatrix" | "counter"
    column: str = ""  # Bound column name in Excel/CSV
    template_str: str = ""  # Optional formula e.g. "{ART} / {SIZE}"
    rect_mm: Tuple[float, float, float, float] = (5.0, 5.0, 25.0, 12.0)  # top-down (x0, y0, x1, y1)
    cover_existing: bool = True
    cover_mode: str = "auto"  # "auto" | "white" | "custom" | "transparent"
    cover_color_hex: str = "#FFFFFF"
    font_name: str = "arial"
    font_size_pt: float = 9.0
    auto_shrink: bool = True
    align: str = "center"  # "left" | "center" | "right"
    valign: str = "middle"  # "top" | "middle" | "bottom"
    color_hex: str = "#000000"
    rotation: int = 0  # 0 | 90 | 180 | 270
    show_barcode_text: bool = True
    bwr_pt: float = 0.08
    counter_start: int = 1
    counter_step: int = 1
    counter_pad: int = 4
    counter_prefix: str = ""
    counter_suffix: str = ""
    from_placeholder: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "field_type": self.field_type,
            "column": self.column,
            "template_str": self.template_str,
            "rect_mm": [round(v, 2) for v in self.rect_mm],
            "cover_existing": self.cover_existing,
            "cover_mode": self.cover_mode,
            "cover_color_hex": self.cover_color_hex,
            "font_name": self.font_name,
            "font_size_pt": round(self.font_size_pt, 2),
            "auto_shrink": self.auto_shrink,
            "align": self.align,
            "valign": self.valign,
            "color_hex": self.color_hex,
            "rotation": self.rotation,
            "show_barcode_text": self.show_barcode_text,
            "bwr_pt": self.bwr_pt,
            "counter_start": self.counter_start,
            "counter_step": self.counter_step,
            "counter_pad": self.counter_pad,
            "counter_prefix": self.counter_prefix,
            "counter_suffix": self.counter_suffix,
            "from_placeholder": self.from_placeholder,
        }


def hex_to_rgb01(hex_str: Optional[str]) -> Tuple[float, float, float]:
    s = (hex_str or "#000000").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return (0.0, 0.0, 0.0)
    try:
        r = int(s[0:2], 16) / 255.0
        g = int(s[2:4], 16) / 255.0
        b = int(s[4:6], 16) / 255.0
        return (r, g, b)
    except ValueError:
        return (0.0, 0.0, 0.0)


def rgb01_to_hex(rgb: Tuple[float, float, float]) -> str:
    r = max(0, min(255, round(rgb[0] * 255)))
    g = max(0, min(255, round(rgb[1] * 255)))
    b = max(0, min(255, round(rgb[2] * 255)))
    return f"#{r:02X}{g:02X}{b:02X}"


def list_available_fonts() -> List[Dict[str, str]]:
    """Lists bundled fonts from `data/fonts` plus common Unicode system TTF fonts."""
    fonts: List[Dict[str, str]] = []
    seen_keys: set[str] = set()

    def _add(key: str, label: str, path: Path, source: str) -> None:
        k = key.lower()
        if k in seen_keys or not path.is_file():
            return
        seen_keys.add(k)
        fonts.append({"key": key, "label": label, "path": str(path), "source": source})

    # 1. Project bundled / user-uploaded fonts in data/fonts
    if FONTS_DIR.is_dir():
        for p in sorted(FONTS_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() in (".ttf", ".otf"):
                _add(p.stem.lower(), f"{p.stem} (PrintGoo)", p, "custom")

    # 2. Common cross-platform system TTF fonts (supports Cyrillic & Uzbek Latin)
    sys_candidates = [
        ("arial", "Arial Regular", ["C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"]),
        ("arial-bold", "Arial Bold", ["C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"]),
        ("dejavu-sans", "DejaVu Sans", ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/verdana.ttf"]),
        ("dejavu-bold", "DejaVu Sans Bold", ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/verdanab.ttf"]),
        ("times", "Times / Liberation Serif", ["C:/Windows/Fonts/times.ttf", "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"]),
        ("mono", "Courier / Liberation Mono", ["C:/Windows/Fonts/cour.ttf", "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"]),
    ]
    for key, label, paths in sys_candidates:
        for p_str in paths:
            p = Path(p_str)
            if p.is_file():
                _add(key, label, p, "system")
                break

    if not fonts:
        fonts.append({"key": "helv", "label": "Helvetica (PDF Built-in)", "path": "", "source": "builtin"})
    return fonts


def resolve_font_path(font_name: Optional[str]) -> Optional[str]:
    """Resolves a font key or filename to an actual TTF/OTF path on disk."""
    avail = list_available_fonts()
    if not avail:
        return None
    wanted = (font_name or "").strip().lower()
    for f in avail:
        if f["key"].lower() == wanted or Path(f["path"]).stem.lower() == wanted:
            return f["path"] or None
    for f in avail:
        if wanted and wanted in f["key"].lower():
            return f["path"] or None
    return avail[0]["path"] or None


def resolve_ocrb_font_path() -> Optional[str]:
    """Returns bundled OCR-B font path for EAN-13 digits if present, else Arial."""
    for f in list_available_fonts():
        if "ocr" in f["key"].lower():
            return f["path"] or None
    return resolve_font_path("arial")


def _guess_field_type_from_tag(tag: str) -> str:
    up = tag.upper()
    if "EAN13" in up or "BARCODE" in up or "SHTRIX" in up or up == "EAN":
        return "ean13"
    if "EAN8" in up:
        return "ean8"
    if "CODE128" in up or "C128" in up:
        return "code128"
    if "DATAMATRIX" in up or up in ("DM", "KIZ", "ASL", "CHESTNIY"):
        return "datamatrix"
    if "QR" in up:
        return "qr"
    if up in ("NO", "NUM", "COUNTER", "SEQ"):
        return "counter"
    return "text"


def sample_zone_bg_rgb(page: pymupdf.Page, rect_pt: pymupdf.Rect) -> Tuple[float, float, float]:
    """Samples median RGB color right around `rect_pt` perimeter to match colored label backgrounds."""
    margin = 2.0
    pr = page.rect
    clip = pymupdf.Rect(
        max(pr.x0, rect_pt.x0 - margin),
        max(pr.y0, rect_pt.y0 - margin),
        min(pr.x1, rect_pt.x1 + margin),
        min(pr.y1, rect_pt.y1 + margin),
    )
    if clip.is_empty or clip.width < 1 or clip.height < 1:
        return (1.0, 1.0, 1.0)
    try:
        pix = page.get_pixmap(matrix=pymupdf.Matrix(2.0, 2.0), clip=clip, alpha=False)
        w, h = pix.width, pix.height
        if w < 3 or h < 3:
            return (1.0, 1.0, 1.0)
        rs: List[int] = []
        gs: List[int] = []
        bs: List[int] = []
        step_x = max(1, w // 16)
        step_y = max(1, h // 16)
        for x in range(0, w, step_x):
            for y in (0, h - 1):
                px = pix.pixel(x, y)
                rs.append(px[0])
                gs.append(px[1])
                bs.append(px[2])
        for y in range(0, h, step_y):
            for x in (0, w - 1):
                px = pix.pixel(x, y)
                rs.append(px[0])
                gs.append(px[1])
                bs.append(px[2])
        return (
            statistics.median(rs) / 255.0,
            statistics.median(gs) / 255.0,
            statistics.median(bs) / 255.0,
        )
    except Exception:
        return (1.0, 1.0, 1.0)


def sample_zone_bg_hex(page: pymupdf.Page, rect_mm: Tuple[float, float, float, float]) -> str:
    r_pt = pymupdf.Rect(*(mm_to_pt(v) for v in rect_mm))
    return rgb01_to_hex(sample_zone_bg_rgb(page, r_pt))


def detect_template_placeholders(page: pymupdf.Page) -> List[VdpFieldSpec]:
    """
    Scans `page` for `{{TAG}}` placeholders (including tags split across adjacent spans)
    and returns ready-to-use `VdpFieldSpec` entries with exact mm bounding boxes.
    """
    detected: List[VdpFieldSpec] = []
    text_dict = page.get_text("dict")
    idx = 0

    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue
            combined = ""
            span_ranges: List[Tuple[int, int, Dict[str, Any]]] = []
            for sp in spans:
                t = str(sp.get("text") or "")
                start = len(combined)
                combined += t
                span_ranges.append((start, len(combined), sp))

            for m in PLACEHOLDER_RE.finditer(combined):
                tag = m.group(1).strip()
                m_start, m_end = m.start(), m.end()
                hit_spans = [
                    sp for (s0, s1, sp) in span_ranges
                    if s1 > m_start and s0 < m_end
                ]
                if not hit_spans:
                    continue
                x0 = min(sp["bbox"][0] for sp in hit_spans)
                y0 = min(sp["bbox"][1] for sp in hit_spans)
                x1 = max(sp["bbox"][2] for sp in hit_spans)
                y1 = max(sp["bbox"][3] for sp in hit_spans)

                # Slight padding so cover rect cleanly removes the entire placeholder text
                pad = 0.8
                rect_pt = pymupdf.Rect(
                    max(0.0, x0 - pad),
                    max(0.0, y0 - pad),
                    min(page.rect.width, x1 + pad),
                    min(page.rect.height, y1 + pad),
                )
                first_sp = hit_spans[0]
                fs = float(first_sp.get("size") or 9.0)
                c_int = int(first_sp.get("color") or 0)
                c_rgb = (((c_int >> 16) & 0xFF) / 255.0, ((c_int >> 8) & 0xFF) / 255.0, (c_int & 0xFF) / 255.0)
                bg_hex = rgb01_to_hex(sample_zone_bg_rgb(page, rect_pt))

                idx += 1
                ftype = _guess_field_type_from_tag(tag)
                detected.append(
                    VdpFieldSpec(
                        id=f"ph_{idx}_{tag.lower()}",
                        name=tag,
                        field_type=ftype,
                        column=tag,
                        rect_mm=(
                            pt_to_mm(rect_pt.x0),
                            pt_to_mm(rect_pt.y0),
                            pt_to_mm(rect_pt.x1),
                            pt_to_mm(rect_pt.y1),
                        ),
                        cover_existing=True,
                        cover_mode="auto",
                        cover_color_hex=bg_hex,
                        font_name="arial",
                        font_size_pt=max(5.0, round(fs, 1)),
                        auto_shrink=True,
                        align="center",
                        valign="middle",
                        color_hex=rgb01_to_hex(c_rgb),
                        from_placeholder=True,
                    )
                )
    return detected


def resolve_field_value(
    field_spec: VdpFieldSpec,
    row: Dict[str, Any],
    row_index: int = 0,
) -> str:
    """Computes the exact string value for `field_spec` on data row `row_index`."""
    if field_spec.field_type == "counter":
        num = int(field_spec.counter_start) + row_index * int(field_spec.counter_step or 1)
        pad = max(1, int(field_spec.counter_pad or 1))
        return f"{field_spec.counter_prefix}{str(num).zfill(pad)}{field_spec.counter_suffix}"

    # Case-insensitive column map
    ci_map = {str(k).strip().lower(): str(v if v is not None else "").strip() for k, v in row.items()}

    if field_spec.template_str and "{" in field_spec.template_str:
        def _repl(m: re.Match[str]) -> str:
            key = m.group(1).strip().lower()
            return ci_map.get(key, "")
        return FORMULA_TOKEN_RE.sub(_repl, field_spec.template_str).strip()

    col = (field_spec.column or field_spec.name or "").strip().lower()
    return ci_map.get(col, "")


def _draw_text_in_rect(
    page: pymupdf.Page,
    rect: pymupdf.Rect,
    text: str,
    spec: VdpFieldSpec,
) -> None:
    if not text:
        return

    rgb = hex_to_rgb01(spec.color_hex)
    is_black = rgb[0] <= 0.02 and rgb[1] <= 0.02 and rgb[2] <= 0.02
    draw_color = (0.0,) if is_black else rgb

    font_path = resolve_font_path(spec.font_name)
    rot = int(spec.rotation or 0) % 360

    def _render_upright(target_page: pymupdf.Page, box: pymupdf.Rect) -> None:
        fs = max(3.5, float(spec.font_size_pt or 9.0))
        font_obj: Optional[pymupdf.Font] = None
        if font_path:
            try:
                font_obj = pymupdf.Font(fontfile=font_path)
            except Exception:
                font_obj = None

        def _measure(size: float) -> float:
            if font_obj:
                return float(font_obj.text_length(text, fontsize=size))
            return float(pymupdf.get_text_length(text, fontname="helv", fontsize=size))

        avail_w = max(box.width - 1.0, 2.0)
        avail_h = max(box.height - 0.8, 2.0)
        tw = _measure(fs)

        if spec.auto_shrink:
            if tw > avail_w and tw > 0:
                fs = max(3.5, fs * (avail_w / tw))
                tw = _measure(fs)
            if fs > avail_h * 1.05:
                fs = max(3.5, avail_h * 0.95)
                tw = _measure(fs)

        align = (spec.align or "center").strip().lower()
        if align == "left":
            tx = box.x0 + 0.5
        elif align == "right":
            tx = box.x1 - tw - 0.5
        else:
            tx = box.x0 + (box.width - tw) / 2.0

        # Vertical baseline placement using real font ascender/descender
        asc = (font_obj.ascender if font_obj else 0.75) * fs
        desc = (font_obj.descender if font_obj else -0.20) * fs
        cap_h = asc * 0.88
        valign = (spec.valign or "middle").strip().lower()
        if valign == "top":
            ty = box.y0 + asc + 0.4
        elif valign == "bottom":
            ty = box.y1 + desc - 0.4
        else:
            ty = box.y0 + (box.height + cap_h) / 2.0

        if font_obj and font_path:
            # Unique sanitized PDF font name per font file
            fname = "F_" + re.sub(r"[^A-Za-z0-9]", "", Path(font_path).stem)[:14]
            target_page.insert_text(
                pymupdf.Point(tx, ty),
                text,
                fontsize=fs,
                fontname=fname,
                fontfile=font_path,
                color=draw_color,
            )
        else:
            target_page.insert_text(
                pymupdf.Point(tx, ty),
                text,
                fontsize=fs,
                fontname="helv",
                color=draw_color,
            )

    if rot == 0:
        _render_upright(page, rect)
    else:
        tmp_w, tmp_h = (rect.height, rect.width) if rot in (90, 270) else (rect.width, rect.height)
        tmp_doc = pymupdf.open()
        try:
            tp = tmp_doc.new_page(width=tmp_w, height=tmp_h)
            _render_upright(tp, pymupdf.Rect(0, 0, tmp_w, tmp_h))
            page.show_pdf_page(rect, tmp_doc, 0, rotate=rot, keep_proportion=False)
        finally:
            tmp_doc.close()


def render_vdp_row_to_doc(
    template_pdf_path: Path | str,
    page_index: int,
    fields: List[VdpFieldSpec],
    row: Dict[str, Any],
    row_index: int = 0,
    cached_auto_bgs: Optional[Dict[str, Tuple[float, float, float]]] = None,
) -> Tuple[pymupdf.Document, List[str]]:
    """
    Renders a single data row onto a clean upright 1-page vector copy of the template PDF.
    Returns `(clean_doc, warnings)`.
    """
    warnings: List[str] = []
    src_doc = pymupdf.open(str(template_pdf_path))
    try:
        if page_index < 0 or page_index >= len(src_doc):
            raise ValueError(f"Shablon sahifasi topilmadi: {page_index + 1}")
        src_page = src_doc[page_index]
        orig_w = float(src_page.rect.width)
        orig_h = float(src_page.rect.height)

        doc = pymupdf.open()
        if (src_page.rotation % 360) != 0:
            page = doc.new_page(width=orig_w, height=orig_h)
            page.show_pdf_page(page.rect, src_doc, page_index)
        else:
            doc.insert_pdf(src_doc, from_page=page_index, to_page=page_index)
            page = doc[0]
    finally:
        src_doc.close()

    # 1. Cover / redact existing content inside zones marked `cover_existing=True`
    cover_rects_and_colors: List[Tuple[pymupdf.Rect, Optional[Tuple[float, float, float]]]] = []
    for f in fields:
        rx0, ry0, rx1, ry1 = f.rect_mm
        rect_pt = pymupdf.Rect(
            mm_to_pt(min(rx0, rx1)),
            mm_to_pt(min(ry0, ry1)),
            mm_to_pt(max(rx0, rx1)),
            mm_to_pt(max(ry0, ry1)),
        )
        if not f.cover_existing or f.cover_mode == "transparent":
            continue
        if f.cover_mode == "white":
            fill_rgb = (1.0, 1.0, 1.0)
        elif f.cover_mode == "custom":
            fill_rgb = hex_to_rgb01(f.cover_color_hex)
        else:
            if cached_auto_bgs is not None and f.id in cached_auto_bgs:
                fill_rgb = cached_auto_bgs[f.id]
            else:
                fill_rgb = sample_zone_bg_rgb(page, rect_pt)
                if cached_auto_bgs is not None:
                    cached_auto_bgs[f.id] = fill_rgb

        page.add_redact_annot(rect_pt, fill=fill_rgb)
        cover_rects_and_colors.append((rect_pt, fill_rgb))

    if cover_rects_and_colors:
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
            graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
        )

    # 2. Render each field (100% vector text or 100% vector barcode)
    ocr_font = resolve_ocrb_font_path()
    for f in fields:
        rx0, ry0, rx1, ry1 = f.rect_mm
        rect_pt = pymupdf.Rect(
            mm_to_pt(min(rx0, rx1)),
            mm_to_pt(min(ry0, ry1)),
            mm_to_pt(max(rx0, rx1)),
            mm_to_pt(max(ry0, ry1)),
        )
        val = resolve_field_value(f, row, row_index=row_index)
        if not val:
            continue

        ft = (f.field_type or "text").strip().lower()
        if ft in SUPPORTED_BARCODE_TYPES:
            try:
                warn = draw_barcode_in_rect(
                    page=page,
                    rect=rect_pt,
                    field_type=ft,
                    value=val,
                    color_rgb=hex_to_rgb01(f.color_hex),
                    bwr_pt=f.bwr_pt,
                    show_text=f.show_barcode_text,
                    rotation=f.rotation,
                    ocr_font_path=ocr_font,
                )
                if warn:
                    warnings.append(f"{row_index + 1}-qator ({f.name}): {warn}")
            except Exception as exc:
                warnings.append(f"{row_index + 1}-qator ({f.name}): {exc}")
        else:
            _draw_text_in_rect(page, rect_pt, val, f)

    # Clean wrapper clipping masks & ensure CapHeight for CorelDRAW
    page.clean_contents()
    xrefs = page.get_contents()
    if xrefs:
        cleaned = strip_clip_paths_from_stream(page.read_contents())
        doc.update_stream(xrefs[0], cleaned)

    ensure_font_cap_height(doc)
    compact = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return pymupdf.open("pdf", compact), warnings
