#!/usr/bin/env python3
"""
Pure CMYK K100 Vector EAN-13 Barcode Drawer for PyMuPDF.

- Uses exact GS1 EAN-13 bit encoding (95 modules, guard bars, checksum validation).
- Draws crisp vector rectangles in CMYK K100 (0, 0, 0, 1) — zero RGB, zero raster!
- Supports rotate in {0, 90, 180, 270} degrees (e.g. 90 for vertical garment care labels).
- Supports bars_only=True when the original PDF already has crisp vector digits next to raster bars.
- Uses bundled OCR-B 10 BT.ttf (falling back to Arial/Liberation/Helvetica) without injecting
  unembedded Standard-14 font bloat.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

import pymupdf

EAN13_L = {
    "0": "0001101", "1": "0011001", "2": "0010011", "3": "0111101", "4": "0100011",
    "5": "0110001", "6": "0101111", "7": "0111011", "8": "0110111", "9": "0001011",
}
EAN13_G = {
    "0": "0100111", "1": "0110011", "2": "0011011", "3": "0100001", "4": "0011101",
    "5": "0111001", "6": "0000101", "7": "0010001", "8": "0001001", "9": "0010111",
}
EAN13_R = {
    "0": "1110010", "1": "1100110", "2": "1101100", "3": "1000010", "4": "1011100",
    "5": "1001110", "6": "1010000", "7": "1000100", "8": "1001000", "9": "1110100",
}
EAN13_PARITY = {
    "0": "LLLLLL", "1": "LLGLGG", "2": "LLGGLG", "3": "LLGGGL", "4": "LGLLGG",
    "5": "LGGLLG", "6": "LGGGLL", "7": "LGLGLG", "8": "LGLGGL", "9": "LGGLGL",
}

CMYK_K100: Tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)


def compute_ean13_checksum(code12: str) -> str:
    total = 0
    for i, ch in enumerate(code12):
        d = int(ch)
        total += d if i % 2 == 0 else d * 3
    return str((10 - (total % 10)) % 10)


def normalize_ean13(raw_code: str, strict: bool = False) -> str:
    digits = "".join(ch for ch in raw_code.strip() if ch.isdigit())
    if len(digits) == 12:
        return digits + compute_ean13_checksum(digits)
    if len(digits) == 13:
        expected = compute_ean13_checksum(digits[:12])
        if digits[12] != expected:
            msg = f"EAN-13 checksum mismatch for '{digits}' (expected '{expected}')"
            if strict:
                raise ValueError(msg)
            print(f"Warning: {msg}; keeping provided digit.", file=sys.stderr)
        return digits
    raise ValueError(f"EAN-13 code must have 12 or 13 digits, got '{raw_code}' ({len(digits)} digits)")


def encode_ean13_bits(code13: str) -> str:
    first = code13[0]
    left_digits = code13[1:7]
    right_digits = code13[7:13]
    parity = EAN13_PARITY[first]

    bits = ["101"]
    for d, p in zip(left_digits, parity):
        bits.append(EAN13_L[d] if p == "L" else EAN13_G[d])
    bits.append("01010")
    for d in right_digits:
        bits.append(EAN13_R[d])
    bits.append("101")
    return "".join(bits)


def _find_ocrb_font(extra_candidates: Optional[Iterable[str]] = None) -> Optional[str]:
    here = Path(__file__).resolve()
    search_dirs = [
        Path(os.environ.get("PRINTHUB_DATA_DIR", "/app/data")) / "fonts",
        here.parents[4] / "data" / "fonts" if len(here.parents) > 4 else here.parent,
        here.parents[3] / "fonts" if len(here.parents) > 3 else here.parent,
        Path("/app/data/fonts"),
        Path("/app/data_seed/fonts"),
        Path("/usr/share/fonts"),
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
    ]
    names = list(extra_candidates or []) + [
        "OCR-B 10 BT.ttf",
        "OCRB.ttf",
        "arial.ttf",
        "LiberationMono-Regular.ttf",
        "LiberationSans-Regular.ttf",
        "DejaVuSansMono.ttf",
    ]
    for name in names:
        p = Path(name)
        if p.is_file():
            return str(p)
        for d in search_dirs:
            if not d.is_dir():
                continue
            direct = d / name
            if direct.is_file():
                return str(direct)
            for match in d.rglob(name):
                if match.is_file():
                    return str(match)
    return None


def _draw_horizontal_ean13_on_page(
    page: pymupdf.Page,
    w: float,
    h: float,
    code13: str,
    bars_only: bool = False,
    bwr_pt: float = 0.04,
    color: Tuple[float, float, float, float] = CMYK_K100,
    font_path: Optional[str] = None,
) -> None:
    """
    Draw a horizontal (0 deg) EAN-13 barcode filling [0, 0, w, h] in pure CMYK K100.
    """
    bits = encode_ean13_bits(code13)

    if bars_only:
        x_start = 0.0
        bars_w = w
        y_top = 0.0
        y_short = h * 0.90
        y_tall = h
    else:
        # Leave quiet space on left for the leading digit (7 modules) and small right quiet margin (2 modules)
        total_modules = 104.0  # 7 (lead digit) + 95 (bars) + 2 (right quiet)
        mod = w / total_modules
        x_start = 7.0 * mod
        bars_w = 95.0 * mod
        y_top = 0.0
        # Reserve bottom ~22% for human-readable digits
        digit_band = max(h * 0.22, min(mod * 9.5, h * 0.34))
        y_tall = h - digit_band * 0.42
        y_short = h - digit_band

    pitch = bars_w / 95.0
    # Clamp BWR so very narrow barcodes stay scannable
    eff_bwr = min(bwr_pt, pitch * 0.12)

    # Group adjacent 1-bits into continuous rectangles (fewer vector primitives, cleaner PDF/Corel import)
    def _is_guard(idx: int) -> bool:
        return idx in (0, 1, 2, 45, 46, 47, 48, 49, 92, 93, 94)

    shape = page.new_shape()
    i = 0
    while i < 95:
        if bits[i] != "1":
            i += 1
            continue
        guard = _is_guard(i)
        j = i + 1
        while j < 95 and bits[j] == "1" and _is_guard(j) == guard:
            j += 1
        rx0 = x_start + i * pitch + eff_bwr
        rx1 = x_start + j * pitch - eff_bwr
        if rx1 <= rx0:
            rx0 = x_start + i * pitch
            rx1 = x_start + j * pitch
        ry1 = y_tall if guard else y_short
        shape.draw_rect(pymupdf.Rect(rx0, y_top, rx1, ry1))
        i = j

    shape.finish(fill=color, color=None, width=0)
    shape.commit()

    if bars_only:
        return

    resolved_font = font_path or _find_ocrb_font()
    fontname = "ean_ocrb"
    if resolved_font:
        page.insert_font(fontname=fontname, fontfile=resolved_font)
        font_obj = pymupdf.Font(fontfile=resolved_font)
    else:
        fontname = "helv"
        font_obj = pymupdf.Font("helv")

    # Size digits proportionally to 7-module group width
    fontsize = max(4.0, min(pitch * 9.2, (h - y_short) * 1.05))
    baseline_y = min(h - fontsize * 0.10, y_short + fontsize * 0.88)

    # 1st digit (left of left guard)
    d0 = code13[0]
    w0 = font_obj.text_length(d0, fontsize=fontsize)
    x0_pos = max(0.0, (x_start - w0) * 0.5)
    page.insert_text(
        pymupdf.Point(x0_pos, baseline_y),
        d0,
        fontname=fontname,
        fontsize=fontsize,
        color=color,
    )

    # Left 6 digits (modules 3..44, each digit = 7 modules)
    for idx, ch in enumerate(code13[1:7]):
        cx = x_start + (3.0 + idx * 7.0 + 3.5) * pitch
        cw = font_obj.text_length(ch, fontsize=fontsize)
        page.insert_text(
            pymupdf.Point(cx - cw * 0.5, baseline_y),
            ch,
            fontname=fontname,
            fontsize=fontsize,
            color=color,
        )

    # Right 6 digits (modules 50..91, each digit = 7 modules)
    for idx, ch in enumerate(code13[7:13]):
        cx = x_start + (50.0 + idx * 7.0 + 3.5) * pitch
        cw = font_obj.text_length(ch, fontsize=fontsize)
        page.insert_text(
            pymupdf.Point(cx - cw * 0.5, baseline_y),
            ch,
            fontname=fontname,
            fontsize=fontsize,
            color=color,
        )


def draw_ean13_k100(
    target_page: pymupdf.Page,
    rect: pymupdf.Rect | Tuple[float, float, float, float],
    code: str,
    rotate: int = 0,
    bars_only: bool = False,
    bwr_pt: float = 0.04,
    color: Tuple[float, float, float, float] = CMYK_K100,
    font_path: Optional[str] = None,
) -> str:
    """
    Draws a 100% vector CMYK K100 EAN-13 barcode inside `rect` on `target_page`.

    Rotation convention (PyMuPDF `show_pdf_page` clockwise degrees):
    - rotate=0:   horizontal bars, digits at bottom
    - rotate=270: vertical bars (reading bottom-to-top, digits on RIGHT — standard COZY HOME care label!)
    - rotate=90:  vertical bars (reading top-to-bottom, digits on LEFT)
    - rotate=180: upside-down horizontal
    """
    code13 = normalize_ean13(code)
    r = pymupdf.Rect(rect)
    rot = int(rotate) % 360
    if rot not in (0, 90, 180, 270):
        raise ValueError(f"rotate must be 0, 90, 180, or 270; got {rotate}")

    # Build barcode in a clean temporary single-page vector PDF and place as Form XObject
    # (cleanly handles arbitrary 90/180/270 rotation with exact bounding-box fit and zero W n clips)
    bw = r.height if rot in (90, 270) else r.width
    bh = r.width if rot in (90, 270) else r.height

    tmp = pymupdf.open()
    try:
        tp = tmp.new_page(width=bw, height=bh)
        _draw_horizontal_ean13_on_page(
            tp,
            w=bw,
            h=bh,
            code13=code13,
            bars_only=bars_only,
            bwr_pt=bwr_pt,
            color=color,
            font_path=font_path,
        )
        target_page.show_pdf_page(r, tmp, 0, rotate=rot, keep_proportion=False)
    finally:
        tmp.close()

    return code13


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a standalone CMYK K100 vector EAN-13 PDF.")
    parser.add_argument("code", help="12 or 13 digit EAN-13 code")
    parser.add_argument("--out", type=Path, required=True, help="Output PDF path")
    parser.add_argument("--width-pt", type=float, default=105.0, help="Target width in pt")
    parser.add_argument("--height-pt", type=float, default=42.0, help="Target height in pt")
    parser.add_argument("--rotate", type=int, default=0, choices=[0, 90, 180, 270], help="Clockwise rotation")
    parser.add_argument("--bars-only", action="store_true", help="Draw bars only without digits")
    args = parser.parse_args()

    doc = pymupdf.open()
    try:
        page = doc.new_page(width=args.width_pt, height=args.height_pt)
        code13 = draw_ean13_k100(
            page,
            pymupdf.Rect(0, 0, args.width_pt, args.height_pt),
            args.code,
            rotate=args.rotate,
            bars_only=args.bars_only,
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        doc.subset_fonts()
        doc.save(str(args.out), garbage=4, deflate=True)
        print(f"Saved K100 EAN-13 {code13} -> {args.out}")
    finally:
        doc.close()


if __name__ == "__main__":
    main()
