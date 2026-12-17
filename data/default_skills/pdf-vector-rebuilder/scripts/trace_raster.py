#!/usr/bin/env python3
"""
Local Raster-to-Vector SVG Tracer for PrintGoo AI Design & pdf-vector-rebuilder.

Use for custom brand wordmarks, stamps, illustrations, and flat logos (NEVER for barcodes!).
Backend priority:
1. Color / Auto-color mode: `vtracer` (supports vtracer >= 1.0 Config/convert_file AND legacy < 1.0)
2. Monochrome / Binary mode: `potrace` CLI (smooth Bezier curves) -> `vtracer` BW -> Pillow scanline fallback
3. Automatic Otsu thresholding (`--threshold auto`, default) so faded/gray/colored logos trace cleanly.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple, Union

from PIL import Image, ImageFilter


def _composite_to_rgb(img: Image.Image) -> Image.Image:
    """Composite transparent images cleanly onto a crisp white background."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        white = Image.new("RGB", rgba.size, (255, 255, 255))
        white.paste(rgba, mask=rgba.split()[-1])
        return white
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def compute_otsu_threshold(gray: Image.Image, min_t: int = 45, max_t: int = 235) -> int:
    """
    Pure-Pillow Otsu thresholding on an 8-bit grayscale image.
    Finds the optimal threshold maximizing inter-class variance between foreground and background.
    """
    hist = gray.histogram()
    if len(hist) < 256:
        return 180
    total = sum(hist[:256])
    if total <= 0:
        return 180

    sum_all = sum(i * hist[i] for i in range(256))
    sum_b = 0.0
    weight_b = 0
    best_var = -1.0
    best_ts: List[int] = [180]

    for t in range(256):
        weight_b += hist[t]
        if weight_b == 0:
            continue
        weight_f = total - weight_b
        if weight_f == 0:
            break
        sum_b += t * hist[t]
        mean_b = sum_b / weight_b
        mean_f = (sum_all - sum_b) / weight_f
        between_var = weight_b * weight_f * ((mean_b - mean_f) ** 2)
        if between_var > best_var + 1e-9:
            best_var = between_var
            best_ts = [t]
        elif abs(between_var - best_var) <= 1e-9:
            best_ts.append(t)

    best_t = (best_ts[0] + best_ts[-1]) // 2
    return max(min_t, min(max_t, int(best_t)))


def is_colorful_image(img_path: Path, sat_threshold: int = 35, min_ratio: float = 0.015) -> bool:
    """
    Returns True if the image contains meaningful chromatic (non-grayscale) colors,
    meaning color vectorization (`vtracer`) should be preferred over monochrome `potrace`.
    """
    rgb = _composite_to_rgb(Image.open(img_path))
    # Downsample for fast analysis
    if max(rgb.size) > 256:
        rgb = rgb.copy()
        rgb.thumbnail((256, 256), Image.Resampling.BILINEAR)

    hsv = rgb.convert("HSV")
    data = hsv.getdata()
    total = len(data)
    if total == 0:
        return False

    colored = 0
    for _h, s, v in data:
        # Ignore near-white highlights and near-black shadows where hue noise lives
        if s >= sat_threshold and 25 <= v <= 245:
            colored += 1

    return (colored / total) >= min_ratio


def _resolve_threshold(gray: Image.Image, threshold: Union[int, str]) -> int:
    if isinstance(threshold, str):
        s = threshold.strip().lower()
        if s in ("", "auto", "otsu"):
            return compute_otsu_threshold(gray)
        return max(1, min(254, int(s)))
    return max(1, min(254, int(threshold)))


def _prepare_monochrome_bmp(
    img_path: Path,
    bmp_path: Path,
    threshold: Union[int, str] = "auto",
    upscale: int = 2,
    invert: bool = False,
) -> Tuple[int, int, int]:
    rgb = _composite_to_rgb(Image.open(img_path))
    gray = rgb.convert("L")

    orig_w, orig_h = gray.size
    if upscale > 1 and max(orig_w, orig_h) < 1200:
        gray = gray.resize((orig_w * upscale, orig_h * upscale), Image.Resampling.BICUBIC)
        gray = gray.filter(ImageFilter.SHARPEN)

    resolved_t = _resolve_threshold(gray, threshold)

    if invert:
        bw = gray.point(lambda p: 0 if p > resolved_t else 255, mode="1")
    else:
        bw = gray.point(lambda p: 0 if p < resolved_t else 255, mode="1")

    bw.save(str(bmp_path), format="BMP")
    return gray.size[0], gray.size[1], resolved_t


def _trace_with_potrace(
    img_path: Path,
    out_svg: Path,
    threshold: Union[int, str] = "auto",
    upscale: int = 2,
    invert: bool = False,
    turdsize: int = 2,
) -> Tuple[bool, Optional[int]]:
    potrace_bin = shutil.which("potrace")
    if not potrace_bin:
        return False, None

    with tempfile.TemporaryDirectory() as tmpdir:
        bmp_path = Path(tmpdir) / "input.bmp"
        _w, _h, used_t = _prepare_monochrome_bmp(
            img_path, bmp_path, threshold=threshold, upscale=upscale, invert=invert
        )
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
        return (res.returncode == 0 and out_svg.is_file() and out_svg.stat().st_size > 0), used_t


def _trace_with_vtracer(
    img_path: Path,
    out_svg: Path,
    color_mode: str = "binary",
    threshold: Union[int, str] = "auto",
    max_colors: Optional[int] = None,
) -> bool:
    try:
        import vtracer  # type: ignore
    except ImportError:
        return False

    # Prepare white-composited PNG so transparent edges never trace as black halos
    with tempfile.TemporaryDirectory() as tmpdir:
        rgb = _composite_to_rgb(Image.open(img_path))
        clean_png = Path(tmpdir) / "clean.png"
        rgb.save(str(clean_png), format="PNG")

        # vtracer >= 1.0 API (`Config` + `convert_file`)
        if hasattr(vtracer, "Config") and hasattr(vtracer, "convert_file"):
            if color_mode == "color":
                cfg = vtracer.Config.poster()
                cfg.hierarchical = "stacked"
                cfg.mode = "spline"
                cfg.filter_speckle = 4
                cfg.corner_threshold = 60
                cfg.length_threshold = 4.0
                cfg.splice_threshold = 45
                cfg.path_precision = 3
                if max_colors and int(max_colors) > 0:
                    cfg.max_colors = int(max_colors)
            else:
                resolved_t = _resolve_threshold(rgb.convert("L"), threshold)
                cfg = vtracer.Config.bw()
                cfg.binary_threshold = resolved_t
                cfg.mode = "spline"
                cfg.filter_speckle = 4
                cfg.corner_threshold = 60
                cfg.length_threshold = 4.0
                cfg.splice_threshold = 45
                cfg.path_precision = 3
            vtracer.convert_file(str(clean_png), str(out_svg), config=cfg)
            return out_svg.is_file() and out_svg.stat().st_size > 0

        # Legacy vtracer < 1.0 API (`convert_image_to_svg_py`)
        if hasattr(vtracer, "convert_image_to_svg_py"):
            vtracer.convert_image_to_svg_py(
                str(clean_png),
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

    return False


def _trace_fallback_runs(
    img_path: Path,
    out_svg: Path,
    threshold: Union[int, str] = "auto",
    invert: bool = False,
) -> int:
    """
    Zero-dependency fallback: converts dark pixels into merged horizontal vector rectangles
    inside a single SVG <path>. Exact pixel fidelity; best for sharp logos when potrace/vtracer
    are unavailable.
    """
    gray = _composite_to_rgb(Image.open(img_path)).convert("L")
    resolved_t = _resolve_threshold(gray, threshold)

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
            is_dark = (px[x, y] > resolved_t) if invert else (px[x, y] < resolved_t)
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
    return resolved_t


def trace_image_to_svg(
    img_path: Path,
    out_svg: Path,
    color_mode: str = "auto",
    threshold: Union[int, str] = "auto",
    upscale: int = 2,
    invert: bool = False,
    max_colors: Optional[int] = None,
) -> str:
    """
    Traces `img_path` into `out_svg` and returns the backend name used:
    'vtracer-color', 'potrace', 'vtracer-bw', or 'fallback'.

    - color_mode="auto": inspects image chromaticity and uses color vtracer when colorful,
      otherwise monochrome potrace -> vtracer-bw -> fallback.
    - color_mode="color": forces vtracer color vectorization (falls back to monochrome if unavailable).
    - color_mode="binary": forces monochrome tracing (potrace -> vtracer-bw -> fallback).
    """
    out_svg.parent.mkdir(parents=True, exist_ok=True)

    effective_mode = color_mode
    if color_mode == "auto":
        effective_mode = "color" if is_colorful_image(img_path) else "binary"

    if effective_mode == "color":
        if _trace_with_vtracer(
            img_path,
            out_svg,
            color_mode="color",
            threshold=threshold,
            max_colors=max_colors,
        ):
            return "vtracer-color"

    ok, _used_t = _trace_with_potrace(
        img_path, out_svg, threshold=threshold, upscale=upscale, invert=invert
    )
    if ok:
        return "potrace"

    if _trace_with_vtracer(img_path, out_svg, color_mode="binary", threshold=threshold):
        return "vtracer-bw"

    _trace_fallback_runs(img_path, out_svg, threshold=threshold, invert=invert)
    return "fallback"


def main() -> None:
    parser = argparse.ArgumentParser(description="Trace a raster logo/mark PNG to clean SVG.")
    parser.add_argument("image", type=Path, help="Input raster image (PNG/JPG/BMP)")
    parser.add_argument("--out", type=Path, required=True, help="Output SVG path")
    parser.add_argument(
        "--mode",
        choices=["auto", "binary", "color"],
        default="auto",
        help="Trace mode: auto (detect color vs monochrome), binary, or color (default: auto)",
    )
    parser.add_argument(
        "--threshold",
        default="auto",
        help="Binarization threshold 1..254 or 'auto' for Otsu (default: auto)",
    )
    parser.add_argument("--upscale", type=int, default=2, help="Pre-trace upscale factor for potrace")
    parser.add_argument("--invert", action="store_true", help="Invert dark/light before tracing")
    parser.add_argument(
        "--max-colors",
        type=int,
        default=0,
        help="Optional max color limit for vtracer color mode (0 = unlimited, e.g. 6-12 for flat logos)",
    )
    args = parser.parse_args()

    backend = trace_image_to_svg(
        args.image,
        args.out,
        color_mode=args.mode,
        threshold=args.threshold,
        upscale=args.upscale,
        invert=args.invert,
        max_colors=args.max_colors if args.max_colors > 0 else None,
    )
    print(
        json.dumps(
            {
                "backend": backend,
                "mode_requested": args.mode,
                "svg": str(args.out.resolve()),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
