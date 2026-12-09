"""
Vector PDF Folded Label Builder (Center-Fold / Loop-Fold / Book-Fold / End-Fold).

Composes separate Front and Back vector label PDFs (or a single Front panel with a blank
back / end-fold flaps) into one unified 100% vector PDF strip ready for rotary cylinder
imposition (Val Montaji), sheet imposition (Varaq Montaji), and CorelDRAW:
- Exact 1:1 vector preservation (zero rasterization).
- Surgically strips individual panel outer borders and draws ONE unified outer border
  at `(0, 0, total_w_pt, total_h_pt) re S`.
- Extends non-white colored background seamlessly across sewing allowances & fold gap.
- Draws optional vector fold crease marks and sewing seam marks (`dashed` or `ticks`).
- Strips `show_pdf_page` wrapper `re W n` clipping masks so CorelDRAW imports zero ghost boxes.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf

from engines.design_extractor.extractor_engine import (
    _is_white_or_none,
    mm_to_pt,
    pt_to_mm,
)
from engines.label_resizer.resizer_engine import (
    MAX_PAGE_MM,
    MIN_PAGE_MM,
    PageResizeMeta,
    ResizeSpec,
    _color_tuple_to_pdf_cmd,
    _is_dark_color_tuple,
    ensure_font_cap_height,
    inspect_page_for_resize,
    resize_pdf_page_to_doc,
    strip_clip_paths_from_stream,
)

FOLD_PRESETS: Dict[str, Dict[str, Any]] = {
    "vertical-bottom-fold": {
        "axis": "vertical",
        "slot_a": "front",
        "slot_b": "back",
        "default_front_rot": 0,
        "default_back_rot": 180,
    },
    "vertical-top-fold": {
        "axis": "vertical",
        "slot_a": "back",
        "slot_b": "front",
        "default_front_rot": 0,
        "default_back_rot": 180,
    },
    "horizontal-book": {
        "axis": "horizontal",
        "slot_a": "back",
        "slot_b": "front",
        "default_front_rot": 0,
        "default_back_rot": 0,
    },
    "end-fold": {
        "axis": "horizontal",
        "slot_a": "front",
        "slot_b": None,
        "default_front_rot": 0,
        "default_back_rot": 0,
    },
}


@dataclass
class FoldSpec:
    preset: str = "vertical-bottom-fold"
    sew_start_mm: float = 10.0  # Top (vertical) or Left (horizontal)
    sew_end_mm: float = 10.0  # Bottom (vertical) or Right (horizontal)
    fold_gap_mm: float = 0.0  # Optional bend/spine allowance between panels
    front_rotation: Optional[int] = None  # None -> preset default (0|90|180|270)
    back_rotation: Optional[int] = None  # None -> preset default (0|90|180|270)
    end_fold_axis: str = "horizontal"  # Only used when preset == "end-fold"
    strip_inner_borders: bool = True
    border_mode: str = "auto"  # "auto" | "always" | "none"
    border_width_mm: Optional[float] = None
    extend_background: bool = True
    fold_mark_style: str = "dashed"  # "dashed" | "ticks" | "none"
    sew_mark_style: str = "none"  # "none" | "dashed" | "ticks"


@dataclass
class FoldGeometry:
    preset: str
    axis: str  # "vertical" | "horizontal"
    total_w_mm: float
    total_h_mm: float
    front_rect_mm: Tuple[float, float, float, float]  # top-down (x0, y0, x1, y1)
    back_rect_mm: Optional[Tuple[float, float, float, float]]  # None for end-fold
    front_rotation: int
    back_rotation: int
    sew_start_mm: float
    sew_end_mm: float
    fold_gap_mm: float
    fold_lines_mm: List[float]  # Position along primary axis (top-down y for vertical, x for horizontal)
    sew_lines_mm: List[float]  # Position along primary axis
    size_mismatch_warning: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "preset": self.preset,
            "axis": self.axis,
            "total_w_mm": round(self.total_w_mm, 2),
            "total_h_mm": round(self.total_h_mm, 2),
            "front_rect_mm": [round(v, 2) for v in self.front_rect_mm],
            "back_rect_mm": (
                [round(v, 2) for v in self.back_rect_mm]
                if self.back_rect_mm is not None
                else None
            ),
            "front_rotation": self.front_rotation,
            "back_rotation": self.back_rotation,
            "sew_start_mm": round(self.sew_start_mm, 2),
            "sew_end_mm": round(self.sew_end_mm, 2),
            "fold_gap_mm": round(self.fold_gap_mm, 2),
            "fold_lines_mm": [round(v, 2) for v in self.fold_lines_mm],
            "sew_lines_mm": [round(v, 2) for v in self.sew_lines_mm],
            "size_mismatch_warning": self.size_mismatch_warning,
        }


def normalize_fold_preset(preset: Optional[str]) -> str:
    key = (preset or "vertical-bottom-fold").strip().lower().replace("_", "-")
    if key in FOLD_PRESETS:
        return key
    return "vertical-bottom-fold"


def _normalize_rotation(rot: Optional[int], default: int) -> int:
    if rot is None:
        return default % 360
    r = int(rot) % 360
    if r not in (0, 90, 180, 270):
        r = round(r / 90.0) * 90 % 360
    return r


def _rotated_size(w: float, h: float, rot: int) -> Tuple[float, float]:
    if rot in (90, 270):
        return (h, w)
    return (w, h)


def compute_fold_geometry(
    front_w_mm: float,
    front_h_mm: float,
    back_w_mm: Optional[float],
    back_h_mm: Optional[float],
    spec: FoldSpec,
) -> FoldGeometry:
    """Computes exact unfolded strip dimensions, panel placement rects, and mark positions (mm)."""
    preset = normalize_fold_preset(spec.preset)
    cfg = FOLD_PRESETS[preset]

    axis = (
        ("vertical" if (spec.end_fold_axis or "").strip().lower() == "vertical" else "horizontal")
        if preset == "end-fold"
        else str(cfg["axis"])
    )

    sew_start = max(0.0, float(spec.sew_start_mm or 0.0))
    sew_end = max(0.0, float(spec.sew_end_mm or 0.0))
    fold_gap = max(0.0, float(spec.fold_gap_mm or 0.0))

    front_rot = _normalize_rotation(spec.front_rotation, int(cfg["default_front_rot"]))
    back_rot = _normalize_rotation(spec.back_rotation, int(cfg["default_back_rot"]))

    fw, fh = _rotated_size(front_w_mm, front_h_mm, front_rot)

    if preset == "end-fold":
        fold_lines: List[float] = []
        if axis == "horizontal":
            total_w = sew_start + fw + sew_end
            total_h = fh
            front_rect = (sew_start, 0.0, sew_start + fw, fh)
            if sew_start > 0.2:
                fold_lines.append(sew_start)
            if sew_end > 0.2:
                fold_lines.append(sew_start + fw)
        else:
            total_w = fw
            total_h = sew_start + fh + sew_end
            front_rect = (0.0, sew_start, fw, sew_start + fh)
            if sew_start > 0.2:
                fold_lines.append(sew_start)
            if sew_end > 0.2:
                fold_lines.append(sew_start + fh)

        _validate_total_dims(total_w, total_h)
        return FoldGeometry(
            preset=preset,
            axis=axis,
            total_w_mm=total_w,
            total_h_mm=total_h,
            front_rect_mm=front_rect,
            back_rect_mm=None,
            front_rotation=front_rot,
            back_rotation=back_rot,
            sew_start_mm=sew_start,
            sew_end_mm=sew_end,
            fold_gap_mm=0.0,
            fold_lines_mm=fold_lines,
            sew_lines_mm=[],
            size_mismatch_warning=None,
        )

    # 2-panel folds: blank back uses exact front rotated size
    if back_w_mm is not None and back_h_mm is not None:
        bw, bh = _rotated_size(back_w_mm, back_h_mm, back_rot)
    else:
        bw, bh = fw, fh

    mismatch_warning: Optional[str] = None
    slot_a_is_front = cfg["slot_a"] == "front"

    if axis == "vertical":
        total_w = max(fw, bw)
        if abs(fw - bw) > 0.8:
            mismatch_warning = (
                f"Old ({fw:.1f} mm) va Orqa ({bw:.1f} mm) eni farq qiladi — "
                f"kichikroq panel markazlashtiriladi."
            )
        a_w, a_h = (fw, fh) if slot_a_is_front else (bw, bh)
        b_w, b_h = (bw, bh) if slot_a_is_front else (fw, fh)

        total_h = sew_start + a_h + fold_gap + b_h + sew_end
        a_x0 = (total_w - a_w) / 2.0
        b_x0 = (total_w - b_w) / 2.0

        a_rect = (a_x0, sew_start, a_x0 + a_w, sew_start + a_h)
        b_y0 = sew_start + a_h + fold_gap
        b_rect = (b_x0, b_y0, b_x0 + b_w, b_y0 + b_h)

        fold_lines = [sew_start + a_h + (fold_gap / 2.0)]
        sew_lines: List[float] = []
        if sew_start > 0.2:
            sew_lines.append(sew_start)
        if sew_end > 0.2:
            sew_lines.append(total_h - sew_end)
    else:
        total_h = max(fh, bh)
        if abs(fh - bh) > 0.8:
            mismatch_warning = (
                f"Old ({fh:.1f} mm) va Orqa ({bh:.1f} mm) bo'yi farq qiladi — "
                f"kichikroq panel markazlashtiriladi."
            )
        a_w, a_h = (fw, fh) if slot_a_is_front else (bw, bh)
        b_w, b_h = (bw, bh) if slot_a_is_front else (fw, fh)

        total_w = sew_start + a_w + fold_gap + b_w + sew_end
        a_y0 = (total_h - a_h) / 2.0
        b_y0 = (total_h - b_h) / 2.0

        a_rect = (sew_start, a_y0, sew_start + a_w, a_y0 + a_h)
        b_x0 = sew_start + a_w + fold_gap
        b_rect = (b_x0, b_y0, b_x0 + b_w, b_y0 + b_h)

        fold_lines = [sew_start + a_w + (fold_gap / 2.0)]
        sew_lines = []
        if sew_start > 0.2:
            sew_lines.append(sew_start)
        if sew_end > 0.2:
            sew_lines.append(total_w - sew_end)

    _validate_total_dims(total_w, total_h)

    front_rect = a_rect if slot_a_is_front else b_rect
    back_rect = b_rect if slot_a_is_front else a_rect

    return FoldGeometry(
        preset=preset,
        axis=axis,
        total_w_mm=total_w,
        total_h_mm=total_h,
        front_rect_mm=front_rect,
        back_rect_mm=back_rect,
        front_rotation=front_rot,
        back_rotation=back_rot,
        sew_start_mm=sew_start,
        sew_end_mm=sew_end,
        fold_gap_mm=fold_gap,
        fold_lines_mm=fold_lines,
        sew_lines_mm=sew_lines,
        size_mismatch_warning=mismatch_warning,
    )


def _validate_total_dims(total_w_mm: float, total_h_mm: float) -> None:
    if total_w_mm < MIN_PAGE_MM or total_h_mm < MIN_PAGE_MM:
        raise ValueError(
            f"Buklama o'lchami juda kichik ({total_w_mm:.2f}×{total_h_mm:.2f} mm)."
        )
    if total_w_mm > MAX_PAGE_MM or total_h_mm > MAX_PAGE_MM:
        raise ValueError(
            f"Buklama o'lchami juda katta ({total_w_mm:.2f}×{total_h_mm:.2f} mm). "
            f"Maksimum {MAX_PAGE_MM:g} mm."
        )


def _build_guide_lines_pdf_cmds(
    axis: str,
    total_w_pt: float,
    total_h_pt: float,
    positions_mm: List[float],
    style: str,
    dark_bg: bool,
    dash_mm: float = 1.8,
) -> str:
    style_clean = (style or "none").strip().lower()
    if style_clean == "none" or not positions_mm:
        return ""

    tick_pt = mm_to_pt(2.0)
    lines: List[Tuple[float, float, float, float]] = []

    for pos_mm in positions_mm:
        pos_pt = mm_to_pt(pos_mm)
        if axis == "vertical":
            # Convert top-down pos_pt to bottom-up PDF user space Y
            y_pdf = total_h_pt - pos_pt
            if style_clean == "ticks":
                t = min(tick_pt, total_w_pt * 0.25)
                lines.append((0.0, y_pdf, t, y_pdf))
                lines.append((total_w_pt - t, y_pdf, total_w_pt, y_pdf))
            else:
                lines.append((0.0, y_pdf, total_w_pt, y_pdf))
        else:
            x_pdf = pos_pt
            if style_clean == "ticks":
                t = min(tick_pt, total_h_pt * 0.25)
                lines.append((x_pdf, 0.0, x_pdf, t))
                lines.append((x_pdf, total_h_pt - t, x_pdf, total_h_pt))
            else:
                lines.append((x_pdf, 0.0, x_pdf, total_h_pt))

    if not lines:
        return ""

    color_cmd = "1 G" if dark_bg else "0 G"
    if style_clean == "ticks":
        stroke_w = mm_to_pt(0.2)
        dash_cmd = "[] 0 d"
    else:
        stroke_w = mm_to_pt(0.15)
        d_pt = mm_to_pt(dash_mm)
        dash_cmd = f"[{d_pt:.3f} {d_pt:.3f}] 0 d"

    segs = "\n".join(f"{x0:.4f} {y0:.4f} m {x1:.4f} {y1:.4f} l" for (x0, y0, x1, y1) in lines)
    return f"q\n{color_cmd}\n{stroke_w:.4f} w\n0 J\n{dash_cmd}\n{segs}\nS\nQ\n"


def _prepare_panel_doc(
    pdf_path: Path | str,
    page_index: int,
    strip_inner_border: bool,
) -> Tuple[pymupdf.Document, PageResizeMeta]:
    """Produces a clean upright normalized 1-page vector doc for one panel."""
    spec = ResizeSpec(
        mode="delta",
        delta_w_mm=0.0,
        delta_h_mm=0.0,
        anchor="center",
        border_mode="none" if strip_inner_border else "auto",
        extend_background=False,
        stitch_mark_enabled=False,
    )
    clean_doc, _geom, meta = resize_pdf_page_to_doc(
        pdf_path=pdf_path,
        page_index=page_index,
        spec=spec,
    )
    return clean_doc, meta


def build_folded_label_doc(
    front_pdf_path: Path | str,
    front_page_index: int = 0,
    back_pdf_path: Optional[Path | str] = None,
    back_page_index: int = 0,
    spec: Optional[FoldSpec] = None,
) -> Tuple[pymupdf.Document, FoldGeometry]:
    """
    Composes Front (+ optional Back) into one clean 100% vector folded label PDF document.
    Returns `(clean_doc, fold_geometry)`.
    """
    fold_spec = spec or FoldSpec()
    preset = normalize_fold_preset(fold_spec.preset)

    front_doc, front_meta = _prepare_panel_doc(
        front_pdf_path,
        front_page_index,
        strip_inner_border=bool(fold_spec.strip_inner_borders),
    )
    back_doc: Optional[pymupdf.Document] = None
    back_meta: Optional[PageResizeMeta] = None

    try:
        if preset != "end-fold" and back_pdf_path is not None:
            back_doc, back_meta = _prepare_panel_doc(
                back_pdf_path,
                back_page_index,
                strip_inner_border=bool(fold_spec.strip_inner_borders),
            )

        geom = compute_fold_geometry(
            front_w_mm=front_meta.width_mm,
            front_h_mm=front_meta.height_mm,
            back_w_mm=back_meta.width_mm if back_meta is not None else None,
            back_h_mm=back_meta.height_mm if back_meta is not None else None,
            spec=fold_spec,
        )

        total_w_pt = mm_to_pt(geom.total_w_mm)
        total_h_pt = mm_to_pt(geom.total_h_mm)

        # Pick unified background fill (prefer front, fallback back)
        bg_fill: Optional[Tuple[float, ...]] = None
        if fold_spec.extend_background:
            if front_meta.has_background_fill and not _is_white_or_none(front_meta.background_fill_raw):
                bg_fill = front_meta.background_fill_raw
            elif back_meta and back_meta.has_background_fill and not _is_white_or_none(back_meta.background_fill_raw):
                bg_fill = back_meta.background_fill_raw

        # Pick unified outer border style
        border_mode = (fold_spec.border_mode or "auto").strip().lower()
        if border_mode == "always":
            should_draw_border = True
        elif border_mode == "none":
            should_draw_border = False
        else:
            should_draw_border = bool(
                front_meta.has_outer_border or (back_meta is not None and back_meta.has_outer_border)
            )

        border_color = front_meta.border_color_raw or (back_meta.border_color_raw if back_meta else None)
        if fold_spec.border_width_mm is not None and float(fold_spec.border_width_mm) > 0:
            border_w_pt = mm_to_pt(float(fold_spec.border_width_mm))
        elif front_meta.has_outer_border and front_meta.border_width_mm > 0.02:
            border_w_pt = min(max(mm_to_pt(front_meta.border_width_mm), 0.15), 14.0)
        elif back_meta and back_meta.has_outer_border and back_meta.border_width_mm > 0.02:
            border_w_pt = min(max(mm_to_pt(back_meta.border_width_mm), 0.15), 14.0)
        else:
            border_w_pt = mm_to_pt(0.2)

        out_doc = pymupdf.open()
        page = out_doc.new_page(width=total_w_pt, height=total_h_pt)

        # Place Front panel as isolated Form XObject (prevents font/resource key collisions!)
        fx0, fy0, fx1, fy1 = geom.front_rect_mm
        f_rect = pymupdf.Rect(mm_to_pt(fx0), mm_to_pt(fy0), mm_to_pt(fx1), mm_to_pt(fy1))
        page.show_pdf_page(f_rect, front_doc, 0, rotate=geom.front_rotation, keep_proportion=False)

        # Place Back panel if present
        if back_doc is not None and geom.back_rect_mm is not None:
            bx0, by0, bx1, by1 = geom.back_rect_mm
            b_rect = pymupdf.Rect(mm_to_pt(bx0), mm_to_pt(by0), mm_to_pt(bx1), mm_to_pt(by1))
            page.show_pdf_page(b_rect, back_doc, 0, rotate=geom.back_rotation, keep_proportion=False)

        page.clean_contents()
        xrefs = page.get_contents()

        # Build prefix (unified bg) & suffix (fold marks, sew marks, unified outer border)
        bg_prefix = ""
        if bg_fill is not None:
            bg_cmd = _color_tuple_to_pdf_cmd(bg_fill, stroke=False)
            bg_prefix = f"q\n{bg_cmd}\n0 0 {total_w_pt:.4f} {total_h_pt:.4f} re f\nQ\n"

        dark_bg = _is_dark_color_tuple(bg_fill)
        fold_marks_cmd = _build_guide_lines_pdf_cmds(
            axis=geom.axis,
            total_w_pt=total_w_pt,
            total_h_pt=total_h_pt,
            positions_mm=geom.fold_lines_mm,
            style=fold_spec.fold_mark_style,
            dark_bg=dark_bg,
            dash_mm=2.0,
        )
        sew_marks_cmd = _build_guide_lines_pdf_cmds(
            axis=geom.axis,
            total_w_pt=total_w_pt,
            total_h_pt=total_h_pt,
            positions_mm=geom.sew_lines_mm,
            style=fold_spec.sew_mark_style,
            dark_bg=dark_bg,
            dash_mm=1.2,
        )

        border_cmd = ""
        if should_draw_border:
            b_color_cmd = _color_tuple_to_pdf_cmd(border_color, stroke=True) if border_color else "0 G"
            border_cmd = (
                f"q\n{b_color_cmd}\n{border_w_pt:.4f} w\n"
                f"0 0 {total_w_pt:.4f} {total_h_pt:.4f} re S\nQ\n"
            )

        if xrefs:
            raw_stream = page.read_contents()
            # Remove wrapper `re W n` clips emitted by `show_pdf_page` so CorelDRAW sees zero ghost boxes
            clean_body = strip_clip_paths_from_stream(raw_stream).decode("latin1")
            final_stream = (bg_prefix + clean_body + "\n" + fold_marks_cmd + sew_marks_cmd + border_cmd).encode("latin1")
            out_doc.update_stream(xrefs[0], final_stream)

        norm_rect = pymupdf.Rect(0.0, 0.0, total_w_pt, total_h_pt)
        page.set_mediabox(norm_rect)
        mb = page.mediabox
        page.set_cropbox(mb)
        try:
            page.set_trimbox(mb)
        except Exception:
            pass

        ensure_font_cap_height(out_doc)
        compact_bytes = out_doc.tobytes(garbage=3, deflate=True)
        out_doc.close()
        return pymupdf.open("pdf", compact_bytes), geom
    finally:
        front_doc.close()
        if back_doc is not None:
            back_doc.close()
