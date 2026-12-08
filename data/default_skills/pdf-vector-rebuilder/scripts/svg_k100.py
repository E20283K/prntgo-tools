#!/usr/bin/env python3
"""
SVG -> CMYK K100 Vector Placement & In-Place Raster Surgery Helpers for PyMuPDF.

Key capabilities:
1. Converts any SVG (including Iconify `ginetex` care symbols or traced logos) to a clean
   CMYK PDF stream (converting RGB `rg`/`RG` operators -> CMYK `k`/`K`, with near-black
   mapped cleanly to pure K100 `0 0 0 1 k`/`K`).
2. Measures tight `visual_bbox` from `get_drawings()` so Iconify's 24x24 internal padding
   never shrinks or misaligns care symbols when placed into raster bboxes.
3. Places via `page.show_pdf_page(target_rect, icon_pdf, 0, clip=visual_bbox)` which emits
   clean `/BBox` Form XObjects with ZERO `re W n` clipping masks (100% CorelDRAW-safe).
4. Provides `remove_rasters_inplace()` using PyMuPDF redaction (removes images even inside
   Form XObjects and cleans `/SMask` xrefs, while leaving all vectors & text untouched).
5. Provides `finalize_pdf_for_print()` (subsets fonts, injects `/CapHeight` for CorelDRAW,
   saves with `garbage=4, deflate=True`).
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Iterable, List, Optional, Tuple, Union

import pymupdf

_RGB_OP_RE = re.compile(
    rb"(?<![0-9.])([0-9]*\.?[0-9]+)\s+([0-9]*\.?[0-9]+)\s+([0-9]*\.?[0-9]+)\s+(rg|RG)(?![A-Za-z])"
)
_GRAY_OP_RE = re.compile(
    rb"(?<![0-9.])([0-9]*\.?[0-9]+)\s+(g|G)(?![A-Za-z])"
)


def _rgb_to_cmyk(r: float, g: float, b: float) -> Tuple[float, float, float, float]:
    r = max(0.0, min(1.0, r))
    g = max(0.0, min(1.0, g))
    b = max(0.0, min(1.0, b))
    # Snap near-black / neutral gray to pure K-channel so print output never gets 4-color rich black
    if abs(r - g) < 0.02 and abs(g - b) < 0.02:
        k = 1.0 - (r + g + b) / 3.0
        if k > 0.92:
            k = 1.0
        elif k < 0.02:
            k = 0.0
        return (0.0, 0.0, 0.0, round(k, 4))
    k = 1.0 - max(r, g, b)
    if k >= 0.999:
        return (0.0, 0.0, 0.0, 1.0)
    c = (1.0 - r - k) / (1.0 - k)
    m = (1.0 - g - k) / (1.0 - k)
    y = (1.0 - b - k) / (1.0 - k)
    return (round(c, 4), round(m, 4), round(y, 4), round(k, 4))


def convert_stream_rgb_to_cmyk(stream: bytes, force_k100: bool = False) -> bytes:
    """Rewrites PDF content stream RGB (`rg`/`RG`) and Gray (`g`/`G`) operators to CMYK (`k`/`K`)."""

    def _repl_rgb(match: re.Match[bytes]) -> bytes:
        r = float(match.group(1))
        g = float(match.group(2))
        b = float(match.group(3))
        op = b"k" if match.group(4) == b"rg" else b"K"
        if force_k100:
            # Keep pure white as white; force any non-white ink to pure K100
            if r > 0.98 and g > 0.98 and b > 0.98:
                c, m, y, k = 0.0, 0.0, 0.0, 0.0
            else:
                c, m, y, k = 0.0, 0.0, 0.0, 1.0
        else:
            c, m, y, k = _rgb_to_cmyk(r, g, b)
        return f"{c:g} {m:g} {y:g} {k:g} ".encode("ascii") + op

    def _repl_gray(match: re.Match[bytes]) -> bytes:
        gray = float(match.group(1))
        op = b"k" if match.group(2) == b"g" else b"K"
        if force_k100:
            k = 0.0 if gray > 0.98 else 1.0
        else:
            k = round(max(0.0, min(1.0, 1.0 - gray)), 4)
        return f"0 0 0 {k:g} ".encode("ascii") + op

    out = _RGB_OP_RE.sub(_repl_rgb, stream)
    out = _GRAY_OP_RE.sub(_repl_gray, out)
    return out


def svg_to_cmyk_pdf(
    svg_source: Union[Path, str, bytes],
    force_k100: bool = True,
) -> Tuple[pymupdf.Document, pymupdf.Rect]:
    """
    Converts an SVG file path or SVG bytes/text to a single-page CMYK PDF Document,
    returning `(pdf_doc, tight_visual_bbox)`.
    """
    if isinstance(svg_source, Path):
        svg_bytes = svg_source.read_bytes()
    elif isinstance(svg_source, str):
        p = Path(svg_source)
        svg_bytes = p.read_bytes() if ("\n" not in svg_source and p.is_file()) else svg_source.encode("utf-8")
    else:
        svg_bytes = svg_source

    svg_doc = pymupdf.open(stream=svg_bytes, filetype="svg")
    try:
        pdf_bytes = svg_doc.convert_to_pdf()
    finally:
        svg_doc.close()

    pdf_doc = pymupdf.open("pdf", pdf_bytes)
    # Normalize all content streams (page + Form XObjects) from RGB to CMYK
    for xref in range(1, pdf_doc.xref_length()):
        if not pdf_doc.xref_is_stream(xref):
            continue
        try:
            obj = pdf_doc.xref_object(xref, compressed=False)
            if "/Subtype /Image" in obj or "/Subtype/Image" in obj:
                continue
            raw = pdf_doc.xref_stream(xref)
            if not raw:
                continue
            updated = convert_stream_rgb_to_cmyk(raw, force_k100=force_k100)
            if updated != raw:
                pdf_doc.update_stream(xref, updated)
        except Exception:
            continue

    # Compute tight visual bbox across all vector paths on page 0
    page0 = pdf_doc[0]
    visual_bbox: Optional[pymupdf.Rect] = None
    for d in page0.get_drawings():
        r = d.get("rect")
        if r and not r.is_empty:
            visual_bbox = r if visual_bbox is None else (visual_bbox | r)

    if visual_bbox is None or visual_bbox.is_empty:
        visual_bbox = page0.rect
    else:
        # Clamp strictly within page rect and add tiny 0.05pt anti-clipping margin
        margin = 0.05
        visual_bbox = pymupdf.Rect(
            max(page0.rect.x0, visual_bbox.x0 - margin),
            max(page0.rect.y0, visual_bbox.y0 - margin),
            min(page0.rect.x1, visual_bbox.x1 + margin),
            min(page0.rect.y1, visual_bbox.y1 + margin),
        )

    return pdf_doc, visual_bbox


def place_svg_k100(
    target_page: pymupdf.Page,
    target_rect: Union[pymupdf.Rect, Tuple[float, float, float, float]],
    svg_source: Union[Path, str, bytes],
    force_k100: bool = True,
    keep_proportion: bool = True,
    rotate: int = 0,
    tight_crop: bool = True,
) -> pymupdf.Rect:
    """
    Places an SVG as a pure CMYK vector Form XObject into `target_rect` on `target_page`.
    Uses tight visual_bbox clipping (without emitting `re W n` masks) so padded 24x24 icons
    fill `target_rect` accurately.
    """
    rect = pymupdf.Rect(target_rect)
    icon_pdf, visual_bbox = svg_to_cmyk_pdf(svg_source, force_k100=force_k100)
    try:
        clip = visual_bbox if tight_crop else icon_pdf[0].rect
        target_page.show_pdf_page(
            rect,
            icon_pdf,
            0,
            clip=clip,
            keep_proportion=keep_proportion,
            rotate=rotate,
        )
    finally:
        icon_pdf.close()
    return rect


def remove_rasters_inplace(
    page: pymupdf.Page,
    bboxes: Iterable[Union[pymupdf.Rect, Tuple[float, float, float, float], List[float]]],
    pad_pt: float = 0.25,
) -> int:
    """
    Removes ONLY raster images overlapping `bboxes` on `page` (including images nested inside
    Form XObjects and their /SMask alpha channels), while preserving 100% of vector graphics
    and text. Never uses `delete_image()`.
    """
    count = 0
    for b in bboxes:
        r = pymupdf.Rect(b)
        if r.is_empty:
            continue
        expanded = pymupdf.Rect(r.x0 - pad_pt, r.y0 - pad_pt, r.x1 + pad_pt, r.y1 + pad_pt)
        page.add_redact_annot(expanded, fill=None)
        count += 1

    if count > 0:
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
            text=pymupdf.PDF_REDACT_TEXT_NONE,
        )
    return count


def sanitize_capheight_inplace(doc: pymupdf.Document) -> int:
    """Ensures every /FontDescriptor contains /CapHeight so CorelDRAW imports cleanly."""
    fixed = 0
    for xref in range(1, doc.xref_length()):
        try:
            obj = doc.xref_object(xref, compressed=False)
            if "/Type /FontDescriptor" in obj and "/CapHeight" not in obj:
                ascent_type, ascent_val = doc.xref_get_key(xref, "Ascent")
                cap_h = ascent_val if (ascent_type in ("int", "float") and ascent_val) else "700"
                doc.xref_set_key(xref, "CapHeight", str(cap_h))
                fixed += 1
        except Exception:
            continue
    return fixed


def finalize_pdf_for_print(doc: pymupdf.Document, output_path: Union[Path, str]) -> Path:
    """Subsets fonts, fixes /CapHeight for CorelDRAW, garbage-collects dead xrefs, and saves."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc.subset_fonts()
    except Exception:
        pass
    sanitize_capheight_inplace(doc)
    doc.save(str(out), garbage=4, deflate=True)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert an SVG file to a tight-cropped CMYK K100 PDF.")
    parser.add_argument("svg", type=Path, help="Input SVG file path")
    parser.add_argument("--out", type=Path, required=True, help="Output PDF path")
    parser.add_argument("--preserve-color", action="store_true", help="Convert colors to CMYK instead of K100")
    args = parser.parse_args()

    pdf_doc, vbbox = svg_to_cmyk_pdf(args.svg, force_k100=not args.preserve_color)
    try:
        out_doc = pymupdf.open()
        try:
            p = out_doc.new_page(width=vbbox.width, height=vbbox.height)
            p.show_pdf_page(p.rect, pdf_doc, 0, clip=vbbox)
            finalize_pdf_for_print(out_doc, args.out)
        finally:
            out_doc.close()
        print(f"Saved CMYK vector PDF ({vbbox.width:.2f}x{vbbox.height:.2f} pt) -> {args.out}")
    finally:
        pdf_doc.close()


if __name__ == "__main__":
    main()
