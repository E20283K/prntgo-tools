"""
PDF Page Organizer & Vector Transform Engine (Milestone 1B).

Performs 100% vector page-level prepress operations without rasterization:
- Bake rotation (0°/90°/180°/270°) into upright MediaBox `(0, 0, W, H)`.
- Mirror / Flip horizontally (`Mirror X` — flexo/thermal transfer film) and vertically (`Mirror Y`).
- Duplicate / Repeat pages by copy count (tiraj ratio).
- Reorder, delete, reverse, split even/odd, and Front+Back interleave.
- Strips wrapper `re W n` clipping masks so CorelDRAW and Val Montaji read clean vectors.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import pymupdf

from engines.label_resizer.resizer_engine import (
    ensure_font_cap_height,
    strip_clip_paths_from_stream,
)


@dataclass
class PageTransformItem:
    pdf_path: Path
    page_index: int = 0
    rotation: int = 0  # 0 | 90 | 180 | 270 clockwise
    flip_h: bool = False  # Mirror X
    flip_v: bool = False  # Mirror Y
    copies: int = 1
    label: str = ""


def normalize_rotation(rot: int) -> int:
    r = int(rot or 0) % 360
    if r not in (0, 90, 180, 270):
        r = round(r / 90.0) * 90 % 360
    return r


def transform_page_to_doc(
    pdf_path: Path | str,
    page_index: int = 0,
    rotation: int = 0,
    flip_h: bool = False,
    flip_v: bool = False,
) -> pymupdf.Document:
    """
    Produces a standalone 1-page 100% vector PDF with rotation baked into upright
    coordinates and optional horizontal/vertical mirror applied via exact PDF `cm` matrix.
    """
    rot = normalize_rotation(rotation)
    src_doc = pymupdf.open(str(pdf_path))
    try:
        if page_index < 0 or page_index >= len(src_doc):
            raise ValueError(f"Sahifa topilmadi: {page_index + 1}")

        src_page = src_doc[page_index]
        orig_w = float(src_page.rect.width)
        orig_h = float(src_page.rect.height)
        out_w, out_h = (orig_h, orig_w) if rot in (90, 270) else (orig_w, orig_h)

        # Check if we can copy cleanly without show_pdf_page (no rotation, no flip, already normalized)
        src_crop = src_page.cropbox if not src_page.cropbox.is_empty else src_page.mediabox
        already_upright = (
            rot == 0
            and not flip_h
            and not flip_v
            and (src_page.rotation % 360) == 0
            and abs(src_crop.x0) < 0.05
            and abs(src_crop.y0) < 0.05
            and abs(src_crop.width - src_page.mediabox.width) < 0.2
            and abs(src_crop.height - src_page.mediabox.height) < 0.2
        )

        out_doc = pymupdf.open()
        if already_upright:
            out_doc.insert_pdf(src_doc, from_page=page_index, to_page=page_index)
            page = out_doc[0]
        else:
            page = out_doc.new_page(width=out_w, height=out_h)
            page.show_pdf_page(
                pymupdf.Rect(0.0, 0.0, out_w, out_h),
                src_doc,
                page_index,
                rotate=rot,
                keep_proportion=False,
            )
            page.clean_contents()
            xrefs = page.get_contents()
            if xrefs:
                raw_stream = page.read_contents()
                clean_stream = strip_clip_paths_from_stream(raw_stream)
                if flip_h or flip_v:
                    sx = -1.0 if flip_h else 1.0
                    tx = out_w if flip_h else 0.0
                    sy = -1.0 if flip_v else 1.0
                    ty = out_h if flip_v else 0.0
                    body = clean_stream.decode("latin1")
                    wrapped = f"q {sx:g} 0 0 {sy:g} {tx:.4f} {ty:.4f} cm\n{body}\nQ\n"
                    clean_stream = wrapped.encode("latin1")
                out_doc.update_stream(xrefs[0], clean_stream)

        norm_rect = pymupdf.Rect(0.0, 0.0, out_w, out_h)
        page.set_mediabox(norm_rect)
        mb = page.mediabox
        page.set_cropbox(mb)
        try:
            page.set_trimbox(mb)
        except Exception:
            pass

        ensure_font_cap_height(out_doc)
        compact = out_doc.tobytes(garbage=3, deflate=True)
        out_doc.close()
        return pymupdf.open("pdf", compact)
    finally:
        src_doc.close()


def interleave_items(
    fronts: List[PageTransformItem],
    backs: List[PageTransformItem],
    reverse_backs: bool = False,
) -> List[PageTransformItem]:
    """Interleaves Front and Back page lists: `[F1, B1, F2, B2, ...]`."""
    b_list = list(reversed(backs)) if reverse_backs else list(backs)
    result: List[PageTransformItem] = []
    max_len = max(len(fronts), len(b_list))
    for i in range(max_len):
        if i < len(fronts):
            result.append(fronts[i])
        if i < len(b_list):
            result.append(b_list[i])
    return result


def build_organized_pdfs(
    items: List[PageTransformItem],
) -> Tuple[pymupdf.Document, List[Tuple[PageTransformItem, pymupdf.Document]]]:
    """
    Transforms all items into clean 1-page docs and composes a merged document
    respecting each item's `copies` count. Caller is responsible for closing returned docs.
    """
    if not items:
        raise ValueError("Kamida bitta sahifa bo'lishi kerak.")

    merged = pymupdf.open()
    singles: List[Tuple[PageTransformItem, pymupdf.Document]] = []

    for item in items:
        copies = max(1, min(200, int(item.copies or 1)))
        one_doc = transform_page_to_doc(
            pdf_path=item.pdf_path,
            page_index=item.page_index,
            rotation=item.rotation,
            flip_h=item.flip_h,
            flip_v=item.flip_v,
        )
        singles.append((item, one_doc))
        for _ in range(copies):
            merged.insert_pdf(one_doc)

    return merged, singles
