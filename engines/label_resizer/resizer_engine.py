"""
Vector PDF Label Frame Resizer & Sewing Allowance Engine.

Resizes a PDF label's outer frame / page dimensions (e.g., 30x120 mm -> 30x130 mm)
using a 9-point CorelDRAW / Photoshop anchor model WITHOUT scaling inner artwork:
- Inner text, logos, barcodes, and vector graphics stay 1:1 exact original scale.
- Surgically removes the old outer border rectangle and redraws the new border at the
  exact target dimensions (preserving original CMYK/Spot/RGB/Gray color & line width).
- Optionally extends a full-page colored background fill to cover the new frame.
- Optionally draws vector stitch / fold guide marks (`dashed` or `ticks`) along expanded
  sewing-allowance edges.
- Zero `re W n` clipping masks so CorelDRAW and Val Montaji (label_imp) read exact clean
  geometry without ghost borders.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf

from engines.design_extractor.extractor_engine import (
    MM_PER_PT,
    PT_PER_MM,
    _STREAM_TOKEN_RE,
    _color_tuple_to_hex,
    _get_xobject_map,
    _inline_form_xobjects,
    _is_closed_box_like_drawing,
    _is_num,
    _is_white_or_none,
    _prune_empty_graphics_states,
    _rect_nearly_equal,
    mm_to_pt,
    pt_to_mm,
)

# 9-point anchor reference factors (fx, fy) in top-down visual coordinates.
# CorelDRAW / Photoshop standard: the selected anchor point is where the original
# content stays pinned; extra space expands away from it.
#   pad_left   = dw * fx
#   pad_right  = dw * (1 - fx)
#   pad_top    = dh * fy
#   pad_bottom = dh * (1 - fy)
ANCHOR_FACTORS: Dict[str, Tuple[float, float]] = {
    "top-left": (0.0, 0.0),
    "top-center": (0.5, 0.0),
    "top-right": (1.0, 0.0),
    "middle-left": (0.0, 0.5),
    "center": (0.5, 0.5),
    "middle-right": (1.0, 0.5),
    "bottom-left": (0.0, 1.0),
    "bottom-center": (0.5, 1.0),
    "bottom-right": (1.0, 1.0),
}

MIN_PAGE_MM = 5.0
MAX_PAGE_MM = 2000.0


@dataclass
class PageResizeMeta:
    page_index: int
    width_mm: float
    height_mm: float
    has_outer_border: bool
    border_color_raw: Optional[Tuple[float, ...]]
    border_color_hex: Optional[str]
    border_width_mm: float
    has_background_fill: bool
    background_fill_raw: Optional[Tuple[float, ...]]
    background_fill_hex: Optional[str]
    content_bbox_mm: Optional[Tuple[float, float, float, float]]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "page_index": self.page_index,
            "width_mm": round(self.width_mm, 2),
            "height_mm": round(self.height_mm, 2),
            "has_outer_border": self.has_outer_border,
            "border_color_hex": self.border_color_hex,
            "border_width_mm": round(self.border_width_mm, 3),
            "has_background_fill": self.has_background_fill,
            "background_fill_hex": self.background_fill_hex,
            "content_bbox_mm": (
                [round(v, 2) for v in self.content_bbox_mm]
                if self.content_bbox_mm is not None
                else None
            ),
        }


@dataclass
class ResizeSpec:
    mode: str = "exact"  # "exact" | "delta"
    target_w_mm: Optional[float] = None
    target_h_mm: Optional[float] = None
    delta_w_mm: float = 0.0
    delta_h_mm: float = 0.0
    anchor: str = "bottom-center"
    border_mode: str = "auto"  # "auto" | "always" | "none"
    border_width_mm: Optional[float] = None  # None -> preserve detected width or 0.2mm
    extend_background: bool = True
    stitch_mark_enabled: bool = False
    stitch_mark_style: str = "dashed"  # "dashed" | "ticks"


@dataclass
class ResizeGeometry:
    orig_w_mm: float
    orig_h_mm: float
    new_w_mm: float
    new_h_mm: float
    dw_mm: float
    dh_mm: float
    pad_left_mm: float
    pad_right_mm: float
    pad_top_mm: float
    pad_bottom_mm: float
    anchor: str


def normalize_anchor(anchor: Optional[str]) -> str:
    key = (anchor or "bottom-center").strip().lower().replace("_", "-")
    if key in ANCHOR_FACTORS:
        return key
    return "bottom-center"


def compute_resize_geometry(
    orig_w_mm: float,
    orig_h_mm: float,
    spec: ResizeSpec,
) -> ResizeGeometry:
    """Computes target dimensions and per-side padding/trim in mm."""
    anchor = normalize_anchor(spec.anchor)
    fx, fy = ANCHOR_FACTORS[anchor]

    mode = (spec.mode or "exact").strip().lower()
    if mode == "delta":
        new_w_mm = orig_w_mm + float(spec.delta_w_mm or 0.0)
        new_h_mm = orig_h_mm + float(spec.delta_h_mm or 0.0)
    else:
        new_w_mm = float(spec.target_w_mm) if (spec.target_w_mm is not None and spec.target_w_mm > 0) else orig_w_mm
        new_h_mm = float(spec.target_h_mm) if (spec.target_h_mm is not None and spec.target_h_mm > 0) else orig_h_mm

    if new_w_mm < MIN_PAGE_MM or new_h_mm < MIN_PAGE_MM:
        raise ValueError(
            f"Yangi o'lcham juda kichik ({new_w_mm:.2f}×{new_h_mm:.2f} mm). "
            f"Minimum {MIN_PAGE_MM:g} mm bo'lishi kerak."
        )
    if new_w_mm > MAX_PAGE_MM or new_h_mm > MAX_PAGE_MM:
        raise ValueError(
            f"Yangi o'lcham juda katta ({new_w_mm:.2f}×{new_h_mm:.2f} mm). "
            f"Maksimum {MAX_PAGE_MM:g} mm bo'lishi kerak."
        )

    dw_mm = new_w_mm - orig_w_mm
    dh_mm = new_h_mm - orig_h_mm

    pad_left_mm = dw_mm * fx
    pad_right_mm = dw_mm * (1.0 - fx)
    pad_top_mm = dh_mm * fy
    pad_bottom_mm = dh_mm * (1.0 - fy)

    return ResizeGeometry(
        orig_w_mm=orig_w_mm,
        orig_h_mm=orig_h_mm,
        new_w_mm=new_w_mm,
        new_h_mm=new_h_mm,
        dw_mm=dw_mm,
        dh_mm=dh_mm,
        pad_left_mm=pad_left_mm,
        pad_right_mm=pad_right_mm,
        pad_top_mm=pad_top_mm,
        pad_bottom_mm=pad_bottom_mm,
        anchor=anchor,
    )


def _is_dark_color_tuple(color: Optional[Tuple[float, ...]]) -> bool:
    if not color:
        return False
    if len(color) == 1:
        return color[0] < 0.4
    if len(color) == 3:
        lum = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
        return lum < 0.4
    if len(color) == 4:
        c, m, y, k = color
        r = (1.0 - c) * (1.0 - k)
        g = (1.0 - m) * (1.0 - k)
        b = (1.0 - y) * (1.0 - k)
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        return lum < 0.4
    return False


def _color_cmd_is_white(cmd: Optional[str]) -> bool:
    if not cmd:
        return False
    parts = cmd.strip().split()
    if not parts:
        return False
    op = parts[-1]
    nums: List[float] = []
    for p in parts[:-1]:
        if _is_num(p):
            nums.append(float(p))
    if op in ("g", "G") and len(nums) == 1:
        return nums[0] >= 0.97
    if op in ("rg", "RG") and len(nums) == 3:
        return all(v >= 0.97 for v in nums)
    if op in ("k", "K") and len(nums) == 4:
        return all(v <= 0.03 for v in nums)
    return False


def _color_tuple_to_pdf_cmd(color: Optional[Tuple[float, ...]], stroke: bool) -> str:
    if not color:
        return "0 G" if stroke else "1 g"
    if len(color) == 1:
        op = "G" if stroke else "g"
        return f"{color[0]:.4f} {op}"
    if len(color) == 3:
        op = "RG" if stroke else "rg"
        return f"{color[0]:.4f} {color[1]:.4f} {color[2]:.4f} {op}"
    if len(color) == 4:
        op = "K" if stroke else "k"
        return f"{color[0]:.4f} {color[1]:.4f} {color[2]:.4f} {color[3]:.4f} {op}"
    return "0 G" if stroke else "1 g"


def inspect_page_for_resize(page: pymupdf.Page, page_index: int = 0) -> PageResizeMeta:
    """
    Inspects a single PDF page in visual coordinates to detect:
    - Exact page width & height in mm
    - Outer border rectangle (presence, stroke color, stroke width)
    - Full-page solid colored background fill
    - Interior content bounding box (vectors + texts + images) for shrink/overflow warnings
    """
    page_rect = page.rect
    w_mm = pt_to_mm(page_rect.width)
    h_mm = pt_to_mm(page_rect.height)
    border_tol_pt = 2.8

    has_outer_border = False
    border_color_raw: Optional[Tuple[float, ...]] = None
    border_width_pt: float = mm_to_pt(0.2)

    has_background_fill = False
    background_fill_raw: Optional[Tuple[float, ...]] = None
    best_bg_area = 0.0

    content_rect: Optional[pymupdf.Rect] = None
    raw_drawings = page.get_drawings()

    for d in raw_drawings:
        r_raw = d.get("rect")
        if r_raw is None or r_raw.is_empty:
            continue
        r = pymupdf.Rect(r_raw)
        if not page_rect.intersects(r):
            continue

        fill = d.get("fill")
        stroke = d.get("color")
        is_box = _is_closed_box_like_drawing(d, tol_pt=2.5)
        is_outer_box = is_box and _rect_nearly_equal(r, page_rect, tol_pt=border_tol_pt)

        # Also catch full-page background fills that slightly exceed page_rect (e.g. bleed boxes)
        covers_page = (
            r.x0 <= page_rect.x0 + border_tol_pt
            and r.y0 <= page_rect.y0 + border_tol_pt
            and r.x1 >= page_rect.x1 - border_tol_pt
            and r.y1 >= page_rect.y1 - border_tol_pt
        )

        if is_outer_box and stroke is not None:
            has_outer_border = True
            border_color_raw = tuple(stroke)
            sw = d.get("width")
            if sw is not None and sw > 0:
                border_width_pt = float(sw)

        if (is_outer_box or (is_box and covers_page)) and not _is_white_or_none(fill):
            area = r.width * r.height
            if area >= best_bg_area:
                best_bg_area = area
                has_background_fill = True
                background_fill_raw = tuple(fill)

        if is_outer_box or (is_box and covers_page and stroke is None):
            # Exclude outer frame / full-page background from interior content bounds
            continue

        clipped = r & page_rect
        if not clipped.is_empty:
            content_rect = pymupdf.Rect(clipped) if content_rect is None else (content_rect | clipped)

    # Text blocks
    text_dict = page.get_text("dict", clip=page_rect)
    for b in text_dict.get("blocks", []):
        if b.get("type") == 0 and b.get("bbox"):
            br = pymupdf.Rect(b["bbox"]) & page_rect
            if not br.is_empty:
                content_rect = pymupdf.Rect(br) if content_rect is None else (content_rect | br)

    # Embedded raster images
    try:
        for img_info in page.get_image_info(xrefs=False):
            bbox = img_info.get("bbox")
            if bbox:
                ir = pymupdf.Rect(bbox) & page_rect
                if not ir.is_empty:
                    content_rect = pymupdf.Rect(ir) if content_rect is None else (content_rect | ir)
    except Exception:
        pass

    content_bbox_mm: Optional[Tuple[float, float, float, float]] = None
    if content_rect is not None and not content_rect.is_empty:
        content_bbox_mm = (
            max(0.0, pt_to_mm(content_rect.x0 - page_rect.x0)),
            max(0.0, pt_to_mm(content_rect.y0 - page_rect.y0)),
            min(w_mm, pt_to_mm(content_rect.x1 - page_rect.x0)),
            min(h_mm, pt_to_mm(content_rect.y1 - page_rect.y0)),
        )

    border_width_mm = max(0.05, min(5.0, pt_to_mm(border_width_pt)))

    return PageResizeMeta(
        page_index=page_index,
        width_mm=w_mm,
        height_mm=h_mm,
        has_outer_border=has_outer_border,
        border_color_raw=border_color_raw,
        border_color_hex=_color_tuple_to_hex(border_color_raw),
        border_width_mm=border_width_mm,
        has_background_fill=has_background_fill,
        background_fill_raw=background_fill_raw,
        background_fill_hex=_color_tuple_to_hex(background_fill_raw),
        content_bbox_mm=content_bbox_mm,
    )


def _build_stitch_mark_commands(
    new_w_pt: float,
    new_h_pt: float,
    pad_left_pt: float,
    pad_right_pt: float,
    pad_top_pt: float,
    pad_bottom_pt: float,
    style: str,
    dark_bg: bool,
) -> str:
    """
    Generates crisp vector PDF commands for stitch / fold guide marks along expanded
    edges (the exact seam boundary where original label content meets newly added space).
    """
    min_pad_pt = mm_to_pt(0.2)
    lines: List[Tuple[float, float, float, float]] = []
    style_clean = (style or "dashed").strip().lower()

    if style_clean == "ticks":
        tick_h = min(mm_to_pt(2.0), new_w_pt * 0.25)
        tick_v = min(mm_to_pt(2.0), new_h_pt * 0.25)
        if pad_top_pt > min_pad_pt:
            y = new_h_pt - pad_top_pt
            lines.append((0.0, y, tick_h, y))
            lines.append((new_w_pt - tick_h, y, new_w_pt, y))
        if pad_bottom_pt > min_pad_pt:
            y = pad_bottom_pt
            lines.append((0.0, y, tick_h, y))
            lines.append((new_w_pt - tick_h, y, new_w_pt, y))
        if pad_left_pt > min_pad_pt:
            x = pad_left_pt
            lines.append((x, 0.0, x, tick_v))
            lines.append((x, new_h_pt - tick_v, x, new_h_pt))
        if pad_right_pt > min_pad_pt:
            x = new_w_pt - pad_right_pt
            lines.append((x, 0.0, x, tick_v))
            lines.append((x, new_h_pt - tick_v, x, new_h_pt))
    else:
        if pad_top_pt > min_pad_pt:
            y = new_h_pt - pad_top_pt
            lines.append((0.0, y, new_w_pt, y))
        if pad_bottom_pt > min_pad_pt:
            y = pad_bottom_pt
            lines.append((0.0, y, new_w_pt, y))
        if pad_left_pt > min_pad_pt:
            x = pad_left_pt
            lines.append((x, 0.0, x, new_h_pt))
        if pad_right_pt > min_pad_pt:
            x = new_w_pt - pad_right_pt
            lines.append((x, 0.0, x, new_h_pt))

    if not lines:
        return ""

    color_cmd = "1 G" if dark_bg else "0 G"
    if style_clean == "ticks":
        stroke_w = mm_to_pt(0.2)
        dash_cmd = "[] 0 d"
    else:
        stroke_w = mm_to_pt(0.15)
        dash_pt = mm_to_pt(1.5)
        dash_cmd = f"[{dash_pt:.3f} {dash_pt:.3f}] 0 d"

    segs = "\n".join(
        f"{x0:.4f} {y0:.4f} m {x1:.4f} {y1:.4f} l"
        for (x0, y0, x1, y1) in lines
    )
    return f"q\n{color_cmd}\n{stroke_w:.4f} w\n0 J\n{dash_cmd}\n{segs}\nS\nQ\n"


def _transform_resize_stream(
    stream_bytes: bytes,
    orig_pdf_rect: Tuple[float, float, float, float],
    new_w_pt: float,
    new_h_pt: float,
    pad_left_pt: float,
    pad_right_pt: float,
    pad_top_pt: float,
    pad_bottom_pt: float,
    should_draw_border: bool,
    border_width_override_pt: Optional[float],
    detected_border_color: Optional[Tuple[float, ...]],
    detected_border_width_pt: float,
    extend_background: bool,
    detected_bg_fill: Optional[Tuple[float, ...]],
    stitch_mark_enabled: bool,
    stitch_mark_style: str,
) -> bytes:
    """
    Surgically transforms a PDF content stream for anchor-based frame resizing:
    1. Detects and removes the old outer border stroke matching `orig_pdf_rect`.
    2. Handles full-page background fills (extending to new size if `extend_background=True`,
       or preserving original size if `False`, while dropping redundant white page-box fills).
    3. Drops outer `W` / `W*` `n` clipping masks so CorelDRAW imports zero ghost boxes.
    4. When shrinking (negative padding on any edge), removes paths/texts strictly outside
       the surviving visible window `keep_rect`.
    5. Translates all remaining interior artwork 1:1 without scaling (`cm`), prepends extended
       background (if enabled), draws optional stitch/fold guide marks, and appends the crisp
       new outer border at `(0, 0, new_w_pt, new_h_pt)` preserving original color space & width.
    """
    try:
        text = stream_bytes.decode("latin1")
    except Exception:
        return stream_bytes

    tx0, ty0, tx1, ty1 = orig_pdf_rect
    border_tol = 2.8
    outside_tol = 2.5

    # Visible surviving window in original PDF user space (bottom-up Y)
    keep_x0 = tx0 + max(0.0, -pad_left_pt)
    keep_x1 = tx1 - max(0.0, -pad_right_pt)
    keep_y0 = ty0 + max(0.0, -pad_bottom_pt)
    keep_y1 = ty1 - max(0.0, -pad_top_pt)
    is_shrinking = (pad_left_pt < -0.1) or (pad_right_pt < -0.1) or (pad_top_pt < -0.1) or (pad_bottom_pt < -0.1)

    tokens = [m.group(0) for m in _STREAM_TOKEN_RE.finditer(text)]
    out_cmds: List[str] = []
    operands: List[str] = []

    ctm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
    ctm_stack: List[pymupdf.Matrix] = []

    # Track graphics state color & stroke properties so redrawn border/bg preserve exact CMYK/Spot/RGB/Gray
    stroke_cs_cmd: Optional[str] = None
    stroke_color_cmd: Optional[str] = None
    fill_cs_cmd: Optional[str] = None
    fill_color_cmd: Optional[str] = None
    line_width_val: float = 1.0
    dash_cmd: Optional[str] = None
    gstate_stack: List[Tuple[Optional[str], Optional[str], Optional[str], Optional[str], float, Optional[str]]] = []

    captured_border_cs: Optional[str] = None
    captured_border_color: Optional[str] = None
    captured_border_width_pt: Optional[float] = None
    captured_border_dash: Optional[str] = None

    captured_bg_cs: Optional[str] = None
    captured_bg_color: Optional[str] = None

    in_bt = False
    bt_cmds: List[str] = []
    bt_has_tf = False
    active_font_cmd: Optional[str] = None
    font_stack: List[Optional[str]] = []
    tm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
    tlm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
    bt_points: List[pymupdf.Point] = []

    path_cmds: List[str] = []
    path_points: List[pymupdf.Point] = []
    path_seg_count = 0

    def point_in_keep(pt: pymupdf.Point, tol: float = outside_tol) -> bool:
        return (keep_x0 - tol) <= pt.x <= (keep_x1 + tol) and (keep_y0 - tol) <= pt.y <= (keep_y1 + tol)

    def current_fill_cmd_full() -> Optional[str]:
        if not fill_color_cmd:
            return None
        if fill_cs_cmd and any(fill_color_cmd.endswith(sfx) for sfx in (" sc", " scn")):
            return f"{fill_cs_cmd}\n{fill_color_cmd}"
        return fill_color_cmd

    def current_stroke_cmd_full() -> Optional[str]:
        if not stroke_color_cmd:
            return None
        if stroke_cs_cmd and any(stroke_color_cmd.endswith(sfx) for sfx in (" SC", " SCN")):
            return f"{stroke_cs_cmd}\n{stroke_color_cmd}"
        return stroke_color_cmd

    for tok in tokens:
        if _is_num(tok) or tok.startswith(("/", "(", "<", "[")):
            operands.append(tok)
            continue

        op = tok
        cmd_str = (" ".join(operands) + " " + op).strip()

        if in_bt:
            bt_cmds.append(cmd_str)
            if op == "Tf":
                active_font_cmd = cmd_str
                bt_has_tf = True
            elif op == "Tm" and len(operands) >= 6 and all(_is_num(x) for x in operands[-6:]):
                vals = [float(x) for x in operands[-6:]]
                tm = pymupdf.Matrix(*vals)
                tlm = pymupdf.Matrix(*vals)
            elif op in ("Td", "TD") and len(operands) >= 2 and all(_is_num(x) for x in operands[-2:]):
                dx, dy = float(operands[-2]), float(operands[-1])
                tlm = pymupdf.Matrix(1, 0, 0, 1, dx, dy) * tlm
                tm = pymupdf.Matrix(tlm)
            elif op in ("Tj", "TJ", "'", '"'):
                bt_points.append(pymupdf.Point(tm.e, tm.f) * ctm)
            elif op == "ET":
                in_bt = False
                keep_text = True
                if is_shrinking and bt_points:
                    keep_text = any(point_in_keep(p, tol=4.0) for p in bt_points)
                if keep_text:
                    if not bt_has_tf and active_font_cmd:
                        bt_cmds.insert(1, active_font_cmd)
                    out_cmds.extend(bt_cmds)
                bt_cmds.clear()
                bt_points.clear()
                bt_has_tf = False
            operands.clear()
            continue

        if op == "Tf":
            active_font_cmd = cmd_str

        if op == "BT":
            in_bt = True
            bt_cmds = ["BT"]
            bt_has_tf = False
            tm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
            tlm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
            bt_points.clear()
            operands.clear()
            continue

        # Graphics state color & stroke tracking
        if op == "CS":
            stroke_cs_cmd = cmd_str
        elif op == "cs":
            fill_cs_cmd = cmd_str
        elif op in ("G", "RG", "K", "SC", "SCN"):
            if op in ("G", "RG", "K"):
                stroke_cs_cmd = None
            stroke_color_cmd = cmd_str
        elif op in ("g", "rg", "k", "sc", "scn"):
            if op in ("g", "rg", "k"):
                fill_cs_cmd = None
            fill_color_cmd = cmd_str
        elif op == "w" and len(operands) >= 1 and _is_num(operands[-1]):
            line_width_val = float(operands[-1])
        elif op == "d":
            dash_cmd = cmd_str

        # Path construction operators
        if op == "m" and len(operands) >= 2 and all(_is_num(x) for x in operands[-2:]):
            x, y = float(operands[-2]), float(operands[-1])
            path_points.append(pymupdf.Point(x, y) * ctm)
            path_cmds.append(cmd_str)
            operands.clear()
            continue

        if op == "l" and len(operands) >= 2 and all(_is_num(x) for x in operands[-2:]):
            x, y = float(operands[-2]), float(operands[-1])
            path_points.append(pymupdf.Point(x, y) * ctm)
            path_seg_count += 1
            path_cmds.append(cmd_str)
            operands.clear()
            continue

        if op == "c" and len(operands) >= 6 and all(_is_num(x) for x in operands[-6:]):
            vals = [float(x) for x in operands[-6:]]
            path_points.append(pymupdf.Point(vals[0], vals[1]) * ctm)
            path_points.append(pymupdf.Point(vals[2], vals[3]) * ctm)
            path_points.append(pymupdf.Point(vals[4], vals[5]) * ctm)
            path_seg_count += 1
            path_cmds.append(cmd_str)
            operands.clear()
            continue

        if op in ("v", "y") and len(operands) >= 4 and all(_is_num(x) for x in operands[-4:]):
            vals = [float(x) for x in operands[-4:]]
            path_points.append(pymupdf.Point(vals[0], vals[1]) * ctm)
            path_points.append(pymupdf.Point(vals[2], vals[3]) * ctm)
            path_seg_count += 1
            path_cmds.append(cmd_str)
            operands.clear()
            continue

        if op == "re" and len(operands) >= 4 and all(_is_num(x) for x in operands[-4:]):
            x, y, w, h = (
                float(operands[-4]),
                float(operands[-3]),
                float(operands[-2]),
                float(operands[-1]),
            )
            path_points.append(pymupdf.Point(x, y) * ctm)
            path_points.append(pymupdf.Point(x + w, y + h) * ctm)
            path_seg_count += 1
            path_cmds.append(cmd_str)
            operands.clear()
            continue

        if op == "h" and not operands:
            path_cmds.append("h")
            operands.clear()
            continue

        if op in ("W", "W*") and not operands:
            path_cmds.append(op)
            operands.clear()
            continue

        # Path painting / clipping end operators
        if op in ("S", "s", "f", "F", "f*", "B", "B*", "b", "b*", "n") and not operands:
            if path_points:
                min_x = min(p.x for p in path_points)
                max_x = max(p.x for p in path_points)
                min_y = min(p.y for p in path_points)
                max_y = max(p.y for p in path_points)

                matches_outer_box = (
                    path_seg_count <= 12
                    and abs(min_x - tx0) <= border_tol
                    and abs(max_x - tx1) <= border_tol
                    and abs(min_y - ty0) <= border_tol
                    and abs(max_y - ty1) <= border_tol
                )
                covers_full_page = (
                    path_seg_count <= 12
                    and min_x <= tx0 + border_tol
                    and max_x >= tx1 - border_tol
                    and min_y <= ty0 + border_tol
                    and max_y >= ty1 - border_tol
                )

                has_clip_op = any(c in ("W", "W*") for c in path_cmds)

                # Drop outer clipping boxes (prevents CorelDRAW ghost rectangles)
                if op == "n" and has_clip_op and (matches_outer_box or covers_full_page):
                    path_cmds.clear()
                    path_points.clear()
                    path_seg_count = 0
                    operands.clear()
                    continue

                drop_path = False
                paint_op = op

                if matches_outer_box:
                    if op in ("S", "s"):
                        # Capture exact original outer border style, then drop old stroke
                        if captured_border_color is None:
                            captured_border_cs = stroke_cs_cmd
                            captured_border_color = stroke_color_cmd
                            scale = max(math.hypot(ctm.a, ctm.b), math.hypot(ctm.c, ctm.d), 1e-4)
                            captured_border_width_pt = line_width_val * scale
                            captured_border_dash = dash_cmd
                        drop_path = True

                    elif op in ("B", "b", "B*", "b*"):
                        if captured_border_color is None:
                            captured_border_cs = stroke_cs_cmd
                            captured_border_color = stroke_color_cmd
                            scale = max(math.hypot(ctm.a, ctm.b), math.hypot(ctm.c, ctm.d), 1e-4)
                            captured_border_width_pt = line_width_val * scale
                            captured_border_dash = dash_cmd

                        fill_is_white = _color_cmd_is_white(fill_color_cmd)
                        if fill_is_white:
                            # Redundant white fill + outer stroke -> drop both (new stroke drawn at end)
                            drop_path = True
                        elif extend_background:
                            if captured_bg_color is None:
                                captured_bg_cs = fill_cs_cmd
                                captured_bg_color = fill_color_cmd
                            drop_path = True
                        else:
                            # Keep original-size colored fill, remove only outer stroke
                            paint_op = "f*" if op in ("B*", "b*") else "f"

                    elif op in ("f", "F", "f*"):
                        fill_is_white = _color_cmd_is_white(fill_color_cmd)
                        if fill_is_white:
                            # Drop redundant white full-page fill so no old-size ghost rect appears in CorelDRAW
                            drop_path = True
                        elif extend_background:
                            if captured_bg_color is None:
                                captured_bg_cs = fill_cs_cmd
                                captured_bg_color = fill_color_cmd
                            drop_path = True

                elif covers_full_page and op in ("f", "F", "f*"):
                    # Bleed-sized full background fill rectangle
                    fill_is_white = _color_cmd_is_white(fill_color_cmd)
                    if fill_is_white:
                        drop_path = True
                    elif extend_background:
                        if captured_bg_color is None:
                            captured_bg_cs = fill_cs_cmd
                            captured_bg_color = fill_color_cmd
                        drop_path = True

                # When shrinking, drop paths completely outside the surviving window
                if not drop_path and is_shrinking:
                    intersects_keep = not (
                        max_x < (keep_x0 - outside_tol)
                        or min_x > (keep_x1 + outside_tol)
                        or max_y < (keep_y0 - outside_tol)
                        or min_y > (keep_y1 + outside_tol)
                    )
                    if not intersects_keep:
                        drop_path = True

                if not drop_path and not (op == "n" and has_clip_op):
                    out_cmds.extend(path_cmds)
                    out_cmds.append(paint_op)

            path_cmds.clear()
            path_points.clear()
            path_seg_count = 0
            operands.clear()
            continue

        if op == "q" and not operands:
            ctm_stack.append(pymupdf.Matrix(ctm))
            font_stack.append(active_font_cmd)
            gstate_stack.append(
                (stroke_cs_cmd, stroke_color_cmd, fill_cs_cmd, fill_color_cmd, line_width_val, dash_cmd)
            )
            out_cmds.append("q")
            operands.clear()
            continue

        if op == "Q" and not operands:
            if ctm_stack:
                ctm = ctm_stack.pop()
            if font_stack:
                active_font_cmd = font_stack.pop()
            if gstate_stack:
                (
                    stroke_cs_cmd,
                    stroke_color_cmd,
                    fill_cs_cmd,
                    fill_color_cmd,
                    line_width_val,
                    dash_cmd,
                ) = gstate_stack.pop()
            out_cmds.append("Q")
            operands.clear()
            continue

        if op == "cm" and len(operands) >= 6 and all(_is_num(x) for x in operands[-6:]):
            vals = [float(x) for x in operands[-6:]]
            ctm = pymupdf.Matrix(*vals) * ctm
            out_cmds.append(cmd_str)
            operands.clear()
            continue

        out_cmds.append(cmd_str)
        operands.clear()

    # 1. Optional extended full-page background fill
    bg_prefix = ""
    if extend_background:
        if captured_bg_color and not _color_cmd_is_white(captured_bg_color):
            bg_c = (
                f"{captured_bg_cs}\n{captured_bg_color}"
                if (captured_bg_cs and any(captured_bg_color.endswith(s) for s in (" sc", " scn")))
                else captured_bg_color
            )
            bg_prefix = f"q\n{bg_c}\n0 0 {new_w_pt:.4f} {new_h_pt:.4f} re f\nQ\n"
        elif detected_bg_fill and not _is_white_or_none(detected_bg_fill):
            bg_c = _color_tuple_to_pdf_cmd(detected_bg_fill, stroke=False)
            bg_prefix = f"q\n{bg_c}\n0 0 {new_w_pt:.4f} {new_h_pt:.4f} re f\nQ\n"

    # 2. Translate all interior content 1:1 (zero scaling!)
    shift_x = -tx0 + pad_left_pt
    shift_y = -ty0 + pad_bottom_pt
    translate_prefix = f"q 1 0 0 1 {shift_x:.4f} {shift_y:.4f} cm\n"
    translate_suffix = "\nQ\n"

    # 3. Optional stitch / fold guide marks along expanded seam edges
    stitch_suffix = ""
    if stitch_mark_enabled:
        dark_bg = bool(extend_background and _is_dark_color_tuple(detected_bg_fill))
        stitch_suffix = _build_stitch_mark_commands(
            new_w_pt=new_w_pt,
            new_h_pt=new_h_pt,
            pad_left_pt=pad_left_pt,
            pad_right_pt=pad_right_pt,
            pad_top_pt=pad_top_pt,
            pad_bottom_pt=pad_bottom_pt,
            style=stitch_mark_style,
            dark_bg=dark_bg,
        )

    # 4. New outer border rectangle at exact target bounds (0, 0, new_w_pt, new_h_pt)
    border_suffix = ""
    if should_draw_border:
        if border_width_override_pt is not None and border_width_override_pt > 0:
            bw_pt = border_width_override_pt
        elif captured_border_width_pt is not None and captured_border_width_pt > 0.05:
            bw_pt = min(max(captured_border_width_pt, 0.15), 14.0)
        elif detected_border_width_pt > 0.05:
            bw_pt = min(max(detected_border_width_pt, 0.15), 14.0)
        else:
            bw_pt = mm_to_pt(0.2)

        if captured_border_color:
            b_color_cmd = (
                f"{captured_border_cs}\n{captured_border_color}"
                if (captured_border_cs and any(captured_border_color.endswith(s) for s in (" SC", " SCN")))
                else captured_border_color
            )
        elif detected_border_color:
            b_color_cmd = _color_tuple_to_pdf_cmd(detected_border_color, stroke=True)
        else:
            b_color_cmd = "0 G"

        b_dash = f"{captured_border_dash}\n" if captured_border_dash else ""
        border_suffix = (
            f"q\n{b_color_cmd}\n{bw_pt:.4f} w\n{b_dash}"
            f"0 0 {new_w_pt:.4f} {new_h_pt:.4f} re S\nQ\n"
        )

    body = _prune_empty_graphics_states("\n".join(out_cmds))
    final_stream = bg_prefix + translate_prefix + body + translate_suffix + stitch_suffix + border_suffix
    return final_stream.encode("latin1")


def resize_pdf_page_to_doc(
    pdf_path: Path | str,
    page_index: int,
    spec: ResizeSpec,
) -> Tuple[pymupdf.Document, ResizeGeometry, PageResizeMeta]:
    """
    Resizes `page_index` of `pdf_path` according to `spec` into a clean standalone
    1-page 100% vector `pymupdf.Document`.
    Returns `(clean_doc, geometry, source_meta)`.
    """
    src_doc = pymupdf.open(str(pdf_path))
    try:
        if page_index < 0 or page_index >= len(src_doc):
            raise ValueError(f"Sahifa topilmadi: {page_index + 1}")

        src_page = src_doc[page_index]
        meta = inspect_page_for_resize(src_page, page_index=page_index)
        geom = compute_resize_geometry(meta.width_mm, meta.height_mm, spec)

        orig_rect = src_page.rect
        orig_w_pt = orig_rect.width
        orig_h_pt = orig_rect.height

        new_w_pt = mm_to_pt(geom.new_w_mm)
        new_h_pt = mm_to_pt(geom.new_h_mm)
        pad_left_pt = mm_to_pt(geom.pad_left_mm)
        pad_right_pt = mm_to_pt(geom.pad_right_mm)
        pad_top_pt = mm_to_pt(geom.pad_top_mm)
        pad_bottom_pt = mm_to_pt(geom.pad_bottom_mm)

        border_mode = (spec.border_mode or "auto").strip().lower()
        if border_mode == "always":
            should_draw_border = True
        elif border_mode == "none":
            should_draw_border = False
        else:
            should_draw_border = meta.has_outer_border

        bw_override_pt = (
            mm_to_pt(float(spec.border_width_mm))
            if (spec.border_width_mm is not None and float(spec.border_width_mm) > 0)
            else None
        )

        # Normalize page into a 1-page working document with upright (0, 0, orig_w_pt, orig_h_pt)
        src_crop = src_page.cropbox if not src_page.cropbox.is_empty else src_page.mediabox
        needs_normalize = (
            (src_page.rotation % 360) != 0
            or abs(src_crop.x0) > 0.05
            or abs(src_crop.y0) > 0.05
            or not _rect_nearly_equal(src_crop, src_page.mediabox, tol_pt=0.2)
        )

        doc = pymupdf.open()
        if needs_normalize:
            page = doc.new_page(width=orig_w_pt, height=orig_h_pt)
            page.show_pdf_page(page.rect, src_doc, page_index)
        else:
            doc.insert_pdf(src_doc, from_page=page_index, to_page=page_index)
            page = doc[0]

        page.clean_contents()
        xrefs = page.get_contents()

        if xrefs:
            raw_stream = page.read_contents()
            raw_stream, inlined_xobjs = _inline_form_xobjects(doc, page.xref, page.xref, raw_stream)

            inv_mat = ~page.transformation_matrix
            p0 = pymupdf.Point(page.rect.x0, page.rect.y0) * inv_mat
            p1 = pymupdf.Point(page.rect.x1, page.rect.y1) * inv_mat
            orig_pdf_rect = (
                min(p0.x, p1.x),
                min(p0.y, p1.y),
                max(p0.x, p1.x),
                max(p0.y, p1.y),
            )

            transformed_stream = _transform_resize_stream(
                raw_stream,
                orig_pdf_rect=orig_pdf_rect,
                new_w_pt=new_w_pt,
                new_h_pt=new_h_pt,
                pad_left_pt=pad_left_pt,
                pad_right_pt=pad_right_pt,
                pad_top_pt=pad_top_pt,
                pad_bottom_pt=pad_bottom_pt,
                should_draw_border=should_draw_border,
                border_width_override_pt=bw_override_pt,
                detected_border_color=meta.border_color_raw,
                detected_border_width_pt=mm_to_pt(meta.border_width_mm),
                extend_background=bool(spec.extend_background),
                detected_bg_fill=meta.background_fill_raw,
                stitch_mark_enabled=bool(spec.stitch_mark_enabled),
                stitch_mark_style=spec.stitch_mark_style,
            )
            doc.update_stream(xrefs[0], transformed_stream)

            if inlined_xobjs:
                try:
                    xmap = _get_xobject_map(doc, page.xref)
                    kept_xobjs = [f"{k} {v} 0 R" for k, v in xmap.items() if k not in inlined_xobjs]
                    doc.xref_set_key(page.xref, "Resources/XObject", "<<" + " ".join(kept_xobjs) + ">>")
                except Exception:
                    pass
        else:
            # Empty source page: still draw optional stitch mark or border if requested
            if should_draw_border:
                bw_pt = bw_override_pt if bw_override_pt else mm_to_pt(0.2)
                shape = page.new_shape()
                shape.draw_rect(pymupdf.Rect(0, 0, new_w_pt, new_h_pt))
                shape.finish(color=(0.0,), width=bw_pt)
                shape.commit(overlay=True)

        norm_rect = pymupdf.Rect(0.0, 0.0, new_w_pt, new_h_pt)
        page.set_mediabox(norm_rect)
        mb = page.mediabox
        page.set_cropbox(mb)
        try:
            page.set_trimbox(mb)
        except Exception:
            pass

        # Ensure FontDescriptor has /CapHeight for CorelDRAW / Illustrator compatibility
        ensure_font_cap_height(doc)

        compact_bytes = doc.tobytes(garbage=3, deflate=True)
        doc.close()
        clean_doc = pymupdf.open("pdf", compact_bytes)
        return clean_doc, geom, meta
    finally:
        src_doc.close()


def ensure_font_cap_height(doc: pymupdf.Document) -> None:
    """Ensures every FontDescriptor has /CapHeight for CorelDRAW / Illustrator compatibility."""
    for xref in range(1, doc.xref_length()):
        try:
            obj = doc.xref_object(xref)
            if "/Type /FontDescriptor" in obj and "/CapHeight" not in obj:
                ascent_type, ascent_val = doc.xref_get_key(xref, "Ascent")
                cap_h = ascent_val if (ascent_type in ("int", "float") and ascent_val) else "700"
                doc.xref_set_key(xref, "CapHeight", str(cap_h))
        except Exception:
            continue


def strip_clip_paths_from_stream(stream_bytes: bytes) -> bytes:
    """
    Removes `re W n` / `re W* n` clipping-only path blocks from a page content stream
    (e.g., wrapper clip rectangles added by `show_pdf_page`), leaving all painted
    paths, Form XObject `Do` calls, and transforms intact.
    """
    try:
        text = stream_bytes.decode("latin1")
    except Exception:
        return stream_bytes

    tokens = [m.group(0) for m in _STREAM_TOKEN_RE.finditer(text)]
    out_cmds: List[str] = []
    operands: List[str] = []
    path_cmds: List[str] = []
    has_clip = False

    path_build_ops = {"m", "l", "c", "v", "y", "h", "re"}
    path_end_ops = {"S", "s", "f", "F", "f*", "B", "B*", "b", "b*", "n"}

    for tok in tokens:
        if _is_num(tok) or tok.startswith(("/", "(", "<", "[")):
            operands.append(tok)
            continue

        op = tok
        cmd_str = (" ".join(operands) + " " + op).strip()

        if op in path_build_ops:
            path_cmds.append(cmd_str)
            operands.clear()
            continue

        if op in ("W", "W*") and not operands:
            has_clip = True
            operands.clear()
            continue

        if op in path_end_ops:
            if op == "n" and has_clip:
                # Drop pure clipping-only path block
                pass
            else:
                out_cmds.extend(path_cmds)
                out_cmds.append(op)
            path_cmds.clear()
            has_clip = False
            operands.clear()
            continue

        if path_cmds:
            out_cmds.extend(path_cmds)
            path_cmds.clear()
            has_clip = False

        out_cmds.append(cmd_str)
        operands.clear()

    if path_cmds:
        out_cmds.extend(path_cmds)

    return "\n".join(out_cmds).encode("latin1")
