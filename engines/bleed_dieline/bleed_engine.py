"""
Auto-Bleed, PDF /TrimBox, Spot-Color /Separation /CutContour, /Crease & Hangtag Hole Engine (2B).

Key Print-Shop Guarantees:
1. Center TrimBox artwork remains 100% untouched original vector (only the outer bleed margin
   strips are synthesized for `edge_clamp`/`mirror`, or 100% vector for `solid`).
2. Writes exact PDF `/MediaBox`, `/CropBox`, `/BleedBox`, and `/TrimBox` so `Varaq Montaji`
   (`engines/print_imp/imposition/preflight.py`) automatically recognizes finished trim + bleed.
3. Registers genuine PDF Spot ColorSpaces `/Separation /CutContour` (100% Magenta CMYK) and
   `/Separation /Crease` (100% Cyan CMYK) with overprint `/ExtGState (/OP true /op true /OPM 1)`
   compatible with Roland, Mimaki, Summa, Graphtec, Onyx, and CorelDRAW.
4. Produces BOTH the print-ready bled design PDF AND a separate clean vector `dieline.pdf`
   ready for 1-click handoff into `Varaq Montaji`.
"""

from __future__ import annotations

import io
import re
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf
from PIL import Image, ImageOps

from engines.design_extractor.extractor_engine import mm_to_pt, pt_to_mm
from engines.label_resizer.resizer_engine import (
    ensure_font_cap_height,
    strip_clip_paths_from_stream,
)

BEZIER_K = 0.5522847498


@dataclass
class BleedPageMeta:
    page_index: int
    media_w_mm: float
    media_h_mm: float
    trim_w_mm: float
    trim_h_mm: float
    existing_bleed_mm: float
    edge_color_hex: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "page_index": self.page_index,
            "media_w_mm": round(self.media_w_mm, 2),
            "media_h_mm": round(self.media_h_mm, 2),
            "trim_w_mm": round(self.trim_w_mm, 2),
            "trim_h_mm": round(self.trim_h_mm, 2),
            "existing_bleed_mm": round(self.existing_bleed_mm, 2),
            "edge_color_hex": self.edge_color_hex,
        }


@dataclass
class BleedDielineSpec:
    # Bleed settings
    bleed_mode: str = "edge_clamp"  # "edge_clamp" | "mirror" | "solid" | "none"
    bleed_top_mm: float = 2.0
    bleed_bottom_mm: float = 2.0
    bleed_left_mm: float = 2.0
    bleed_right_mm: float = 2.0
    solid_color_hex: str = "auto"  # "auto" or "#RRGGBB"

    # CutContour settings
    cut_enabled: bool = True
    cut_spot_name: str = "CutContour"  # "CutContour" | "PerfCutContour" | "KissCut"
    cut_shape: str = "rect"  # "rect" | "circle" | "pill"
    corner_radius_mm: float = 0.0
    cut_inset_mm: float = 0.0
    cut_stroke_pt: float = 0.25
    include_cutcontour_on_design: bool = True
    export_separate_dieline: bool = True

    # Hangtag punch hole settings
    hole_enabled: bool = False
    hole_diameter_mm: float = 4.0
    hole_position: str = "top-center"  # "top-center"|"top-left"|"top-right"|"left-center"|"custom"
    hole_offset_mm: float = 7.0
    hole_custom_x_mm: Optional[float] = None
    hole_custom_y_mm: Optional[float] = None

    # Crease / Bigovka fold line settings
    crease_enabled: bool = False
    crease_axis: str = "horizontal"  # "horizontal" | "vertical"
    crease_position_mm: Optional[float] = None  # None -> exact center of trim box


def _hex_to_rgb01(hex_str: str) -> Tuple[float, float, float]:
    s = (hex_str or "#FFFFFF").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return (1.0, 1.0, 1.0)
    try:
        return (
            int(s[0:2], 16) / 255.0,
            int(s[2:4], 16) / 255.0,
            int(s[4:6], 16) / 255.0,
        )
    except ValueError:
        return (1.0, 1.0, 1.0)


def _rgb01_to_hex(rgb: Tuple[float, float, float]) -> str:
    r = max(0, min(255, round(rgb[0] * 255)))
    g = max(0, min(255, round(rgb[1] * 255)))
    b = max(0, min(255, round(rgb[2] * 255)))
    return f"#{r:02X}{g:02X}{b:02X}"


def _sample_page_edge_rgb(page: pymupdf.Page) -> Tuple[float, float, float]:
    """Samples median RGB along the outer 1-pixel perimeter of `page`."""
    try:
        pix = page.get_pixmap(matrix=pymupdf.Matrix(1.0, 1.0), alpha=False)
        w, h = pix.width, pix.height
        if w < 3 or h < 3:
            return (1.0, 1.0, 1.0)
        rs: List[int] = []
        gs: List[int] = []
        bs: List[int] = []
        sx = max(1, w // 24)
        sy = max(1, h // 24)
        for x in range(0, w, sx):
            for y in (0, h - 1):
                p = pix.pixel(x, y)
                rs.append(p[0])
                gs.append(p[1])
                bs.append(p[2])
        for y in range(0, h, sy):
            for x in (0, w - 1):
                p = pix.pixel(x, y)
                rs.append(p[0])
                gs.append(p[1])
                bs.append(p[2])
        return (
            statistics.median(rs) / 255.0,
            statistics.median(gs) / 255.0,
            statistics.median(bs) / 255.0,
        )
    except Exception:
        return (1.0, 1.0, 1.0)


def inspect_page_for_bleed(page: pymupdf.Page, page_index: int = 0) -> BleedPageMeta:
    mb = page.rect
    tb = page.trimbox
    media_w = pt_to_mm(mb.width)
    media_h = pt_to_mm(mb.height)

    if tb and not tb.is_empty and (abs(tb.width - mb.width) > 0.5 or abs(tb.height - mb.height) > 0.5):
        trim_w = pt_to_mm(tb.width)
        trim_h = pt_to_mm(tb.height)
        existing_bleed = max(0.0, min((media_w - trim_w) / 2.0, (media_h - trim_h) / 2.0))
    else:
        trim_w = media_w
        trim_h = media_h
        existing_bleed = 0.0

    edge_hex = _rgb01_to_hex(_sample_page_edge_rgb(page))
    return BleedPageMeta(
        page_index=page_index,
        media_w_mm=media_w,
        media_h_mm=media_h,
        trim_w_mm=trim_w,
        trim_h_mm=trim_h,
        existing_bleed_mm=existing_bleed,
        edge_color_hex=edge_hex,
    )


def _sanitize_pdf_name(name: str, fallback: str = "CutContour") -> str:
    clean = re.sub(r"[^A-Za-z0-9_\-]+", "", (name or "").strip())
    return clean or fallback


def _set_resource_subdict(
    doc: pymupdf.Document,
    page_xref: int,
    subkey: str,
    add_entries: Dict[str, str],
) -> None:
    """Safely updates `Resources/<subkey>` whether `/Resources` is inline or an indirect xref."""
    rt, rval = doc.xref_get_key(page_xref, "Resources")
    if rt == "xref" and rval:
        res_owner = int(rval.split()[0])
        key_path = subkey
    else:
        res_owner = page_xref
        key_path = f"Resources/{subkey}"

    entries: Dict[str, str] = {}
    try:
        pt, pval = doc.xref_get_key(res_owner, key_path)
        if pt == "xref" and pval:
            pval = doc.xref_object(int(pval.split()[0]))
            pt = "dict"
        if pt == "dict" and pval:
            for match in re.finditer(r"(/[A-Za-z0-9_.\-+]+)\s+(\d+\s+0\s+R)", pval):
                entries[match.group(1)] = match.group(2)
    except Exception:
        pass

    entries.update(add_entries)
    merged = "<<" + " ".join(f"{ek} {ev}" for ek, ev in entries.items()) + ">>"
    doc.xref_set_key(res_owner, key_path, merged)


def _register_spot_colorspace(
    doc: pymupdf.Document,
    page_xref: int,
    res_key: str,
    spot_name: str,
    cmyk_c1: Tuple[float, float, float, float],
) -> None:
    """Registers a genuine PDF `/Separation /<spot_name> /DeviceCMYK <func>` ColorSpace."""
    c, m, y, k = cmyk_c1
    fn_xref = doc.get_new_xref()
    doc.update_object(
        fn_xref,
        f"<< /FunctionType 2 /Domain [0 1] /C0 [0 0 0 0] /C1 [{c:g} {m:g} {y:g} {k:g}] /N 1 >>",
    )
    cs_xref = doc.get_new_xref()
    doc.update_object(
        cs_xref,
        f"[ /Separation /{_sanitize_pdf_name(spot_name)} /DeviceCMYK {fn_xref} 0 R ]",
    )
    _set_resource_subdict(doc, page_xref, "ColorSpace", {res_key: f"{cs_xref} 0 R"})


def _register_overprint_gs(doc: pymupdf.Document, page_xref: int, res_key: str = "/GS_CUTOP") -> None:
    gs_xref = doc.get_new_xref()
    doc.update_object(gs_xref, "<< /Type /ExtGState /OP true /op true /OPM 1 >>")
    _set_resource_subdict(doc, page_xref, "ExtGState", {res_key: f"{gs_xref} 0 R"})


def _pdf_rounded_rect_path(x0: float, y0: float, x1: float, y1: float, r: float) -> str:
    w = x1 - x0
    h = y1 - y0
    rad = max(0.0, min(r, w / 2.0, h / 2.0))
    if rad <= 0.05:
        return f"{x0:.4f} {y0:.4f} {w:.4f} {h:.4f} re"
    k = rad * BEZIER_K
    return "\n".join([
        f"{x0 + rad:.4f} {y0:.4f} m",
        f"{x1 - rad:.4f} {y0:.4f} l",
        f"{x1 - rad + k:.4f} {y0:.4f} {x1:.4f} {y0 + rad - k:.4f} {x1:.4f} {y0 + rad:.4f} c",
        f"{x1:.4f} {y1 - rad:.4f} l",
        f"{x1:.4f} {y1 - rad + k:.4f} {x1 - rad + k:.4f} {y1:.4f} {x1 - rad:.4f} {y1:.4f} c",
        f"{x0 + rad:.4f} {y1:.4f} l",
        f"{x0 + rad - k:.4f} {y1:.4f} {x0:.4f} {y1 - rad + k:.4f} {x0:.4f} {y1 - rad:.4f} c",
        f"{x0:.4f} {y0 + rad:.4f} l",
        f"{x0:.4f} {y0 + rad - k:.4f} {x0 + rad - k:.4f} {y0:.4f} {x0 + rad:.4f} {y0:.4f} c",
        "h",
    ])


def _pdf_ellipse_path(cx: float, cy: float, rx: float, ry: float) -> str:
    kx = rx * BEZIER_K
    ky = ry * BEZIER_K
    return "\n".join([
        f"{cx + rx:.4f} {cy:.4f} m",
        f"{cx + rx:.4f} {cy + ky:.4f} {cx + kx:.4f} {cy + ry:.4f} {cx:.4f} {cy + ry:.4f} c",
        f"{cx - kx:.4f} {cy + ry:.4f} {cx - rx:.4f} {cy + ky:.4f} {cx - rx:.4f} {cy:.4f} c",
        f"{cx - rx:.4f} {cy - ky:.4f} {cx - kx:.4f} {cy - ry:.4f} {cx:.4f} {cy - ry:.4f} c",
        f"{cx + kx:.4f} {cy - ry:.4f} {cx + rx:.4f} {cy - ky:.4f} {cx + rx:.4f} {cy:.4f} c",
        "h",
    ])


def _build_dieline_stream_cmds(
    trim_x0_pdf: float,
    trim_y0_pdf: float,
    trim_w_pt: float,
    trim_h_pt: float,
    spec: BleedDielineSpec,
) -> Tuple[str, bool, bool]:
    """
    Returns `(pdf_stream_cmds, used_cut_spot, used_crease_spot)` in bottom-up PDF user space.
    """
    cmds: List[str] = []
    used_cut = False
    used_crease = False

    inset = max(0.0, mm_to_pt(float(spec.cut_inset_mm or 0.0)))
    cx0 = trim_x0_pdf + inset
    cy0 = trim_y0_pdf + inset
    cx1 = trim_x0_pdf + trim_w_pt - inset
    cy1 = trim_y0_pdf + trim_h_pt - inset
    cw = max(1.0, cx1 - cx0)
    ch = max(1.0, cy1 - cy0)
    stroke_w = max(0.1, float(spec.cut_stroke_pt or 0.25))

    cut_paths: List[str] = []
    if spec.cut_enabled:
        shape = (spec.cut_shape or "rect").strip().lower()
        if shape == "circle":
            cut_paths.append(_pdf_ellipse_path(cx0 + cw / 2.0, cy0 + ch / 2.0, cw / 2.0, ch / 2.0))
        elif shape == "pill":
            cut_paths.append(_pdf_rounded_rect_path(cx0, cy0, cx1, cy1, min(cw, ch) / 2.0))
        else:
            rad = mm_to_pt(max(0.0, float(spec.corner_radius_mm or 0.0)))
            cut_paths.append(_pdf_rounded_rect_path(cx0, cy0, cx1, cy1, rad))

    if spec.hole_enabled and float(spec.hole_diameter_mm or 0.0) > 0.4:
        r_hole = mm_to_pt(float(spec.hole_diameter_mm)) / 2.0
        off = mm_to_pt(max(0.5, float(spec.hole_offset_mm or 7.0)))
        pos = (spec.hole_position or "top-center").strip().lower()
        # Remember PDF Y is bottom-up: top of trim is trim_y0_pdf + trim_h_pt
        if pos == "top-left":
            hx, hy = trim_x0_pdf + off, trim_y0_pdf + trim_h_pt - off
        elif pos == "top-right":
            hx, hy = trim_x0_pdf + trim_w_pt - off, trim_y0_pdf + trim_h_pt - off
        elif pos == "left-center":
            hx, hy = trim_x0_pdf + off, trim_y0_pdf + trim_h_pt / 2.0
        elif pos == "custom" and spec.hole_custom_x_mm is not None and spec.hole_custom_y_mm is not None:
            hx = trim_x0_pdf + mm_to_pt(float(spec.hole_custom_x_mm))
            hy = trim_y0_pdf + trim_h_pt - mm_to_pt(float(spec.hole_custom_y_mm))
        else:
            hx, hy = trim_x0_pdf + trim_w_pt / 2.0, trim_y0_pdf + trim_h_pt - off
        cut_paths.append(_pdf_ellipse_path(hx, hy, r_hole, r_hole))

    if cut_paths:
        used_cut = True
        joined = "\n".join(cut_paths)
        cmds.append(f"q\n/GS_CUTOP gs\n/CS_CUT CS 1 SCN\n{stroke_w:.4f} w\n[] 0 d\n{joined}\nS\nQ\n")

    if spec.crease_enabled:
        used_crease = True
        axis = (spec.crease_axis or "horizontal").strip().lower()
        if axis == "vertical":
            pos_pt = (
                mm_to_pt(float(spec.crease_position_mm))
                if spec.crease_position_mm is not None
                else trim_w_pt / 2.0
            )
            lx = trim_x0_pdf + max(0.5, min(trim_w_pt - 0.5, pos_pt))
            line_cmd = f"{lx:.4f} {trim_y0_pdf:.4f} m {lx:.4f} {trim_y0_pdf + trim_h_pt:.4f} l"
        else:
            pos_pt = (
                mm_to_pt(float(spec.crease_position_mm))
                if spec.crease_position_mm is not None
                else trim_h_pt / 2.0
            )
            ly = trim_y0_pdf + trim_h_pt - max(0.5, min(trim_h_pt - 0.5, pos_pt))
            line_cmd = f"{trim_x0_pdf:.4f} {ly:.4f} m {trim_x0_pdf + trim_w_pt:.4f} {ly:.4f} l"
        cmds.append(f"q\n/GS_CUTOP gs\n/CS_CREASE CS 1 SCN\n{stroke_w:.4f} w\n[4.0 3.0] 0 d\n{line_cmd}\nS\nQ\n")

    return "".join(cmds), used_cut, used_crease


def _insert_raster_bleed_strips(
    out_page: pymupdf.Page,
    src_page: pymupdf.Page,
    bl_pt: float,
    bt_pt: float,
    br_pt: float,
    bb_pt: float,
    mode: str,  # "edge_clamp" | "mirror"
    dpi: int = 300,
) -> None:
    """
    Synthesizes 300 DPI edge-clamped or mirrored bleed pixels and inserts ONLY the 4 outer
    bleed strips around `trim_rect` (with 0.35 pt inward overlap), leaving the center artwork
    region 100% pure untouched vector with zero raster image behind it!
    """
    zoom = dpi / 72.0
    pix = src_page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    src_img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    sw, sh = src_img.size

    bl_px = max(0, round(bl_pt * zoom))
    bt_px = max(0, round(bt_pt * zoom))
    br_px = max(0, round(br_pt * zoom))
    bb_px = max(0, round(bb_pt * zoom))

    full_w_px = sw + bl_px + br_px
    full_h_px = sh + bt_px + bb_px
    canvas = Image.new("RGB", (full_w_px, full_h_px), (255, 255, 255))
    canvas.paste(src_img, (bl_px, bt_px))

    if mode == "mirror":
        if bt_px > 0:
            take = min(bt_px, sh)
            strip = ImageOps.flip(src_img.crop((0, 0, sw, take)))
            if take < bt_px:
                strip = strip.resize((sw, bt_px), Image.Resampling.BILINEAR)
            canvas.paste(strip, (bl_px, 0))
        if bb_px > 0:
            take = min(bb_px, sh)
            strip = ImageOps.flip(src_img.crop((0, sh - take, sw, sh)))
            if take < bb_px:
                strip = strip.resize((sw, bb_px), Image.Resampling.BILINEAR)
            canvas.paste(strip, (bl_px, bt_px + sh))
        # Now mirror left & right using full-height vertical slice (automatically fills corners!)
        if bl_px > 0:
            take = min(bl_px, sw)
            strip = ImageOps.mirror(canvas.crop((bl_px, 0, bl_px + take, full_h_px)))
            if take < bl_px:
                strip = strip.resize((bl_px, full_h_px), Image.Resampling.BILINEAR)
            canvas.paste(strip, (0, 0))
        if br_px > 0:
            take = min(br_px, sw)
            strip = ImageOps.mirror(canvas.crop((bl_px + sw - take, 0, bl_px + sw, full_h_px)))
            if take < br_px:
                strip = strip.resize((br_px, full_h_px), Image.Resampling.BILINEAR)
            canvas.paste(strip, (bl_px + sw, 0))
    else:
        # edge_clamp: stretch outermost 1-pixel edge cleanly (never mirrors edge text backwards!)
        if bt_px > 0:
            top_row = src_img.crop((0, 0, sw, 1)).resize((sw, bt_px), Image.Resampling.NEAREST)
            canvas.paste(top_row, (bl_px, 0))
        if bb_px > 0:
            bot_row = src_img.crop((0, sh - 1, sw, sh)).resize((sw, bb_px), Image.Resampling.NEAREST)
            canvas.paste(bot_row, (bl_px, bt_px + sh))
        if bl_px > 0:
            left_col = canvas.crop((bl_px, 0, bl_px + 1, full_h_px)).resize((bl_px, full_h_px), Image.Resampling.NEAREST)
            canvas.paste(left_col, (0, 0))
        if br_px > 0:
            right_col = canvas.crop((bl_px + sw - 1, 0, bl_px + sw, full_h_px)).resize((br_px, full_h_px), Image.Resampling.NEAREST)
            canvas.paste(right_col, (bl_px + sw, 0))

    full_w_pt = out_page.rect.width
    full_h_pt = out_page.rect.height
    ov = 0.35  # 0.35 pt overlap behind trim edge prevents hairline anti-alias seam

    def _put_strip(crop_box: Tuple[int, int, int, int], pdf_rect: pymupdf.Rect) -> None:
        if crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]:
            return
        im = canvas.crop(crop_box)
        buf = io.BytesIO()
        im.save(buf, format="PNG", compress_level=6)
        out_page.insert_image(pdf_rect, stream=buf.getvalue(), keep_proportion=False, overlay=False)

    # Top full-width strip
    if bt_px > 0:
        _put_strip((0, 0, full_w_px, min(full_h_px, bt_px + 2)), pymupdf.Rect(0, 0, full_w_pt, bt_pt + ov))
    # Bottom full-width strip
    if bb_px > 0:
        _put_strip(
            (0, max(0, bt_px + sh - 2), full_w_px, full_h_px),
            pymupdf.Rect(0, full_h_pt - bb_pt - ov, full_w_pt, full_h_pt),
        )
    # Left middle strip
    if bl_px > 0:
        _put_strip(
            (0, bt_px, min(full_w_px, bl_px + 2), bt_px + sh),
            pymupdf.Rect(0, bt_pt, bl_pt + ov, full_h_pt - bb_pt),
        )
    # Right middle strip
    if br_px > 0:
        _put_strip(
            (max(0, bl_px + sw - 2), bt_px, full_w_px, bt_px + sh),
            pymupdf.Rect(full_w_pt - br_pt - ov, bt_pt, full_w_pt, full_h_pt - bb_pt),
        )


def build_bleed_and_dieline_docs(
    pdf_path: Path | str,
    page_index: int = 0,
    spec: Optional[BleedDielineSpec] = None,
) -> Tuple[pymupdf.Document, Optional[pymupdf.Document], Dict[str, Any]]:
    """
    Builds:
      1. `design_doc`: 1-page print-ready PDF with requested Auto-Bleed, exact `/TrimBox` &
         `/BleedBox`, and optional `/Separation /CutContour` + `/Crease` spot overlay.
      2. `dieline_doc`: Separate 1-page 100% vector Dieline PDF (same MediaBox & TrimBox)
         when `spec.export_separate_dieline=True` and any cut/hole/crease is enabled.
      3. `geom_info`: exact mm geometry summary.
    """
    s = spec or BleedDielineSpec()
    src_doc = pymupdf.open(str(pdf_path))
    try:
        if page_index < 0 or page_index >= len(src_doc):
            raise ValueError(f"Sahifa topilmadi: {page_index + 1}")
        src_page = src_doc[page_index]
        trim_w_pt = float(src_page.rect.width)
        trim_h_pt = float(src_page.rect.height)
        trim_w_mm = pt_to_mm(trim_w_pt)
        trim_h_mm = pt_to_mm(trim_h_pt)

        bmode = (s.bleed_mode or "edge_clamp").strip().lower()
        if bmode == "none":
            bl_mm = bt_mm = br_mm = bb_mm = 0.0
        else:
            bl_mm = max(0.0, min(50.0, float(s.bleed_left_mm or 0.0)))
            bt_mm = max(0.0, min(50.0, float(s.bleed_top_mm or 0.0)))
            br_mm = max(0.0, min(50.0, float(s.bleed_right_mm or 0.0)))
            bb_mm = max(0.0, min(50.0, float(s.bleed_bottom_mm or 0.0)))

        bl_pt, bt_pt, br_pt, bb_pt = mm_to_pt(bl_mm), mm_to_pt(bt_mm), mm_to_pt(br_mm), mm_to_pt(bb_mm)
        full_w_pt = bl_pt + trim_w_pt + br_pt
        full_h_pt = bt_pt + trim_h_pt + bb_pt

        # Top-down trim rect (for PyMuPDF show_pdf_page & set_trimbox)
        trim_rect_td = pymupdf.Rect(bl_pt, bt_pt, bl_pt + trim_w_pt, bt_pt + trim_h_pt)
        full_rect = pymupdf.Rect(0.0, 0.0, full_w_pt, full_h_pt)

        # Normalize source page to upright 1-page vector doc
        norm_src = pymupdf.open()
        if (src_page.rotation % 360) != 0:
            np = norm_src.new_page(width=trim_w_pt, height=trim_h_pt)
            np.show_pdf_page(np.rect, src_doc, page_index)
        else:
            norm_src.insert_pdf(src_doc, from_page=page_index, to_page=page_index)

        # Pre-compute dieline spot stream (in bottom-up PDF user space: trim_y0 = bb_pt)
        dieline_cmds, used_cut, used_crease = _build_dieline_stream_cmds(
            trim_x0_pdf=bl_pt,
            trim_y0_pdf=bb_pt,
            trim_w_pt=trim_w_pt,
            trim_h_pt=trim_h_pt,
            spec=s,
        )

        # 1. Build Design + Bleed PDF
        design_doc = pymupdf.open()
        try:
            dpage = design_doc.new_page(width=full_w_pt, height=full_h_pt)

            # Place center artwork 100% vector
            dpage.show_pdf_page(trim_rect_td, norm_src, 0, keep_proportion=False)

            # Clean wrapper clip from show_pdf_page
            dpage.clean_contents()
            dxrefs = dpage.get_contents()
            if dxrefs:
                cleaned = strip_clip_paths_from_stream(dpage.read_contents())
                design_doc.update_stream(dxrefs[0], cleaned)

            # Add bleed layer strictly UNDERNEATH vector center
            has_any_bleed = (bl_pt > 0.05 or bt_pt > 0.05 or br_pt > 0.05 or bb_pt > 0.05)
            if has_any_bleed and bmode == "solid":
                edge_rgb = (
                    _sample_page_edge_rgb(norm_src[0])
                    if (not s.solid_color_hex or s.solid_color_hex.lower() == "auto")
                    else _hex_to_rgb01(s.solid_color_hex)
                )
                bg_cmd = f"q\n{edge_rgb[0]:.4f} {edge_rgb[1]:.4f} {edge_rgb[2]:.4f} rg\n0 0 {full_w_pt:.4f} {full_h_pt:.4f} re f\nQ\n".encode("latin1")
                dxrefs = dpage.get_contents()
                if dxrefs:
                    design_doc.update_stream(dxrefs[0], bg_cmd + dpage.read_contents())
            elif has_any_bleed and bmode in ("edge_clamp", "mirror"):
                _insert_raster_bleed_strips(
                    dpage,
                    norm_src[0],
                    bl_pt=bl_pt,
                    bt_pt=bt_pt,
                    br_pt=br_pt,
                    bb_pt=bb_pt,
                    mode=bmode,
                    dpi=300,
                )

            # Optional CutContour / Crease spot overlay on design PDF
            if s.include_cutcontour_on_design and dieline_cmds:
                dpage.clean_contents()
                dxrefs = dpage.get_contents()
                if dxrefs:
                    design_doc.update_stream(dxrefs[0], dpage.read_contents() + b"\n" + dieline_cmds.encode("latin1"))
                _register_overprint_gs(design_doc, dpage.xref, "/GS_CUTOP")
                if used_cut:
                    _register_spot_colorspace(design_doc, dpage.xref, "/CS_CUT", s.cut_spot_name, (0.0, 1.0, 0.0, 0.0))
                if used_crease:
                    _register_spot_colorspace(design_doc, dpage.xref, "/CS_CREASE", "Crease", (1.0, 0.0, 0.0, 0.0))

            dpage.set_mediabox(full_rect)
            mb = dpage.mediabox
            dpage.set_cropbox(mb)
            try:
                dpage.set_bleedbox(mb)
                dpage.set_trimbox(trim_rect_td & mb)
            except Exception:
                pass
            ensure_font_cap_height(design_doc)
            design_bytes = design_doc.tobytes(garbage=3, deflate=True)
        finally:
            design_doc.close()
            norm_src.close()

        clean_design_doc = pymupdf.open("pdf", design_bytes)

        # 2. Build Separate Dieline-Only PDF (if requested & any cut/hole/crease exists)
        clean_dieline_doc: Optional[pymupdf.Document] = None
        if s.export_separate_dieline and dieline_cmds:
            dl_doc = pymupdf.open()
            try:
                dl_page = dl_doc.new_page(width=full_w_pt, height=full_h_pt)
                # Write pure spot vector stream directly
                stream_xref = dl_doc.get_new_xref()
                dl_doc.update_object(stream_xref, "<< >>")
                dl_doc.update_stream(stream_xref, dieline_cmds.encode("latin1"))
                dl_doc.xref_set_key(dl_page.xref, "Contents", f"{stream_xref} 0 R")

                _register_overprint_gs(dl_doc, dl_page.xref, "/GS_CUTOP")
                if used_cut:
                    _register_spot_colorspace(dl_doc, dl_page.xref, "/CS_CUT", s.cut_spot_name, (0.0, 1.0, 0.0, 0.0))
                if used_crease:
                    _register_spot_colorspace(dl_doc, dl_page.xref, "/CS_CREASE", "Crease", (1.0, 0.0, 0.0, 0.0))

                dl_page.set_mediabox(full_rect)
                dl_mb = dl_page.mediabox
                dl_page.set_cropbox(dl_mb)
                try:
                    dl_page.set_bleedbox(dl_mb)
                    dl_page.set_trimbox(trim_rect_td & dl_mb)
                except Exception:
                    pass
                dl_bytes = dl_doc.tobytes(garbage=3, deflate=True)
            finally:
                dl_doc.close()
            clean_dieline_doc = pymupdf.open("pdf", dl_bytes)

        geom_info = {
            "trim_w_mm": round(trim_w_mm, 2),
            "trim_h_mm": round(trim_h_mm, 2),
            "full_w_mm": round(pt_to_mm(full_w_pt), 2),
            "full_h_mm": round(pt_to_mm(full_h_pt), 2),
            "bleed_mm": {
                "top": round(bt_mm, 2),
                "bottom": round(bb_mm, 2),
                "left": round(bl_mm, 2),
                "right": round(br_mm, 2),
            },
            "bleed_mode": bmode,
            "has_cutcontour": used_cut,
            "has_crease": used_crease,
            "cut_spot_name": _sanitize_pdf_name(s.cut_spot_name) if used_cut else None,
        }
        return clean_design_doc, clean_dieline_doc, geom_info
    finally:
        src_doc.close()
