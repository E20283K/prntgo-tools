#!/usr/bin/env python3
"""
Mandatory Verification Gate for PrintGoo pdf-vector-rebuilder skill.

Checks:
1. ZERO embedded raster images across every page AND across all PDF xrefs (`/Subtype /Image`).
2. Exact page count and exact page dimensions match original PDF (<= 0.15 mm tolerance).
3. PrintGoo `PreflightChecker` audit (CMYK vs RGB, unembedded fonts, spot colors).
4. CorelDRAW `/CapHeight` presence on all `/FontDescriptor` objects.
5. Side-by-side visual comparison PNGs (`original | rebuilt | diff`) + pixel similarity stats
   for every page so Claude can visually verify with `Read`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pymupdf
from PIL import Image, ImageChops, ImageDraw

PT_PER_MM = 72.0 / 25.4


def _pt_to_mm(pt: float) -> float:
    return round(pt / PT_PER_MM, 2)


def _try_run_preflight(pdf_path: Path) -> Optional[Dict[str, Any]]:
    """Run PrintGoo's built-in PreflightChecker if the repo root is importable."""
    here = Path(__file__).resolve()
    candidates = [Path("/app"), Path.cwd(), *list(here.parents)]
    for root in candidates:
        print_imp_dir = root / "engines" / "print_imp"
        if (print_imp_dir / "imposition" / "preflight.py").is_file():
            if str(print_imp_dir) not in sys.path:
                sys.path.insert(0, str(print_imp_dir))
            break
    try:
        from imposition.preflight import PreflightChecker  # type: ignore

        checker = PreflightChecker()
        res = checker.check_pdf(str(pdf_path))
        return {
            "has_rgb": getattr(res, "has_rgb", None),
            "has_cmyk": getattr(res, "has_cmyk", None),
            "colors": [
                getattr(c, "name", str(c)) for c in (getattr(res, "colors", []) or [])
            ],
            "issues": [
                {
                    "severity": getattr(i, "severity", ""),
                    "category": getattr(i, "category", ""),
                    "message": getattr(i, "message", ""),
                    "details": getattr(i, "details", ""),
                }
                for i in (getattr(res, "issues", []) or [])
            ],
        }
    except Exception:
        return None


def _render_compare_png(
    orig_page: pymupdf.Page,
    rebuilt_page: pymupdf.Page,
    out_png: Path,
    dpi: int = 150,
) -> Dict[str, Any]:
    p1 = orig_page.get_pixmap(dpi=dpi, alpha=False)
    p2 = rebuilt_page.get_pixmap(dpi=dpi, alpha=False)

    img1 = Image.frombytes("RGB", (p1.width, p1.height), p1.samples)
    img2 = Image.frombytes("RGB", (p2.width, p2.height), p2.samples)

    if img2.size != img1.size:
        img2_cmp = img2.resize(img1.size, Image.Resampling.BILINEAR)
    else:
        img2_cmp = img2

    diff = ImageChops.difference(img1, img2_cmp)
    diff_gray = diff.convert("L")
    hist = diff_gray.histogram()
    total_px = max(1, img1.width * img1.height)
    weighted_sum = sum(i * c for i, c in enumerate(hist))
    mean_abs_diff = round(weighted_sum / total_px, 3)
    changed_px = sum(hist[25:])  # pixels differing by >= 25/255
    pct_changed = round(100.0 * changed_px / total_px, 3)

    # Highlight diff in bright red on white background for instant visual review
    diff_vis = Image.new("RGB", img1.size, (255, 255, 255))
    dg_px = diff_gray.load()
    dv_px = diff_vis.load()
    for y in range(img1.height):
        for x in range(img1.width):
            v = dg_px[x, y]
            if v >= 16:
                strength = min(255, v * 3)
                dv_px[x, y] = (255, 255 - strength, 255 - strength)

    # Build 3-panel strip: ORIGINAL | REBUILT | DIFF
    pad = 12
    header_h = 26
    canvas_w = img1.width * 3 + pad * 4
    canvas_h = img1.height + header_h + pad * 2
    canvas = Image.new("RGB", (canvas_w, canvas_h), (240, 240, 240))
    draw = ImageDraw.Draw(canvas)

    panels = [
        ("ORIGINAL", img1, pad),
        ("REBUILT (100% VECTOR)", img2_cmp, pad * 2 + img1.width),
        (f"DIFF (changed {pct_changed:.2f}%)", diff_vis, pad * 3 + img1.width * 2),
    ]
    for label, im, x_off in panels:
        draw.text((x_off, 6), label, fill=(20, 20, 20))
        canvas.paste(im, (x_off, header_h))
        draw.rectangle(
            [x_off - 1, header_h - 1, x_off + im.width, header_h + im.height],
            outline=(160, 160, 160),
            width=1,
        )

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_png), format="PNG")
    return {
        "compare_png": str(out_png.resolve()),
        "mean_abs_diff": mean_abs_diff,
        "pct_changed_pixels": pct_changed,
    }


def verify_rebuilt_pdf(
    original_pdf: Path,
    rebuilt_pdf: Path,
    out_dir: Path,
    dim_tolerance_mm: float = 0.15,
    dpi: int = 150,
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)

    orig_doc = pymupdf.open(str(original_pdf))
    rebuilt_doc = pymupdf.open(str(rebuilt_pdf))
    try:
        # 1. Global xref scan for ANY /Subtype /Image
        image_xrefs: List[int] = []
        missing_capheight_xrefs: List[int] = []
        for xref in range(1, rebuilt_doc.xref_length()):
            try:
                obj = rebuilt_doc.xref_object(xref, compressed=False)
                if "/Subtype /Image" in obj or "/Subtype/Image" in obj:
                    image_xrefs.append(xref)
                if "/Type /FontDescriptor" in obj and "/CapHeight" not in obj:
                    missing_capheight_xrefs.append(xref)
            except Exception:
                continue

        # 2. Per-page checks & visual diffs
        page_count_match = len(orig_doc) == len(rebuilt_doc)
        pages_check: List[Dict[str, Any]] = []
        total_page_images = 0
        all_dims_match = page_count_match

        for idx in range(len(rebuilt_doc)):
            rp = rebuilt_doc[idx]
            p_imgs = rp.get_images(full=True)
            total_page_images += len(p_imgs)
            rw_mm = _pt_to_mm(float(rp.rect.width))
            rh_mm = _pt_to_mm(float(rp.rect.height))

            page_entry: Dict[str, Any] = {
                "page": idx + 1,
                "rebuilt_size_mm": [rw_mm, rh_mm],
                "page_images_count": len(p_imgs),
                "vector_drawings_count": len(rp.get_drawings()),
            }

            if idx < len(orig_doc):
                op = orig_doc[idx]
                ow_mm = _pt_to_mm(float(op.rect.width))
                oh_mm = _pt_to_mm(float(op.rect.height))
                dw = round(abs(rw_mm - ow_mm), 3)
                dh = round(abs(rh_mm - oh_mm), 3)
                dim_ok = dw <= dim_tolerance_mm and dh <= dim_tolerance_mm
                if not dim_ok:
                    all_dims_match = False
                page_entry["original_size_mm"] = [ow_mm, oh_mm]
                page_entry["delta_mm"] = [dw, dh]
                page_entry["dimensions_match"] = dim_ok

                cmp_info = _render_compare_png(
                    op,
                    rp,
                    out_dir / f"compare_page_{idx + 1:03d}.png",
                    dpi=dpi,
                )
                page_entry.update(cmp_info)
            else:
                page_entry["dimensions_match"] = False
                all_dims_match = False

            pages_check.append(page_entry)

        preflight = _try_run_preflight(rebuilt_pdf)

        passed = (
            len(image_xrefs) == 0
            and total_page_images == 0
            and page_count_match
            and all_dims_match
            and len(missing_capheight_xrefs) == 0
        )

        report: Dict[str, Any] = {
            "passed": passed,
            "original_pdf": str(original_pdf.resolve()),
            "rebuilt_pdf": str(rebuilt_pdf.resolve()),
            "original_pages": len(orig_doc),
            "rebuilt_pages": len(rebuilt_doc),
            "page_count_match": page_count_match,
            "dimensions_match": all_dims_match,
            "total_image_xrefs": len(image_xrefs),
            "image_xrefs": image_xrefs,
            "total_page_images": total_page_images,
            "missing_capheight_xrefs": missing_capheight_xrefs,
            "preflight": preflight,
            "pages": pages_check,
        }

        out_json = out_dir / "verify_report.json"
        out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return report
    finally:
        orig_doc.close()
        rebuilt_doc.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify a 100% vector rebuilt PDF against the original PDF.")
    parser.add_argument("original_pdf", type=Path, help="Original input PDF")
    parser.add_argument("rebuilt_pdf", type=Path, help="Rebuilt 100% vector output PDF")
    parser.add_argument("--out", type=Path, required=True, help="Output verification directory")
    parser.add_argument("--dpi", type=int, default=150, help="Comparison render DPI (default: 150)")
    args = parser.parse_args()

    report = verify_rebuilt_pdf(args.original_pdf, args.rebuilt_pdf, args.out, dpi=args.dpi)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["passed"]:
        sys.exit(2)


if __name__ == "__main__":
    main()
