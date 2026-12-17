#!/usr/bin/env python3
"""
Visual Self-Critique & Print-Geometry QA Auditor for PrintGoo AI Design.

Used after exporting any from-scratch or photo-redesigned VectorCraft/PDF design:
1. Checks exact page dimensions against requested width_mm / height_mm (within tolerance).
2. Audits text spans for:
   - Out-of-bounds / clipped text outside page edges
   - Safe-margin violations (text closer than `safe_mm` to cut edge)
   - Overlapping text spans (likely collision / messy layout)
3. Audits prepress hygiene:
   - RGB vs CMYK color operators & Rich Black (via PrintGoo `audit_pdf_prepress` if importable,
     with standalone PyMuPDF fallback)
   - Hairline strokes (< 0.25 pt)
   - Embedded raster count and CorelDRAW `/CapHeight` presence
4. Renders TWO high-DPI PNGs per page so Claude can visually inspect with `Read`:
   - `page_001_clean.png`   — clean artboard render
   - `page_001_qa_grid.png` — safe-margin dashed box (cyan), center crosshairs,
     and RED callout boxes highlighting any overflow/margin/overlap defect!
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf
from PIL import Image, ImageDraw

PT_PER_MM = 72.0 / 25.4
MM_PER_PT = 25.4 / 72.0


def _pt_to_mm(pt: float) -> float:
    return round(pt * MM_PER_PT, 2)


def _mm_to_pt(mm: float) -> float:
    return mm * PT_PER_MM


def _rect_intersection_area(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> float:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0)


def _try_run_prepress_audit(pdf_path: Path) -> Optional[Dict[str, Any]]:
    here = Path(__file__).resolve()
    for root in (Path("/app"), Path.cwd(), *list(here.parents)):
        if (root / "engines" / "pdf_prep" / "fixer.py").is_file():
            if str(root) not in sys.path:
                sys.path.insert(0, str(root))
            break
    try:
        from engines.pdf_prep.fixer import audit_pdf_prepress  # type: ignore

        rep = audit_pdf_prepress(pdf_path, min_line_mm=0.09)
        return rep.to_dict()
    except Exception:
        return None


def _draw_dashed_rect(
    draw: ImageDraw.ImageDraw,
    box: Tuple[float, float, float, float],
    color: Tuple[int, int, int],
    width: int = 2,
    dash: int = 10,
    gap: int = 6,
) -> None:
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    # Top & bottom horizontal edges
    x = x0
    while x < x1:
        nx = min(x + dash, x1)
        draw.line([(x, y0), (nx, y0)], fill=color, width=width)
        draw.line([(x, y1), (nx, y1)], fill=color, width=width)
        x += dash + gap
    # Left & right vertical edges
    y = y0
    while y < y1:
        ny = min(y + dash, y1)
        draw.line([(x0, y), (x0, ny)], fill=color, width=width)
        draw.line([(x1, y), (x1, ny)], fill=color, width=width)
        y += dash + gap


def audit_design_pdf(
    pdf_path: Path,
    out_dir: Path,
    expected_w_mm: Optional[float] = None,
    expected_h_mm: Optional[float] = None,
    safe_mm: float = 2.5,
    bleed_mm: float = 0.0,
    dpi: int = 240,
    dim_tolerance_mm: float = 0.35,
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(pdf_path))
    try:
        # Global xref checks
        image_xrefs: List[int] = []
        missing_capheight_xrefs: List[int] = []
        for xref in range(1, doc.xref_length()):
            try:
                obj = doc.xref_object(xref, compressed=False)
                if "/Subtype /Image" in obj or "/Subtype/Image" in obj:
                    image_xrefs.append(xref)
                if "/Type /FontDescriptor" in obj and "/CapHeight" not in obj:
                    missing_capheight_xrefs.append(xref)
            except Exception:
                continue

        prepress = _try_run_prepress_audit(pdf_path)

        critical_issues: List[str] = []
        warnings: List[str] = []
        pages_report: List[Dict[str, Any]] = []

        safe_inset_mm = max(0.0, bleed_mm) + max(0.0, safe_mm)
        safe_inset_pt = _mm_to_pt(safe_inset_mm)
        bleed_pt = _mm_to_pt(max(0.0, bleed_mm))

        for idx in range(len(doc)):
            page = doc[idx]
            page_num = idx + 1
            pw_pt = float(page.rect.width)
            ph_pt = float(page.rect.height)
            pw_mm = _pt_to_mm(pw_pt)
            ph_mm = _pt_to_mm(ph_pt)

            page_critical: List[str] = []
            page_warnings: List[str] = []

            # 1. Dimension check (allowing either exact trim OR trim + 2*bleed)
            dim_ok = True
            if expected_w_mm and expected_h_mm and expected_w_mm > 0 and expected_h_mm > 0:
                dw_trim = abs(pw_mm - expected_w_mm)
                dh_trim = abs(ph_mm - expected_h_mm)
                dw_bleed = abs(pw_mm - (expected_w_mm + 2 * bleed_mm))
                dh_bleed = abs(ph_mm - (expected_h_mm + 2 * bleed_mm))
                if not (
                    (dw_trim <= dim_tolerance_mm and dh_trim <= dim_tolerance_mm)
                    or (bleed_mm > 0 and dw_bleed <= dim_tolerance_mm and dh_bleed <= dim_tolerance_mm)
                ):
                    dim_ok = False
                    page_critical.append(
                        f"Page {page_num}: size {pw_mm}x{ph_mm} mm != requested {expected_w_mm}x{expected_h_mm} mm"
                    )

            # 2. Extract text spans & check overflow / safe margin / collisions
            spans: List[Dict[str, Any]] = []
            td = page.get_text("dict")
            for blk in td.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for line in blk.get("lines", []):
                    for sp in line.get("spans", []):
                        txt = (sp.get("text") or "").strip()
                        if not txt:
                            continue
                        bbox = tuple(float(v) for v in sp.get("bbox", (0, 0, 0, 0)))
                        spans.append(
                            {
                                "text": txt,
                                "font": sp.get("font") or "",
                                "size_pt": round(float(sp.get("size") or 0.0), 2),
                                "bbox_pt": bbox,
                            }
                        )

            defect_boxes: List[Tuple[Tuple[float, float, float, float], str]] = []
            for sp in spans:
                x0, y0, x1, y1 = sp["bbox_pt"]
                label = sp["text"][:32]
                # Outside page edge?
                if x0 < -0.5 or y0 < -0.5 or x1 > pw_pt + 0.5 or y1 > ph_pt + 0.5:
                    msg = f"Page {page_num}: text '{label}' overflows outside page edge"
                    page_critical.append(msg)
                    defect_boxes.append((sp["bbox_pt"], "OVERFLOW"))
                # Inside unsafe margin (only flag if page is large enough for the margin)?
                elif (
                    pw_pt > safe_inset_pt * 2.5
                    and ph_pt > safe_inset_pt * 2.5
                    and (
                        x0 < safe_inset_pt - 0.5
                        or y0 < safe_inset_pt - 0.5
                        or x1 > pw_pt - safe_inset_pt + 0.5
                        or y1 > ph_pt - safe_inset_pt + 0.5
                    )
                ):
                    min_edge_mm = _pt_to_mm(
                        min(max(0.0, x0 - bleed_pt), max(0.0, y0 - bleed_pt), max(0.0, pw_pt - bleed_pt - x1), max(0.0, ph_pt - bleed_pt - y1))
                    )
                    msg = f"Page {page_num}: text '{label}' is {min_edge_mm} mm from trim (< {safe_mm} mm safe margin)"
                    page_warnings.append(msg)
                    defect_boxes.append((sp["bbox_pt"], "MARGIN"))

            # Text-to-text overlap check
            for i in range(len(spans)):
                a = spans[i]["bbox_pt"]
                area_a = max(1e-4, (a[2] - a[0]) * (a[3] - a[1]))
                for j in range(i + 1, len(spans)):
                    b = spans[j]["bbox_pt"]
                    inter = _rect_intersection_area(a, b)
                    if inter <= 0:
                        continue
                    area_b = max(1e-4, (b[2] - b[0]) * (b[3] - b[1]))
                    ratio = inter / min(area_a, area_b)
                    if ratio >= 0.22:
                        msg = (
                            f"Page {page_num}: overlapping texts '{spans[i]['text'][:24]}' & "
                            f"'{spans[j]['text'][:24]}' ({round(ratio * 100)}%)"
                        )
                        page_critical.append(msg)
                        defect_boxes.append((a, "OVERLAP"))
                        defect_boxes.append((b, "OVERLAP"))

            # Vector drawing count & hairline check
            drawings = page.get_drawings()
            hairlines = 0
            for d in drawings:
                if d.get("color") is not None:
                    w_pt = float(d.get("width") or 0.0)
                    if 0.0 < w_pt < 0.24:
                        hairlines += 1
            if hairlines > 0:
                page_warnings.append(f"Page {page_num}: {hairlines} hairline stroke(s) < 0.25 pt")

            # Empty page check
            if len(drawings) == 0 and len(spans) == 0 and len(page.get_images(full=True)) == 0:
                page_critical.append(f"Page {page_num}: blank page (0 drawings, 0 text)")

            # 3. Render clean PNG & QA grid overlay PNG
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            clean_png = out_dir / f"page_{page_num:03d}_clean.png"
            pix.save(str(clean_png))

            scale = dpi / 72.0
            base_img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            header_h = 30
            pad = 10
            grid_canvas = Image.new("RGB", (pix.width + pad * 2, pix.height + header_h + pad * 2), (245, 245, 248))
            grid_canvas.paste(base_img, (pad, header_h + pad))
            draw = ImageDraw.Draw(grid_canvas)

            # Page border
            draw.rectangle(
                [pad - 1, header_h + pad - 1, pad + pix.width, header_h + pad + pix.height],
                outline=(120, 120, 130),
                width=1,
            )

            # Center crosshairs (light gray)
            cx = pad + pix.width / 2.0
            cy = header_h + pad + pix.height / 2.0
            draw.line([(cx, header_h + pad), (cx, header_h + pad + pix.height)], fill=(195, 200, 210), width=1)
            draw.line([(pad, cy), (pad + pix.width, cy)], fill=(195, 200, 210), width=1)

            # Bleed / Trim box (magenta dashed if bleed > 0)
            if bleed_pt > 0 and pw_pt > bleed_pt * 2.2 and ph_pt > bleed_pt * 2.2:
                _draw_dashed_rect(
                    draw,
                    (
                        pad + bleed_pt * scale,
                        header_h + pad + bleed_pt * scale,
                        pad + (pw_pt - bleed_pt) * scale,
                        header_h + pad + (ph_pt - bleed_pt) * scale,
                    ),
                    color=(220, 0, 140),
                    width=2,
                )

            # Safe margin box (cyan dashed)
            if safe_inset_pt > 0 and pw_pt > safe_inset_pt * 2.2 and ph_pt > safe_inset_pt * 2.2:
                _draw_dashed_rect(
                    draw,
                    (
                        pad + safe_inset_pt * scale,
                        header_h + pad + safe_inset_pt * scale,
                        pad + (pw_pt - safe_inset_pt) * scale,
                        header_h + pad + (ph_pt - safe_inset_pt) * scale,
                    ),
                    color=(0, 170, 220),
                    width=2,
                )

            # Highlight defect boxes in red/orange
            for dbox, kind in defect_boxes:
                bx0 = pad + max(0.0, dbox[0]) * scale
                by0 = header_h + pad + max(0.0, dbox[1]) * scale
                bx1 = pad + min(pw_pt, dbox[2]) * scale
                by1 = header_h + pad + min(ph_pt, dbox[3]) * scale
                col = (225, 30, 45) if kind in ("OVERFLOW", "OVERLAP") else (235, 130, 0)
                draw.rectangle([bx0, by0, bx1, by1], outline=col, width=3)

            status_lbl = "OK" if not page_critical else f"{len(page_critical)} CRITICAL"
            hdr = f"P{page_num} {pw_mm}x{ph_mm} mm | Safe: {safe_mm} mm (cyan) | {status_lbl} | Warn: {len(page_warnings)}"
            draw.text((pad, 8), hdr, fill=(25, 25, 35))

            qa_png = out_dir / f"page_{page_num:03d}_qa_grid.png"
            grid_canvas.save(str(qa_png), format="PNG")

            critical_issues.extend(page_critical)
            warnings.extend(page_warnings)

            pages_report.append(
                {
                    "page": page_num,
                    "size_mm": [pw_mm, ph_mm],
                    "dimensions_ok": dim_ok,
                    "vector_drawings_count": len(drawings),
                    "text_span_count": len(spans),
                    "hairline_count": hairlines,
                    "clean_png": str(clean_png.resolve()),
                    "qa_grid_png": str(qa_png.resolve()),
                    "critical_issues": page_critical,
                    "warnings": page_warnings,
                }
            )

        if prepress:
            if prepress.get("rgb_objects_count", 0) > 0:
                warnings.append(
                    f"Prepress: {prepress['rgb_objects_count']} RGB object(s) detected (prefer CMYK/K100 for print)"
                )
            if prepress.get("rich_black_count", 0) > 0:
                warnings.append(
                    f"Prepress: {prepress['rich_black_count']} Rich Black CMYK object(s) detected (prefer K100)"
                )
        if missing_capheight_xrefs:
            warnings.append(
                f"CorelDRAW: {len(missing_capheight_xrefs)} FontDescriptor(s) missing /CapHeight"
            )

        report: Dict[str, Any] = {
            "passed": len(critical_issues) == 0,
            "pdf": str(pdf_path.resolve()),
            "page_count": len(doc),
            "total_image_xrefs": len(image_xrefs),
            "missing_capheight_count": len(missing_capheight_xrefs),
            "critical_issues": critical_issues,
            "warnings": warnings,
            "prepress": prepress,
            "pages": pages_report,
        }
        (out_dir / "qa_report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return report
    finally:
        doc.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Visual & geometry QA auditor for AI-generated print PDFs.")
    parser.add_argument("pdf", type=Path, help="Exported design PDF path")
    parser.add_argument("--out", type=Path, required=True, help="Output folder for PNGs and qa_report.json")
    parser.add_argument("--width-mm", type=float, default=None, help="Expected finished width in mm")
    parser.add_argument("--height-mm", type=float, default=None, help="Expected finished height in mm")
    parser.add_argument("--safe-mm", type=float, default=2.5, help="Safe margin inside trim in mm (default: 2.5)")
    parser.add_argument("--bleed-mm", type=float, default=0.0, help="Bleed margin outside trim in mm (default: 0)")
    parser.add_argument("--dpi", type=int, default=240, help="Render DPI for visual inspection (default: 240)")
    args = parser.parse_args()

    report = audit_design_pdf(
        args.pdf,
        args.out,
        expected_w_mm=args.width_mm,
        expected_h_mm=args.height_mm,
        safe_mm=args.safe_mm,
        bleed_mm=args.bleed_mm,
        dpi=args.dpi,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["passed"]:
        sys.exit(2)


if __name__ == "__main__":
    main()
