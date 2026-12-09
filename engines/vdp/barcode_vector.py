"""
100% Vector Barcode, QR, and ECC200 DataMatrix Drawer for Universal VDP.

Zero rasterization:
- EAN-13: Precision GS1 L/G/R vector bars with optional Bar Width Reduction (BWR) for
  rotary/flexo ink spread + OCR-B / Arial human-readable digits.
- EAN-8, Code128, QR, ECC200 DataMatrix (Asl Belgisi / Chestniy Znak): Pure vector PDF
  drawing via ReportLab `createBarcodeDrawing` embedded cleanly into PyMuPDF page.
"""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Optional, Tuple

import pymupdf
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import createBarcodeDrawing
from reportlab.lib.colors import Color as RLColor

from engines.sela.generate_labels import (
    EAN13_G,
    EAN13_L,
    EAN13_PARITY,
    EAN13_R,
)

SUPPORTED_BARCODE_TYPES = ("ean13", "ean8", "code128", "qr", "datamatrix")


def compute_ean_check_digit(digits: str) -> str:
    """Computes GS1 modulo-10 check digit for EAN-13 (12 digits) or EAN-8 (7 digits)."""
    total = 0
    # Weights alternate 3, 1 from right to left
    for i, ch in enumerate(reversed(digits)):
        w = 3 if (i % 2 == 0) else 1
        total += int(ch) * w
    return str((10 - (total % 10)) % 10)


def validate_ean13(raw: str) -> Tuple[str, Optional[str]]:
    """
    Normalizes an EAN-13 string.
    - 12 digits -> computes 13th check digit automatically.
    - 13 digits -> validates check digit; returns warning string if mismatch.
    """
    digits = re.sub(r"\D+", "", str(raw or ""))
    if len(digits) == 12:
        return digits + compute_ean_check_digit(digits), None
    if len(digits) == 13:
        expected = compute_ean_check_digit(digits[:12])
        if digits[12] != expected:
            return (
                digits[:12] + expected,
                f"EAN-13 nazorat raqami tuzatildi ({digits} -> {digits[:12] + expected})",
            )
        return digits, None
    raise ValueError(f"EAN-13 kodi 12 yoki 13 ta raqamdan iborat bo'lishi kerak (berilgan: '{raw}').")


def validate_ean8(raw: str) -> Tuple[str, Optional[str]]:
    digits = re.sub(r"\D+", "", str(raw or ""))
    if len(digits) == 7:
        return digits + compute_ean_check_digit(digits), None
    if len(digits) == 8:
        expected = compute_ean_check_digit(digits[:7])
        if digits[7] != expected:
            return (
                digits[:7] + expected,
                f"EAN-8 nazorat raqami tuzatildi ({digits} -> {digits[:7] + expected})",
            )
        return digits, None
    raise ValueError(f"EAN-8 kodi 7 yoki 8 ta raqamdan iborat bo'lishi kerak (berilgan: '{raw}').")


def _encode_ean13_bits(code13: str) -> str:
    first = code13[0]
    left6 = code13[1:7]
    right6 = code13[7:13]
    parity = EAN13_PARITY[first]
    bits = ["101"]
    for ch, p in zip(left6, parity):
        bits.append(EAN13_L[ch] if p == "L" else EAN13_G[ch])
    bits.append("01010")
    for ch in right6:
        bits.append(EAN13_R[ch])
    bits.append("101")
    return "".join(bits)  # 95 modules


def draw_ean13_vector(
    page: pymupdf.Page,
    rect: pymupdf.Rect,
    raw_value: str,
    color_rgb: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    bwr_pt: float = 0.08,
    show_text: bool = True,
    font_path: Optional[str] = None,
) -> Optional[str]:
    """Draws a crisp GS1 100% vector EAN-13 barcode inside `rect` (top-down PyMuPDF coords)."""
    code13, warning = validate_ean13(raw_value)
    bits = _encode_ean13_bits(code13)

    # Reserve quiet zones: 11 modules left (for 1st digit) + 95 modules bars + 7 modules right = 113 modules
    left_quiet_mods = 11.0 if show_text else 7.0
    right_quiet_mods = 7.0
    total_mods = left_quiet_mods + 95.0 + right_quiet_mods
    mod_w = rect.width / total_mods

    bars_x0 = rect.x0 + left_quiet_mods * mod_w
    bars_y0 = rect.y0 + min(rect.height * 0.04, 2.0)

    if show_text:
        text_band_h = max(min(rect.height * 0.24, mod_w * 11.5), 6.0)
        bars_y1_tall = rect.y1 - text_band_h * 0.45
        bars_y1_short = rect.y1 - text_band_h
    else:
        bars_y1_tall = rect.y1 - min(rect.height * 0.04, 2.0)
        bars_y1_short = bars_y1_tall

    bwr = max(0.0, min(float(bwr_pt or 0.0), mod_w * 0.30))

    # Guard module indices in 95-module EAN-13: 0..2, 45..49, 92..94
    def _is_guard(idx: int) -> bool:
        return idx < 3 or (45 <= idx <= 49) or idx >= 92

    # Merge contiguous '1' runs with same guard height into single crisp filled rectangles
    shape = page.new_shape()
    i = 0
    while i < 95:
        if bits[i] == "1":
            g = _is_guard(i)
            j = i + 1
            while j < 95 and bits[j] == "1" and _is_guard(j) == g:
                j += 1
            bx0 = bars_x0 + i * mod_w + bwr
            bx1 = bars_x0 + j * mod_w - bwr
            if bx1 <= bx0:
                bx0 = bars_x0 + i * mod_w
                bx1 = bars_x0 + j * mod_w
            by1 = bars_y1_tall if g else bars_y1_short
            shape.draw_rect(pymupdf.Rect(bx0, bars_y0, bx1, by1))
            i = j
        else:
            i += 1

    # Pure grayscale black when RGB is (0,0,0) for Val Montaji / prepress purity
    is_black = color_rgb[0] <= 0.02 and color_rgb[1] <= 0.02 and color_rgb[2] <= 0.02
    fill_c = (0.0,) if is_black else color_rgb
    shape.finish(fill=fill_c, color=None)
    shape.commit(overlay=True)

    if show_text:
        fs = max(4.5, min(mod_w * 9.5, (rect.y1 - bars_y1_short) * 0.95))
        baseline_y = rect.y1 - max(0.5, (rect.y1 - bars_y1_short - fs * 0.72) * 0.25)

        font_obj: Optional[pymupdf.Font] = None
        font_name = "helv"
        if font_path and Path(font_path).is_file():
            try:
                font_obj = pymupdf.Font(fontfile=font_path)
                font_name = "F_VDP_BC"
            except Exception:
                font_obj = None

        def _put_digit(ch: str, center_x: float) -> None:
            tw = font_obj.text_length(ch, fontsize=fs) if font_obj else pymupdf.get_text_length(ch, fontname="helv", fontsize=fs)
            px = center_x - tw / 2.0
            if font_obj and font_path:
                page.insert_text(
                    pymupdf.Point(px, baseline_y),
                    ch,
                    fontsize=fs,
                    fontname=font_name,
                    fontfile=font_path,
                    color=fill_c,
                )
            else:
                page.insert_text(
                    pymupdf.Point(px, baseline_y),
                    ch,
                    fontsize=fs,
                    fontname="helv",
                    color=fill_c,
                )

        # First digit in left quiet zone
        _put_digit(code13[0], rect.x0 + left_quiet_mods * 0.45 * mod_w)
        # Left 6 digits centered under modules 3..45 (each digit = 7 modules)
        for idx, ch in enumerate(code13[1:7]):
            cx = bars_x0 + (3.0 + idx * 7.0 + 3.5) * mod_w
            _put_digit(ch, cx)
        # Right 6 digits centered under modules 50..92
        for idx, ch in enumerate(code13[7:13]):
            cx = bars_x0 + (50.0 + idx * 7.0 + 3.5) * mod_w
            _put_digit(ch, cx)

    return warning


def draw_reportlab_barcode_vector(
    page: pymupdf.Page,
    rect: pymupdf.Rect,
    symbology: str,
    raw_value: str,
    color_rgb: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    show_text: bool = True,
    rotation: int = 0,
) -> Optional[str]:
    """Draws EAN-8, Code128, QR, or ECC200DataMatrix as 100% vector PDF shapes inside `rect`."""
    sym = symbology.strip().lower()
    val = str(raw_value or "").strip()
    if not val:
        return None

    warning: Optional[str] = None
    rl_color = RLColor(color_rgb[0], color_rgb[1], color_rgb[2])

    if sym == "ean8":
        code8, warning = validate_ean8(val)
        drawing = createBarcodeDrawing(
            "EAN8",
            value=code8,
            barFillColor=rl_color,
            textColor=rl_color,
            humanReadable=show_text,
            quiet=True,
        )
        keep_prop = False
    elif sym == "code128":
        drawing = createBarcodeDrawing(
            "Code128",
            value=val,
            barFillColor=rl_color,
            humanReadable=show_text,
            barHeight=max(18.0, rect.height * 0.72),
            barWidth=0.9,
        )
        keep_prop = False
    elif sym == "qr":
        drawing = createBarcodeDrawing(
            "QR",
            value=val,
            barFillColor=rl_color,
            barBorder=1,
            barLevel="M",
        )
        keep_prop = True
    elif sym == "datamatrix":
        drawing = createBarcodeDrawing(
            "ECC200DataMatrix",
            value=val,
            barFillColor=rl_color,
        )
        keep_prop = True
    else:
        raise ValueError(f"Qo'llab-quvvatlanmaydigan shtrixkod turi: {symbology}")

    buf = io.BytesIO()
    renderPDF.drawToFile(drawing, buf)
    bc_doc = pymupdf.open("pdf", buf.getvalue())
    try:
        # Compute centered aspect-preserving target rect for 2D codes (QR, DataMatrix)
        target = pymupdf.Rect(rect)
        if keep_prop and drawing.width > 0 and drawing.height > 0:
            side = min(target.width, target.height)
            dx = (target.width - side) / 2.0
            dy = (target.height - side) / 2.0
            target = pymupdf.Rect(target.x0 + dx, target.y0 + dy, target.x0 + dx + side, target.y0 + dy + side)

        page.show_pdf_page(target, bc_doc, 0, rotate=int(rotation or 0) % 360, keep_proportion=keep_prop)
    finally:
        bc_doc.close()

    return warning


def draw_barcode_in_rect(
    page: pymupdf.Page,
    rect: pymupdf.Rect,
    field_type: str,
    value: str,
    color_rgb: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    bwr_pt: float = 0.08,
    show_text: bool = True,
    rotation: int = 0,
    ocr_font_path: Optional[str] = None,
) -> Optional[str]:
    """Unified vector barcode drawer supporting rotation on all 5 symbologies."""
    ft = field_type.strip().lower()
    rot = int(rotation or 0) % 360
    if not str(value or "").strip():
        return None

    if ft == "ean13":
        if rot == 0:
            return draw_ean13_vector(
                page,
                rect,
                value,
                color_rgb=color_rgb,
                bwr_pt=bwr_pt,
                show_text=show_text,
                font_path=ocr_font_path,
            )
        # Render upright into temporary 1-page vector doc, then place rotated cleanly
        tmp_w, tmp_h = (rect.height, rect.width) if rot in (90, 270) else (rect.width, rect.height)
        tmp_doc = pymupdf.open()
        try:
            tp = tmp_doc.new_page(width=tmp_w, height=tmp_h)
            warn = draw_ean13_vector(
                tp,
                pymupdf.Rect(0, 0, tmp_w, tmp_h),
                value,
                color_rgb=color_rgb,
                bwr_pt=bwr_pt,
                show_text=show_text,
                font_path=ocr_font_path,
            )
            page.show_pdf_page(rect, tmp_doc, 0, rotate=rot, keep_proportion=False)
            return warn
        finally:
            tmp_doc.close()

    return draw_reportlab_barcode_vector(
        page,
        rect,
        symbology=ft,
        raw_value=value,
        color_rgb=color_rgb,
        show_text=show_text,
        rotation=rot,
    )
