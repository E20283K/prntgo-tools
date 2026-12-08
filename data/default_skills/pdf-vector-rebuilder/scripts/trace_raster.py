#!/usr/bin/env python3
"""
Local Raster-to-Vector SVG Tracer for PrintGoo pdf-vector-rebuilder skill.

Use for custom brand wordmarks, stamps, and flat monochrome/logo rasters (NEVER for barcodes!).
Backend priority:
1. `potrace` CLI (installed in Docker; produces ultra-smooth Bezier curves for monochrome logos)
2. `vtracer` Python package (if installed; supports both color and monochrome tracing)
3. Pure-Python Pillow scanline-polygon fallback (zero external dependencies, always works)
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageFilter


def _prepare_monochrome_bmp(
    img_path: Path,
    bmp_path: Path,
    threshold: int = 180,
    upscale: int = 2,
    invert: bool = False,
) -> Tuple[int, int]:
    img = Image.open(img_path)
    # Composite alpha onto white
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        white = Image.new("RGB", rgba.size, (255, 255, 255))
        white.paste(rgba, mask=rgba.split()[-1])
        gray = white.convert("L")
    else:
        gray = img.convert("L")

    orig_w, orig_h = gray.size
    if upscale > 1 and max(orig_w, orig_h) < 1200:
        gray = gray.resize((orig_w * upscale, orig_h * upscale), Image.Resampling.BICUBIC)
        gray = gray.filter(ImageFilter.SHARPEN)

    if invert:
        bw = gray.point(lambda p: 0 if p > threshold else 255, mode="1")
    else:
        bw = gray.point(lambda p: 0 if p < threshold else 255, mode="1")

    bw.save(str(bmp_path), format="BMP")
    return gray.size


def _trace_with_potrace(
    img_path: Path,
    out_svg: Path,
    threshold: int = 180,
    upscale: int = 2,
    invert: bool = False,
    turdsize: int = 2,
) -> bool:
    potrace_bin = shutil.which("potrace")
    if not potrace_bin:
        return False

    with tempfile.TemporaryDirectory() as tmpdir:
        bmp_path = Path(tmpdir) / "input.bmp"
        _prepare_monochrome_bmp(img_path, bmp_path, threshold=threshold, upscale=upscale, invert=invert)
        cmd = [
            potrace_bin,
            str(bmp_path),
            "-s",  # SVG output
            "-o",
            str(out_svg),
            "--turdsize",
            str(turdsize),
            "--alphamax",
            "1.0",
            "--opttolerance",
            "0.2",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return res.returncode == 0 and out_svg.is_file() and out_svg.stat().st_size > 0


def _trace_with_vtracer(
    img_path: Path,
    out_svg: Path,
    color_mode: str = "binary",
) -> bool:
    try:
        import vtracer  # type: ignore
    except ImportError:
        return False

    vtracer.convert_image_to_svg_py(
        str(img_path),
        str(out_svg),
        colormode="color" if color_mode == "color" else "binary",
        hierarchical="stacked",
        mode="spline",
        filter_speckle=4,
        corner_threshold=60,
        length_threshold=4.0,
        splice_threshold=45,
        path_precision=3,
    )
    return out_svg.is_file() and out_svg.stat().st_size > 0


def _trace_fallback_runs(
    img_path: Path,
    out_svg: Path,
    threshold: int = 180,
    invert: bool = False,
) -> bool:
    """
    Zero-dependency fallback: converts dark pixels into merged horizontal vector rectangles
    inside a single SVG <path>. Exact pixel fidelity; best for sharp logos when potrace/vtracer
    are unavailable (e.g. local Windows dev).
    """
    img = Image.open(img_path)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        white = Image.new("RGB", rgba.size, (255, 255, 255))
        white.paste(rgba, mask=rgba.split()[-1])
        gray = white.convert("L")
    else:
        gray = img.convert("L")

    w, h = gray.size
    px = gray.load()

    # Merge identical consecutive rows to keep SVG path compact
    rects: List[Tuple[int, int, int, int]] = []  # (x0, y0, x1, y1)
    active: dict[Tuple[int, int], int] = {}  # (x0, x1) -> y_start

    for y in range(h):
        row_runs: List[Tuple[int, int]] = []
        in_run = False
        run_start = 0
        for x in range(w):
            is_dark = (px[x, y] > threshold) if invert else (px[x, y] < threshold)
            if is_dark and not in_run:
                in_run = True
                run_start = x
            elif not is_dark and in_run:
                row_runs.append((run_start, x))
                in_run = False
        if in_run:
            row_runs.append((run_start, w))

        row_set = set(row_runs)
        for seg in list(active.keys()):
            if seg not in row_set:
                y0 = active.pop(seg)
                rects.append((seg[0], y0, seg[1], y))
        for seg in row_runs:
            if seg not in active:
                active[seg] = y

    for seg, y0 in active.items():
        rects.append((seg[0], y0, seg[1], h))

    d_parts = [f"M{x0} {y0}H{x1}V{y1}H{x0}Z" for (x0, y0, x1, y1) in rects]
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
        f'<path fill="#000000" d="{"".join(d_parts)}"/>'
        f"</svg>\n"
    )
    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text(svg, encoding="utf-8")
    return True


def trace_image_to_svg(
    img_path: Path,
    out_svg: Path,
    color_mode: str = "binary",
    threshold: int = 180,
    upscale: int = 2,
    invert: bool = False,
) -> str:
    """
    Traces `img_path` into `out_svg` and returns the backend name used ('potrace', 'vtracer', or 'fallback').
    """
    out_svg.parent.mkdir(parents=True, exist_ok=True)

    if color_mode == "color":
        if _trace_with_vtracer(img_path, out_svg, color_mode="color"):
            return "vtracer"
        # Fall back to monochrome if vtracer isn't installed
    if _trace_with_potrace(img_path, out_svg, threshold=threshold, upscale=upscale, invert=invert):
        return "potrace"
    if _trace_with_vtracer(img_path, out_svg, color_mode="binary"):
        return "vtracer"
    _trace_fallback_runs(img_path, out_svg, threshold=threshold, invert=invert)
    return "fallback"


def main() -> None:
    parser = argparse.ArgumentParser(description="Trace a raster logo/mark PNG to clean SVG.")
    parser.add_argument("image", type=Path, help="Input raster image (PNG/JPG/BMP)")
    parser.add_argument("--out", type=Path, required=True, help="Output SVG path")
    parser.add_argument("--mode", choices=["binary", "color"], default="binary", help="Trace mode")
    parser.add_argument("--threshold", type=int, default=180, help="Binarization threshold 0..255")
    parser.add_argument("--upscale", type=int, default=2, help="Pre-trace upscale factor for potrace")
    parser.add_argument("--invert", action="store_true", help="Invert dark/light before tracing")
    args = parser.parse_args()

    backend = trace_image_to_svg(
        args.image,
        args.out,
        color_mode=args.mode,
        threshold=args.threshold,
        upscale=args.upscale,
        invert=args.invert,
    )
    print(json.dumps({"backend": backend, "svg": str(args.out.resolve())}, ensure_ascii=False))


if __name__ == "__main__":
    main()
