"""Pure-Python text parsers and pair builders for Telegram Bot prepress flows.

Kept free of ``aiogram`` imports so all command parsing and edge-case rules can be
unit-tested directly in any Python environment.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple


_ANCHOR_ALIASES: Dict[str, str] = {
    "top": "top-center",
    "yuqori": "top-center",
    "tepa": "top-center",
    "bottom": "bottom-center",
    "past": "bottom-center",
    "center": "center",
    "markaz": "center",
    "left": "middle-left",
    "chap": "middle-left",
    "right": "middle-right",
    "ong": "middle-right",
    "o'ng": "middle-right",
    "top-left": "top-left",
    "top-center": "top-center",
    "top-right": "top-right",
    "middle-left": "middle-left",
    "middle-right": "middle-right",
    "bottom-left": "bottom-left",
    "bottom-center": "bottom-center",
    "bottom-right": "bottom-right",
}


def parse_ramka_text(text: str) -> Optional[Dict[str, Any]]:
    """Parse user free-text input for `/ramka`.

    Supported formats:
    - Exact size: ``30x135`` or ``30x135 top`` or ``30×135 bottom`` or ``30*135 center``
    - Delta mode: ``+0 +15`` or ``+0 +15 bottom`` or ``+10 +0 left``
    - Single height delta shorthand: ``+15`` (means ``delta_h=+15`` with ``bottom-center`` anchor, i.e. top sewing room)
    """
    raw = (text or "").strip().lower().replace("mm", "").replace("×", "x").replace("*", "x")
    if not raw:
        return None
    tokens = raw.split()

    anchor = "bottom-center"
    if len(tokens) >= 2 and tokens[-1] in _ANCHOR_ALIASES:
        anchor = _ANCHOR_ALIASES[tokens[-1]]
        tokens = tokens[:-1]

    joined = " ".join(tokens)

    # Exact WxH (e.g. "30x135" or "30 x 135")
    m_exact = re.match(r"^(\d+(?:[.,]\d+)?)\s*x\s*(\d+(?:[.,]\d+)?)$", joined)
    if m_exact:
        w = float(m_exact.group(1).replace(",", "."))
        h = float(m_exact.group(2).replace(",", "."))
        if w <= 0 or h <= 0:
            return None
        return {
            "mode": "exact",
            "target_w_mm": w,
            "target_h_mm": h,
            "delta_w_mm": 0.0,
            "delta_h_mm": 0.0,
            "anchor": anchor,
        }

    # Delta pair: "+0 +15" or "0 15"
    m_delta = re.match(r"^([+-]?\d+(?:[.,]\d+)?)\s+([+-]?\d+(?:[.,]\d+)?)$", joined)
    if m_delta:
        dw = float(m_delta.group(1).replace(",", "."))
        dh = float(m_delta.group(2).replace(",", "."))
        return {
            "mode": "delta",
            "target_w_mm": None,
            "target_h_mm": None,
            "delta_w_mm": dw,
            "delta_h_mm": dh,
            "anchor": anchor,
        }

    # Single signed delta: "+15" -> +15 mm height
    m_single = re.match(r"^([+-]\d+(?:[.,]\d+)?)$", joined)
    if m_single:
        dh = float(m_single.group(1).replace(",", "."))
        return {
            "mode": "delta",
            "target_w_mm": None,
            "target_h_mm": None,
            "delta_w_mm": 0.0,
            "delta_h_mm": dh,
            "anchor": anchor,
        }

    return None


def parse_fold_sew_text(text: str) -> Optional[Tuple[float, float]]:
    """Parse sewing allowance text for `/buklama`: e.g. ``12 12``, ``15 0``, or ``12``."""
    raw = (text or "").strip().lower().replace("mm", "").replace(",", ".")
    parts = [p for p in re.split(r"[\s/,]+", raw) if p]
    if not parts:
        return None
    try:
        if len(parts) == 1:
            v = max(0.0, min(100.0, float(parts[0])))
            return v, v
        v1 = max(0.0, min(100.0, float(parts[0])))
        v2 = max(0.0, min(100.0, float(parts[1])))
        return v1, v2
    except ValueError:
        return None


def build_sequential_fold_pairs(pages: Sequence[Dict[str, Any]], preset: str) -> List[Dict[str, Any]]:
    """Pair inspected pages sequentially (1+2, 3+4, ...) or 1-per-item for end-fold."""
    items = list(pages)
    if not items:
        return []
    if preset == "end-fold":
        return [
            {
                "front_id": str(pg["id"]),
                "back_id": None,
                "name": str(pg.get("label") or f"etiketka_{idx + 1}"),
            }
            for idx, pg in enumerate(items)
        ]
    pairs: List[Dict[str, Any]] = []
    i = 0
    while i < len(items):
        front = items[i]
        back = items[i + 1] if (i + 1) < len(items) else None
        pairs.append({
            "front_id": str(front["id"]),
            "back_id": str(back["id"]) if back else None,
            "name": str(front.get("label") or f"juft_{len(pairs) + 1}"),
        })
        i += 2
    return pairs


def compute_fold_proof_guides(
    preset: str,
    sew_start_mm: float,
    sew_end_mm: float,
    end_fold_axis: str = "horizontal",
) -> Dict[str, Any]:
    """Return exact Tasdiqlash Blankasi guide coordinates matching a fold preset."""
    is_horiz = preset == "horizontal-book" or (preset == "end-fold" and end_fold_axis == "horizontal")
    if preset == "end-fold":
        fold_axis = "none"
    elif preset == "horizontal-book":
        fold_axis = "vertical"
    else:
        fold_axis = "horizontal"
    return {
        "sew_top_mm": 0.0 if is_horiz else max(0.0, float(sew_start_mm)),
        "sew_bottom_mm": 0.0 if is_horiz else max(0.0, float(sew_end_mm)),
        "sew_left_mm": max(0.0, float(sew_start_mm)) if is_horiz else 0.0,
        "sew_right_mm": max(0.0, float(sew_end_mm)) if is_horiz else 0.0,
        "fold_axis": fold_axis,
    }


def parse_proof_meta_text(text: str) -> Dict[str, str]:
    """Parse concise pipe- or newline-separated metadata for `/proof`.

    Example: ``#245 | Nike | Satin oq | 5 000 dona | Loop-fold``
    Fields in order: order_number, client_name, material, quantity, finishing, notes.
    """
    raw = (text or "").strip()
    if not raw:
        return {}
    sep = "|" if "|" in raw else "\n"
    parts = [p.strip() for p in raw.split(sep) if p.strip()]
    keys = ["order_number", "client_name", "material", "quantity", "finishing", "notes"]
    result: Dict[str, str] = {}
    for idx, val in enumerate(parts[: len(keys)]):
        result[keys[idx]] = val
    return result


def parse_excluded_indices(text: str, total_count: int) -> List[int]:
    """Parse 1-based sticker indices to exclude from `/val`: e.g. ``-2 -5`` or ``2, 5, 8``.

    Returns sorted unique 0-based indices within ``[0, total_count)``.
    """
    raw = (text or "").strip()
    if not raw or total_count <= 0:
        return []
    nums = re.findall(r"\d+", raw)
    out: List[int] = []
    for n in nums:
        val = int(n)
        if 1 <= val <= total_count:
            idx0 = val - 1
            if idx0 not in out:
                out.append(idx0)
    return sorted(out)
