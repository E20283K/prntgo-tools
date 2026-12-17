#!/usr/bin/env python3
"""
Deterministic PDF Inspector for PrintGoo pdf-vector-rebuilder skill.

Audits every page of a mixed vector+raster PDF:
- Exact MediaBox / CropBox / TrimBox dimensions (pt & mm)
- Vector drawing count, text span count, font inventory
- All embedded raster placements (including rasters nested inside Form XObjects)
- Deduplicated unique raster xrefs exported as SMask-composited PNGs
- Automatic horizontal sub-icon strip detection (e.g. 5 textile care icons in 1 raster)
- 180 DPI page PNG renders for visual inspection via Read
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf
from PIL import Image

PT_PER_MM = 72.0 / 25.4


def _pt_to_mm(pt: float) -> float:
    return round(pt / PT_PER_MM, 2)


def _extract_composited_png(doc: pymupdf.Document, xref: int) -> Tuple[bytes, int, int, bool]:
    """
    Extract an image xref as PNG bytes, compositing any /SMask alpha channel onto
    a crisp white background so transparent black icons are clearly visible.
    """
    base = doc.extract_image(xref)
    if not base or not base.get("image"):
        raise ValueError(f"Could not extract image xref={xref}")

    smask_xref = int(base.get("smask") or 0)
    has_smask = smask_xref > 0

    img = Image.open(io.BytesIO(base["image"]))
    if has_smask:
        smask_info = doc.extract_image(smask_xref)
        if smask_info and smask_info.get("image"):
            mask = Image.open(io.BytesIO(smask_info["image"])).convert("L")
            if mask.size != img.size:
                mask = mask.resize(img.size, Image.Resampling.BILINEAR)
            rgb = img.convert("RGB")
            white = Image.new("RGB", rgb.size, (255, 255, 255))
            white.paste(rgb, mask=mask)
            img = white
        else:
            img = img.convert("RGB")
    elif img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        white = Image.new("RGB", rgba.size, (255, 255, 255))
        white.paste(rgba, mask=rgba.split()[-1])
        img = white
    elif img.mode != "RGB":
        img = img.convert("RGB")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), img.width, img.height, has_smask


def detect_horizontal_strip_boxes(png_bytes: bytes, min_items: int = 2) -> List[Dict[str, float]]:
    """
    Detects whether a raster image is a horizontal row of separate icons (e.g. 5 care symbols
    merged into a single wide raster). Returns normalized [0..1] sub-boxes for each icon if
    >= min_items well-separated components exist; otherwise returns [].
    """
    img = Image.open(io.BytesIO(png_bytes)).convert("L")
    w, h = img.size
    if w < 24 or h < 8 or (w / max(h, 1)) < 1.8:
        return []

    pixels = img.load()
    # Column-wise dark pixel count (threshold < 230)
    col_dark = [0] * w
    for x in range(w):
        cnt = 0
        for y in range(h):
            if pixels[x, y] < 230:
                cnt += 1
        col_dark[x] = cnt

    # Merge tiny 1-2px gaps inside a single icon (e.g. digits or thin strokes)
    gap_tol = max(2, int(round(h * 0.08)))
    segments: List[Tuple[int, int]] = []
    in_seg = False
    seg_start = 0
    zero_run = 0
    for x, cnt in enumerate(col_dark):
        if cnt > 0:
            if not in_seg:
                in_seg = True
                seg_start = x
            zero_run = 0
        else:
            if in_seg:
                zero_run += 1
                if zero_run > gap_tol:
                    seg_end = x - zero_run + 1
                    if (seg_end - seg_start) >= max(3, int(h * 0.25)):
                        segments.append((seg_start, seg_end))
                    in_seg = False
                    zero_run = 0
    if in_seg:
        seg_end = w - zero_run
        if (seg_end - seg_start) >= max(3, int(h * 0.25)):
            segments.append((seg_start, seg_end))

    if len(segments) < min_items:
        return []

    result: List[Dict[str, float]] = []
    for sx, ex in segments:
        # Find tight vertical bounds within [sx, ex)
        y0, y1 = h, 0
        for x in range(sx, ex):
            for y in range(h):
                if pixels[x, y] < 230:
                    if y < y0:
                        y0 = y
                    if y + 1 > y1:
                        y1 = y + 1
        if y1 <= y0:
            y0, y1 = 0, h
        result.append(
            {
                "nx0": round(sx / w, 4),
                "ny0": round(y0 / h, 4),
                "nx1": round(ex / w, 4),
                "ny1": round(y1 / h, 4),
            }
        )
    return result


def detect_vertical_strip_boxes(png_bytes: bytes, min_items: int = 2) -> List[Dict[str, float]]:
    """
    Detects whether a raster image is a vertical column of separate icons (e.g. 4-5 care symbols
    stacked vertically on a narrow satin label). Returns normalized [0..1] sub-boxes for each icon.
    """
    img = Image.open(io.BytesIO(png_bytes)).convert("L")
    w, h = img.size
    if h < 24 or w < 8 or (h / max(w, 1)) < 1.8:
        return []

    pixels = img.load()
    row_dark = [0] * h
    for y in range(h):
        cnt = 0
        for x in range(w):
            if pixels[x, y] < 230:
                cnt += 1
        row_dark[y] = cnt

    gap_tol = max(2, int(round(w * 0.08)))
    segments: List[Tuple[int, int]] = []
    in_seg = False
    seg_start = 0
    zero_run = 0
    for y, cnt in enumerate(row_dark):
        if cnt > 0:
            if not in_seg:
                in_seg = True
                seg_start = y
            zero_run = 0
        else:
            if in_seg:
                zero_run += 1
                if zero_run > gap_tol:
                    seg_end = y - zero_run + 1
                    if (seg_end - seg_start) >= max(3, int(w * 0.25)):
                        segments.append((seg_start, seg_end))
                    in_seg = False
                    zero_run = 0
    if in_seg:
        seg_end = h - zero_run
        if (seg_end - seg_start) >= max(3, int(w * 0.25)):
            segments.append((seg_start, seg_end))

    if len(segments) < min_items:
        return []

    result: List[Dict[str, float]] = []
    for sy, ey in segments:
        x0, x1 = w, 0
        for y in range(sy, ey):
            for x in range(w):
                if pixels[x, y] < 230:
                    if x < x0:
                        x0 = x
                    if x + 1 > x1:
                        x1 = x + 1
        if x1 <= x0:
            x0, x1 = 0, w
        result.append(
            {
                "nx0": round(x0 / w, 4),
                "ny0": round(sy / h, 4),
                "nx1": round(x1 / w, 4),
                "ny1": round(ey / h, 4),
            }
        )
    return result


def detect_icon_strip_boxes(png_bytes: bytes, min_items: int = 2) -> Tuple[Optional[str], List[Dict[str, float]]]:
    """Detects horizontal or vertical multi-icon strips and returns `(orientation, norm_boxes)`."""
    h_boxes = detect_horizontal_strip_boxes(png_bytes, min_items=min_items)
    if h_boxes:
        return "horizontal", h_boxes
    v_boxes = detect_vertical_strip_boxes(png_bytes, min_items=min_items)
    if v_boxes:
        return "vertical", v_boxes
    return None, []


def inspect_pdf(pdf_path: Path, out_dir: Path, dpi: int = 180) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = out_dir / "pages"
    rasters_dir = out_dir / "rasters"
    pages_dir.mkdir(parents=True, exist_ok=True)
    rasters_dir.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(str(pdf_path))
    try:
        # Also catalog all /Subtype /Image xrefs globally (catches hidden/Form-XObject images)
        all_image_xrefs: List[int] = []
        for xref in range(1, doc.xref_length()):
            try:
                obj = doc.xref_object(xref, compressed=False)
                if "/Subtype /Image" in obj or "/Subtype/Image" in obj:
                    all_image_xrefs.append(xref)
            except Exception:
                continue

        unique_rasters: Dict[str, Dict[str, Any]] = {}
        xref_to_key: Dict[int, str] = {}
        pages_report: List[Dict[str, Any]] = []

        for page_idx in range(len(doc)):
            page = doc[page_idx]
            page_num = page_idx + 1

            # Render reference PNG
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            page_png = pages_dir / f"page_{page_num:03d}.png"
            pix.save(str(page_png))

            rect = page.rect
            mbox = page.mediabox
            cbox = page.cropbox
            tbox = getattr(page, "trimbox", None)

            drawings = page.get_drawings()
            text_dict = page.get_text("dict")
            text_spans: List[Dict[str, Any]] = []
            for blk in text_dict.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for line in blk.get("lines", []):
                    for span in line.get("spans", []):
                        txt = (span.get("text") or "").strip()
                        if txt:
                            text_spans.append(
                                {
                                    "text": txt,
                                    "font": span.get("font"),
                                    "size": round(float(span.get("size", 0.0)), 2),
                                    "bbox": [round(float(v), 2) for v in span.get("bbox", [0, 0, 0, 0])],
                                }
                            )

            fonts_info = []
            for f in page.get_fonts(full=True):
                # (xref, ext, type, basefont, name, encoding, referencer)
                fonts_info.append(
                    {
                        "xref": f[0],
                        "ext": f[1],
                        "type": f[2],
                        "basefont": f[3],
                        "encoding": f[5],
                        "embedded": bool(f[1] and f[1] != "n/a"),
                    }
                )

            # Collect all raster placements on this page
            img_placements: List[Dict[str, Any]] = []
            img_infos = page.get_image_info(xrefs=True)
            for idx, info in enumerate(img_infos):
                xref = int(info.get("xref") or 0)
                bbox = [round(float(v), 3) for v in info.get("bbox", [0, 0, 0, 0])]
                bw = max(bbox[2] - bbox[0], 0.01)
                bh = max(bbox[3] - bbox[1], 0.01)
                px_w = int(info.get("width") or 0)
                px_h = int(info.get("height") or 0)
                eff_dpi_x = round(px_w / (bw / 72.0), 1) if px_w else 0.0
                eff_dpi_y = round(px_h / (bh / 72.0), 1) if px_h else 0.0

                raster_key = f"xref_{xref}" if xref > 0 else f"inline_p{page_num}_{idx}"
                if xref > 0 and xref not in xref_to_key:
                    try:
                        png_bytes, out_w, out_h, has_smask = _extract_composited_png(doc, xref)
                        sha = hashlib.sha256(png_bytes).hexdigest()[:12]
                        dedup_key = f"img_{sha}"
                        xref_to_key[xref] = dedup_key
                        if dedup_key not in unique_rasters:
                            crop_path = rasters_dir / f"{dedup_key}_xref{xref}.png"
                            crop_path.write_bytes(png_bytes)
                            strip_orient, strip_boxes = detect_icon_strip_boxes(png_bytes)
                            unique_rasters[dedup_key] = {
                                "key": dedup_key,
                                "xrefs": [xref],
                                "pixel_size": [out_w, out_h],
                                "has_smask": has_smask,
                                "preview_png": str(crop_path.resolve()),
                                "placement_count": 0,
                                "strip_orientation": strip_orient,
                                "strip_sub_boxes_norm": strip_boxes,
                            }
                        else:
                            if xref not in unique_rasters[dedup_key]["xrefs"]:
                                unique_rasters[dedup_key]["xrefs"].append(xref)
                    except Exception as exc:
                        # Fallback: clip from rendered page at 300 DPI
                        clip_rect = pymupdf.Rect(bbox)
                        cpix = page.get_pixmap(clip=clip_rect, dpi=300, alpha=False)
                        png_bytes = cpix.tobytes("png")
                        sha = hashlib.sha256(png_bytes).hexdigest()[:12]
                        dedup_key = f"clip_{sha}"
                        xref_to_key[xref] = dedup_key
                        if dedup_key not in unique_rasters:
                            crop_path = rasters_dir / f"{dedup_key}_xref{xref}.png"
                            crop_path.write_bytes(png_bytes)
                            strip_orient, strip_boxes = detect_icon_strip_boxes(png_bytes)
                            unique_rasters[dedup_key] = {
                                "key": dedup_key,
                                "xrefs": [xref],
                                "pixel_size": [cpix.width, cpix.height],
                                "has_smask": False,
                                "preview_png": str(crop_path.resolve()),
                                "placement_count": 0,
                                "strip_orientation": strip_orient,
                                "strip_sub_boxes_norm": strip_boxes,
                                "extract_note": str(exc),
                            }

                resolved_key = xref_to_key.get(xref, raster_key)
                if resolved_key in unique_rasters:
                    unique_rasters[resolved_key]["placement_count"] += 1

                # Compute exact PDF pt sub-boxes if this raster is a horizontal multi-icon strip
                strip_pdf_boxes: List[List[float]] = []
                if resolved_key in unique_rasters and unique_rasters[resolved_key]["strip_sub_boxes_norm"]:
                    x0, y0, x1, y1 = bbox
                    for sb in unique_rasters[resolved_key]["strip_sub_boxes_norm"]:
                        strip_pdf_boxes.append(
                            [
                                round(x0 + sb["nx0"] * (x1 - x0), 3),
                                round(y0 + sb["ny0"] * (y1 - y0), 3),
                                round(x0 + sb["nx1"] * (x1 - x0), 3),
                                round(y0 + sb["ny1"] * (y1 - y0), 3),
                            ]
                        )

                img_placements.append(
                    {
                        "index": idx,
                        "xref": xref,
                        "raster_key": resolved_key,
                        "bbox_pt": bbox,
                        "size_mm": [_pt_to_mm(bw), _pt_to_mm(bh)],
                        "pixel_size": [px_w, px_h],
                        "effective_dpi": [eff_dpi_x, eff_dpi_y],
                        "colorspace": info.get("cs-name") or info.get("colorspace"),
                        "strip_sub_boxes_pt": strip_pdf_boxes,
                    }
                )

            pages_report.append(
                {
                    "page": page_num,
                    "width_pt": round(float(rect.width), 4),
                    "height_pt": round(float(rect.height), 4),
                    "width_mm": _pt_to_mm(float(rect.width)),
                    "height_mm": _pt_to_mm(float(rect.height)),
                    "mediabox_pt": [round(float(v), 4) for v in mbox],
                    "cropbox_pt": [round(float(v), 4) for v in cbox],
                    "trimbox_pt": [round(float(v), 4) for v in tbox] if tbox else None,
                    "vector_drawing_count": len(drawings),
                    "text_span_count": len(text_spans),
                    "font_count": len(fonts_info),
                    "fonts": fonts_info,
                    "raster_placement_count": len(img_placements),
                    "raster_placements": img_placements,
                    "preview_png": str(page_png.resolve()),
                }
            )

        total_placements = sum(p["raster_placement_count"] for p in pages_report)
        total_vectors = sum(p["vector_drawing_count"] for p in pages_report)
        total_text = sum(p["text_span_count"] for p in pages_report)

        if total_placements == 0 and len(all_image_xrefs) == 0:
            recommended_mode = "already_vector"
        elif total_vectors > 0 or total_text > 0:
            recommended_mode = "in_place_surgery"
        else:
            recommended_mode = "full_programmatic_rebuild"

        report: Dict[str, Any] = {
            "input_pdf": str(pdf_path.resolve()),
            "page_count": len(doc),
            "total_image_xrefs_in_pdf": len(all_image_xrefs),
            "total_raster_placements": total_placements,
            "unique_raster_count": len(unique_rasters),
            "total_vector_drawings": total_vectors,
            "total_text_spans": total_text,
            "recommended_mode": recommended_mode,
            "unique_rasters": list(unique_rasters.values()),
            "pages": pages_report,
        }

        audit_json = out_dir / "audit.json"
        audit_json.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return report
    finally:
        doc.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect a mixed vector+raster PDF for 100% vector rebuilding.")
    parser.add_argument("pdf", type=Path, help="Input PDF file path")
    parser.add_argument("--out", type=Path, required=True, help="Output work directory for audit.json and PNGs")
    parser.add_argument("--dpi", type=int, default=180, help="Page reference render DPI (default: 180)")
    args = parser.parse_args()

    report = inspect_pdf(args.pdf, args.out, dpi=args.dpi)
    summary = {
        "audit_json": str((args.out / "audit.json").resolve()),
        "page_count": report["page_count"],
        "recommended_mode": report["recommended_mode"],
        "total_image_xrefs_in_pdf": report["total_image_xrefs_in_pdf"],
        "total_raster_placements": report["total_raster_placements"],
        "unique_raster_count": report["unique_raster_count"],
        "pages": [
            {
                "page": p["page"],
                "size_mm": [p["width_mm"], p["height_mm"]],
                "vectors": p["vector_drawing_count"],
                "texts": p["text_span_count"],
                "rasters": p["raster_placement_count"],
                "preview_png": p["preview_png"],
            }
            for p in report["pages"]
        ],
        "unique_rasters": [
            {
                "key": u["key"],
                "xrefs": u["xrefs"],
                "placement_count": u["placement_count"],
                "pixel_size": u["pixel_size"],
                "strip_orientation": u.get("strip_orientation"),
                "strip_icon_count": len(u["strip_sub_boxes_norm"]),
                "preview_png": u["preview_png"],
            }
            for u in report["unique_rasters"]
        ],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
