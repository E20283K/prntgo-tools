"""
Standalone Vector Color Studio Engine (Milestone 2A).

Capabilities:
1. Fine-grained vector & text color discovery (`inspect_pdf_colors`) with configurable
   clustering tolerance (default 0.04 so near-blacks like `#000000` and `#231F20` stay
   visibly distinct until the operator chooses to merge them).
2. Vector color remapping (`remap_pdf_colors`): keep, merge into another swatch, replace
   with custom HEX / pure K=100% black, or delete all vector paths & text of a color.
3. Flexo / polymer plate separation (`export_color_plates`): outputs 100% Pure Grayscale
   Black (`0 g / 0 G`) vector plate PDFs per surviving color with optional Mirror X,
   Negative inversion, Trapping spread (`0..0.3 mm`), and registration crosshairs.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import pymupdf

from engines.design_extractor.extractor_engine import (
    _STREAM_TOKEN_RE,
    _get_xobject_map,
    _is_num,
    mm_to_pt,
)
from engines.label_imp.core.color_separator import (
    classify_color_name,
    cmyk_to_rgb,
    is_black_rgb,
    is_white_rgb,
    normalize_color_to_rgb,
    rgb_distance,
    rgb_to_hex,
)
from engines.label_resizer.resizer_engine import (
    ensure_font_cap_height,
    strip_clip_paths_from_stream,
)


@dataclass
class StudioColorSwatch:
    id: str
    name: str
    hex: str
    rgb: Tuple[float, float, float]
    cmyk_pct: Tuple[int, int, int, int]
    space: str  # "CMYK" | "RGB" | "Gray" | "Spot"
    spot_name: Optional[str] = None
    object_count: int = 1
    is_black_like: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "hex": self.hex,
            "rgb": [round(v, 4) for v in self.rgb],
            "cmyk_pct": list(self.cmyk_pct),
            "space": self.space,
            "spot_name": self.spot_name,
            "object_count": self.object_count,
            "is_black_like": self.is_black_like,
        }


@dataclass
class ColorActionSpec:
    id: str
    source_rgb: Tuple[float, float, float]
    source_spot: Optional[str] = None
    action: str = "keep"  # "keep" | "merge" | "replace" | "delete"
    target_id: Optional[str] = None
    target_hex: Optional[str] = None
    target_pure_k100: bool = False


@dataclass
class PlateExportOptions:
    mirror_x: bool = False
    negative: bool = False
    trapping_mm: float = 0.0
    registration_marks: bool = False


def rgb_to_cmyk_pct(rgb: Tuple[float, float, float]) -> Tuple[int, int, int, int]:
    r, g, b = [max(0.0, min(1.0, float(v))) for v in rgb]
    k = 1.0 - max(r, g, b)
    if k >= 0.999:
        return (0, 0, 0, 100)
    c = (1.0 - r - k) / (1.0 - k)
    m = (1.0 - g - k) / (1.0 - k)
    y = (1.0 - b - k) / (1.0 - k)
    return (
        round(max(0.0, min(1.0, c)) * 100),
        round(max(0.0, min(1.0, m)) * 100),
        round(max(0.0, min(1.0, y)) * 100),
        round(max(0.0, min(1.0, k)) * 100),
    )


def hex_to_rgb01(hex_str: str) -> Tuple[float, float, float]:
    s = (hex_str or "#000000").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return (0.0, 0.0, 0.0)
    try:
        return (
            int(s[0:2], 16) / 255.0,
            int(s[2:4], 16) / 255.0,
            int(s[4:6], 16) / 255.0,
        )
    except ValueError:
        return (0.0, 0.0, 0.0)


def _collect_all_form_xrefs(doc: pymupdf.Document, owner_xref: int, visited: Set[int]) -> List[int]:
    forms: List[int] = []
    for _name, xref in _get_xobject_map(doc, owner_xref).items():
        if xref in visited:
            continue
        try:
            st, sval = doc.xref_get_key(xref, "Subtype")
            if st == "name" and sval == "/Form":
                visited.add(xref)
                forms.append(xref)
                forms.extend(_collect_all_form_xrefs(doc, xref, visited))
        except Exception:
            continue
    return forms


def _resolve_spot_cs_table(doc: pymupdf.Document) -> Dict[str, Tuple[str, Tuple[float, float, float]]]:
    """
    Maps ColorSpace resource names (e.g. `/CS1`) -> `(spot_name, approx_rgb)` by inspecting
    `/Separation` arrays and their Type-2 exponential tint functions when present.
    """
    table: Dict[str, Tuple[str, Tuple[float, float, float]]] = {}

    def _scan_owner(owner_xref: int) -> None:
        try:
            t, val = doc.xref_get_key(owner_xref, "Resources/ColorSpace")
            if t == "xref" and val:
                val = doc.xref_object(int(val.split()[0]))
                t = "dict"
            if t != "dict" or not val:
                return
            for m in re.finditer(r"(/[A-Za-z0-9_.\-+]+)\s+(\d+)\s+0\s+R", val):
                cs_key = m.group(1)
                cs_xref = int(m.group(2))
                cs_obj = doc.xref_object(cs_xref)
                sep_m = re.search(r"/Separation\s+/([^\s/\[\]<>()]+)\s+/([A-Za-z0-9]+)\s+(\d+)\s+0\s+R", cs_obj)
                if not sep_m:
                    continue
                raw_spot = sep_m.group(1).replace("#20", " ")
                alt_space = sep_m.group(2)
                fn_xref = int(sep_m.group(3))
                if raw_spot in ("All", "None"):
                    continue
                rgb = (0.85, 0.0, 0.5)  # Default visible magenta fallback
                try:
                    fn_obj = doc.xref_object(fn_xref)
                    c1_m = re.search(r"/C1\s*\[([^\]]+)\]", fn_obj)
                    if c1_m:
                        nums = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)", c1_m.group(1))]
                        if alt_space == "DeviceCMYK" and len(nums) >= 4:
                            rgb = cmyk_to_rgb(nums[0], nums[1], nums[2], nums[3])
                        elif alt_space == "DeviceRGB" and len(nums) >= 3:
                            rgb = (nums[0], nums[1], nums[2])
                        elif alt_space == "DeviceGray" and len(nums) >= 1:
                            rgb = (nums[0], nums[0], nums[0])
                except Exception:
                    pass
                table[cs_key] = (raw_spot, rgb)
        except Exception:
            pass

    for pno in range(len(doc)):
        page = doc[pno]
        _scan_owner(page.xref)
        visited: Set[int] = set()
        for fxref in _collect_all_form_xrefs(doc, page.xref, visited):
            _scan_owner(fxref)

    return table


def _scan_stream_colors(
    stream_bytes: bytes,
    spot_table: Dict[str, Tuple[str, Tuple[float, float, float]]],
) -> List[Tuple[Tuple[float, float, float], str, Optional[str], Optional[Tuple[int, int, int, int]]]]:
    """
    Returns list of `(rgb, space, spot_name, explicit_cmyk_pct)` for every painted vector/text color
    actually used in `stream_bytes`.
    """
    try:
        text = stream_bytes.decode("latin1")
    except Exception:
        return []

    found: List[Tuple[Tuple[float, float, float], str, Optional[str], Optional[Tuple[int, int, int, int]]]] = []
    operands: List[str] = []

    fill_info: Tuple[Tuple[float, float, float], str, Optional[str], Optional[Tuple[int, int, int, int]]] = (
        (0.0, 0.0, 0.0), "Gray", None, (0, 0, 0, 100)
    )
    stroke_info = fill_info
    cs_fill = "/DeviceGray"
    cs_stroke = "/DeviceGray"
    stack: List[Any] = []

    fill_ops = {"f", "F", "f*"}
    stroke_ops = {"S", "s"}
    both_ops = {"B", "B*", "b", "b*"}
    text_ops = {"Tj", "TJ", "'", '"'}

    for m in _STREAM_TOKEN_RE.finditer(text):
        tok = m.group(0)
        if _is_num(tok) or tok.startswith(("/", "(", "<", "[")):
            operands.append(tok)
            continue
        op = tok

        if op == "q" and not operands:
            stack.append((fill_info, stroke_info, cs_fill, cs_stroke))
        elif op == "Q" and not operands:
            if stack:
                fill_info, stroke_info, cs_fill, cs_stroke = stack.pop()
        elif op == "cs" and operands:
            cs_fill = operands[-1]
        elif op == "CS" and operands:
            cs_stroke = operands[-1]
        elif op == "g" and len(operands) >= 1 and _is_num(operands[-1]):
            v = max(0.0, min(1.0, float(operands[-1])))
            fill_info = ((v, v, v), "Gray", None, (0, 0, 0, round((1.0 - v) * 100)))
        elif op == "G" and len(operands) >= 1 and _is_num(operands[-1]):
            v = max(0.0, min(1.0, float(operands[-1])))
            stroke_info = ((v, v, v), "Gray", None, (0, 0, 0, round((1.0 - v) * 100)))
        elif op == "rg" and len(operands) >= 3 and all(_is_num(x) for x in operands[-3:]):
            rgb = (float(operands[-3]), float(operands[-2]), float(operands[-1]))
            fill_info = (rgb, "RGB", None, None)
        elif op == "RG" and len(operands) >= 3 and all(_is_num(x) for x in operands[-3:]):
            rgb = (float(operands[-3]), float(operands[-2]), float(operands[-1]))
            stroke_info = (rgb, "RGB", None, None)
        elif op == "k" and len(operands) >= 4 and all(_is_num(x) for x in operands[-4:]):
            c, mv, y, k = [float(x) for x in operands[-4:]]
            fill_info = (
                cmyk_to_rgb(c, mv, y, k),
                "CMYK",
                None,
                (round(c * 100), round(mv * 100), round(y * 100), round(k * 100)),
            )
        elif op == "K" and len(operands) >= 4 and all(_is_num(x) for x in operands[-4:]):
            c, mv, y, k = [float(x) for x in operands[-4:]]
            stroke_info = (
                cmyk_to_rgb(c, mv, y, k),
                "CMYK",
                None,
                (round(c * 100), round(mv * 100), round(y * 100), round(k * 100)),
            )
        elif op in ("sc", "SC", "scn", "SCN"):
            is_s = op in ("SC", "SCN")
            cur_cs = cs_stroke if is_s else cs_fill
            nums = [float(x) for x in operands if _is_num(x)]
            info = stroke_info if is_s else fill_info
            if cur_cs in spot_table:
                spot_nm, base_rgb = spot_table[cur_cs]
                tint = nums[-1] if nums else 1.0
                if tint <= 0.02:
                    info = ((1.0, 1.0, 1.0), "Spot", spot_nm, None)
                else:
                    eff_rgb = tuple(1.0 - (1.0 - ch) * tint for ch in base_rgb)
                    info = (eff_rgb, "Spot", spot_nm, None)
            elif len(nums) == 1:
                v = max(0.0, min(1.0, nums[0]))
                info = ((v, v, v), "Gray", None, (0, 0, 0, round((1.0 - v) * 100)))
            elif len(nums) == 3:
                info = ((nums[0], nums[1], nums[2]), "RGB", None, None)
            elif len(nums) >= 4:
                c, mv, y, k = nums[0], nums[1], nums[2], nums[3]
                info = (
                    cmyk_to_rgb(c, mv, y, k),
                    "CMYK",
                    None,
                    (round(c * 100), round(mv * 100), round(y * 100), round(k * 100)),
                )
            if is_s:
                stroke_info = info
            else:
                fill_info = info
        elif op in fill_ops or op in text_ops:
            if not is_white_rgb(fill_info[0]):
                found.append(fill_info)
        elif op in stroke_ops:
            if not is_white_rgb(stroke_info[0]):
                found.append(stroke_info)
        elif op in both_ops:
            if not is_white_rgb(fill_info[0]):
                found.append(fill_info)
            if not is_white_rgb(stroke_info[0]):
                found.append(stroke_info)

        operands.clear()

    return found


def inspect_pdf_colors(
    pdf_path: Path | str,
    tolerance: float = 0.04,
) -> List[StudioColorSwatch]:
    """
    Performs fine-grained color inspection across all pages & nested Form XObjects.
    Does NOT blindly merge distinct dark shades unless within `tolerance`, allowing
    operators to spot and intentionally merge near-blacks (e.g. `#000000` + `#231F20`).
    """
    tol = max(0.005, min(0.35, float(tolerance)))
    doc = pymupdf.open(str(pdf_path))
    try:
        spot_table = _resolve_spot_cs_table(doc)
        observations: List[Tuple[Tuple[float, float, float], str, Optional[str], Optional[Tuple[int, int, int, int]]]] = []

        for pno in range(len(doc)):
            page = doc[pno]
            observations.extend(_scan_stream_colors(page.read_contents(), spot_table))
            visited: Set[int] = set()
            for fxref in _collect_all_form_xrefs(doc, page.xref, visited):
                try:
                    fs = doc.xref_stream(fxref)
                    if fs:
                        observations.extend(_scan_stream_colors(fs, spot_table))
                except Exception:
                    continue

        # Fallback to PyMuPDF drawings/text if streams yielded nothing
        if not observations:
            for pno in range(len(doc)):
                page = doc[pno]
                for d in page.get_drawings():
                    for key in ("fill", "color"):
                        rgb = normalize_color_to_rgb(d.get(key))
                        if rgb is not None and not is_white_rgb(rgb):
                            observations.append((rgb, "RGB", None, None))
                for b in page.get_text("dict").get("blocks", []):
                    if b.get("type") != 0:
                        continue
                    for ln in b.get("lines", []):
                        for sp in ln.get("spans", []):
                            if not (sp.get("text") or "").strip():
                                continue
                            rgb = normalize_color_to_rgb(sp.get("color"))
                            if rgb is not None and not is_white_rgb(rgb):
                                observations.append((rgb, "RGB", None, None))

        swatches: List[StudioColorSwatch] = []
        for rgb, space, spot_nm, explicit_cmyk in observations:
            matched: Optional[StudioColorSwatch] = None
            for sw in swatches:
                if spot_nm and sw.spot_name:
                    if spot_nm == sw.spot_name:
                        matched = sw
                        break
                elif not spot_nm and not sw.spot_name:
                    if rgb_distance(rgb, sw.rgb) <= tol:
                        matched = sw
                        break
            if matched is not None:
                matched.object_count += 1
            else:
                hx = rgb_to_hex(rgb)
                cmyk_pct = explicit_cmyk if explicit_cmyk is not None else rgb_to_cmyk_pct(rgb)
                lbl = f"Spot: {spot_nm}" if spot_nm else f"{classify_color_name(rgb)} ({hx})"
                swatches.append(
                    StudioColorSwatch(
                        id=f"c{len(swatches) + 1}",
                        name=lbl,
                        hex=hx,
                        rgb=rgb,
                        cmyk_pct=cmyk_pct,
                        space=space,
                        spot_name=spot_nm,
                        object_count=1,
                        is_black_like=is_black_rgb(rgb, threshold=0.25),
                    )
                )

        swatches.sort(key=lambda s: (0 if s.is_black_like else 1, -s.object_count))
        for idx, sw in enumerate(swatches, start=1):
            sw.id = f"c{idx}"
        return swatches
    finally:
        doc.close()


def _match_action_for_color(
    rgb: Tuple[float, float, float],
    spot_name: Optional[str],
    actions: List[ColorActionSpec],
    tol: float,
) -> Optional[ColorActionSpec]:
    if is_white_rgb(rgb):
        return None
    if spot_name:
        for a in actions:
            if a.source_spot and a.source_spot == spot_name:
                return a
    best: Optional[ColorActionSpec] = None
    best_dist = tol + 1e-6
    for a in actions:
        if a.source_spot and not spot_name:
            continue
        d = rgb_distance(rgb, a.source_rgb)
        if d <= best_dist:
            best_dist = d
            best = a
    return best


def _replacement_pdf_cmd(
    target_rgb: Tuple[float, float, float],
    is_stroke: bool,
    pure_k100: bool = False,
) -> str:
    if pure_k100 or (target_rgb[0] <= 0.02 and target_rgb[1] <= 0.02 and target_rgb[2] <= 0.02):
        return "0 0 0 1 K" if is_stroke else "0 0 0 1 k"
    op = "RG" if is_stroke else "rg"
    return f"{target_rgb[0]:.4f} {target_rgb[1]:.4f} {target_rgb[2]:.4f} {op}"


def _remap_stream_colors(
    stream_bytes: bytes,
    actions: List[ColorActionSpec],
    target_rgb_by_id: Dict[str, Tuple[float, float, float]],
    spot_table: Dict[str, Tuple[str, Tuple[float, float, float]]],
    tolerance: float,
) -> bytes:
    try:
        text = stream_bytes.decode("latin1")
    except Exception:
        return stream_bytes

    out: List[str] = []
    operands: List[str] = []

    fill_del = False
    stroke_del = False
    cs_fill = "/DeviceGray"
    cs_stroke = "/DeviceGray"
    stack: List[Tuple[bool, bool, str, str]] = []

    def _handle_color(rgb: Tuple[float, float, float], spot_nm: Optional[str], is_stroke: bool, raw_cmd: str) -> None:
        nonlocal fill_del, stroke_del
        act = _match_action_for_color(rgb, spot_nm, actions, tolerance)
        if act is None or act.action == "keep":
            if is_stroke:
                stroke_del = False
            else:
                fill_del = False
            out.append(raw_cmd)
            return

        if act.action == "delete":
            if is_stroke:
                stroke_del = True
            else:
                fill_del = True
            return

        # merge or replace
        if is_stroke:
            stroke_del = False
        else:
            fill_del = False

        if act.action == "merge" and act.target_id and act.target_id in target_rgb_by_id:
            t_rgb = target_rgb_by_id[act.target_id]
        elif act.target_hex:
            t_rgb = hex_to_rgb01(act.target_hex)
        else:
            t_rgb = (0.0, 0.0, 0.0)
        out.append(_replacement_pdf_cmd(t_rgb, is_stroke=is_stroke, pure_k100=act.target_pure_k100))

    for m in _STREAM_TOKEN_RE.finditer(text):
        tok = m.group(0)
        if _is_num(tok) or tok.startswith(("/", "(", "<", "[")):
            operands.append(tok)
            continue

        op = tok
        cmd_str = (" ".join(operands) + " " + op).strip()

        if op == "q" and not operands:
            stack.append((fill_del, stroke_del, cs_fill, cs_stroke))
            out.append("q")
        elif op == "Q" and not operands:
            if stack:
                fill_del, stroke_del, cs_fill, cs_stroke = stack.pop()
            out.append("Q")
        elif op == "cs" and operands:
            cs_fill = operands[-1]
            out.append(cmd_str)
        elif op == "CS" and operands:
            cs_stroke = operands[-1]
            out.append(cmd_str)
        elif op in ("g", "G") and len(operands) >= 1 and _is_num(operands[-1]):
            v = max(0.0, min(1.0, float(operands[-1])))
            _handle_color((v, v, v), None, op == "G", cmd_str)
        elif op in ("rg", "RG") and len(operands) >= 3 and all(_is_num(x) for x in operands[-3:]):
            rgb = (float(operands[-3]), float(operands[-2]), float(operands[-1]))
            _handle_color(rgb, None, op == "RG", cmd_str)
        elif op in ("k", "K") and len(operands) >= 4 and all(_is_num(x) for x in operands[-4:]):
            rgb = cmyk_to_rgb(*(float(x) for x in operands[-4:]))
            _handle_color(rgb, None, op == "K", cmd_str)
        elif op in ("sc", "SC", "scn", "SCN"):
            is_s = op in ("SC", "SCN")
            cur_cs = cs_stroke if is_s else cs_fill
            nums = [float(x) for x in operands if _is_num(x)]
            if cur_cs in spot_table:
                spot_nm, base_rgb = spot_table[cur_cs]
                tint = nums[-1] if nums else 1.0
                eff = (1.0, 1.0, 1.0) if tint <= 0.02 else tuple(1.0 - (1.0 - c) * tint for c in base_rgb)
                _handle_color(eff, spot_nm, is_s, cmd_str)
            elif len(nums) == 1:
                v = max(0.0, min(1.0, nums[0]))
                _handle_color((v, v, v), None, is_s, cmd_str)
            elif len(nums) == 3:
                _handle_color((nums[0], nums[1], nums[2]), None, is_s, cmd_str)
            elif len(nums) >= 4:
                _handle_color(cmyk_to_rgb(nums[0], nums[1], nums[2], nums[3]), None, is_s, cmd_str)
            else:
                out.append(cmd_str)
        elif op in ("S", "s"):
            out.append("n" if stroke_del else cmd_str)
        elif op in ("f", "F", "f*"):
            out.append("n" if fill_del else cmd_str)
        elif op in ("B", "B*", "b", "b*"):
            close_pre = "h " if op in ("b", "b*") else ""
            f_op = "f*" if "*" in op else "f"
            if fill_del and stroke_del:
                out.append("n")
            elif fill_del:
                out.append(f"{close_pre}S")
            elif stroke_del:
                out.append(f"{close_pre}{f_op}")
            else:
                out.append(cmd_str)
        elif op in ("Tj", "TJ", "'", '"'):
            if not fill_del:
                out.append(cmd_str)
        else:
            out.append(cmd_str)

        operands.clear()

    return "\n".join(out).encode("latin1")


def remap_pdf_colors(
    input_pdf: Path | str,
    output_pdf: Path | str,
    actions: List[ColorActionSpec],
    tolerance: float = 0.05,
) -> Path:
    """Applies keep/merge/replace/delete color actions to a 100% vector PDF."""
    in_path = Path(input_pdf)
    out_path = Path(output_pdf)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    target_rgb_by_id: Dict[str, Tuple[float, float, float]] = {}
    for a in actions:
        if a.action == "replace" and a.target_hex:
            target_rgb_by_id[a.id] = hex_to_rgb01(a.target_hex)
        else:
            target_rgb_by_id[a.id] = a.source_rgb

    doc = pymupdf.open(str(in_path))
    try:
        spot_table = _resolve_spot_cs_table(doc)
        tol = max(0.02, float(tolerance))

        for pno in range(len(doc)):
            page = doc[pno]
            page.clean_contents()
            xrefs = page.get_contents()
            if xrefs:
                new_s = _remap_stream_colors(
                    page.read_contents(), actions, target_rgb_by_id, spot_table, tol
                )
                doc.update_stream(xrefs[0], new_s)

            visited: Set[int] = set()
            for fxref in _collect_all_form_xrefs(doc, page.xref, visited):
                try:
                    fs = doc.xref_stream(fxref)
                    if fs:
                        new_fs = _remap_stream_colors(
                            fs, actions, target_rgb_by_id, spot_table, tol
                        )
                        doc.update_stream(fxref, new_fs)
                except Exception:
                    continue

        ensure_font_cap_height(doc)
        doc.save(str(out_path), garbage=3, deflate=True)
    finally:
        doc.close()

    return out_path


def _separate_stream_for_plate(
    stream_bytes: bytes,
    target_rgb: Tuple[float, float, float],
    target_spot: Optional[str],
    spot_table: Dict[str, Tuple[str, Tuple[float, float, float]]],
    tolerance: float,
    negative: bool = False,
    trapping_pt: float = 0.0,
) -> bytes:
    """
    Filters a stream down to a single 100% Pure Grayscale separation plate (`0 g/0 G`,
    or `1 g/1 G` when `negative=True`), optionally adding trapping over-stroke.
    """
    try:
        text = stream_bytes.decode("latin1")
    except Exception:
        return stream_bytes

    ink_fill = "1 g" if negative else "0 g"
    ink_stroke = "1 G" if negative else "0 G"
    ko_fill = "0 g" if negative else "1 g"
    ko_stroke = "0 G" if negative else "1 G"

    out: List[str] = []
    operands: List[str] = []

    fill_rgb: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    stroke_rgb: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    fill_spot: Optional[str] = None
    stroke_spot: Optional[str] = None
    cs_fill = "/DeviceGray"
    cs_stroke = "/DeviceGray"
    stack: List[Any] = []

    def _matches(rgb: Tuple[float, float, float], sp: Optional[str]) -> bool:
        if is_white_rgb(rgb):
            return False
        if target_spot:
            if sp == target_spot:
                return True
        if not target_spot and not sp:
            return rgb_distance(rgb, target_rgb) <= tolerance
        return rgb_distance(rgb, target_rgb) <= tolerance

    for m in _STREAM_TOKEN_RE.finditer(text):
        tok = m.group(0)
        if _is_num(tok) or tok.startswith(("/", "(", "<", "[")):
            operands.append(tok)
            continue

        op = tok
        cmd_str = (" ".join(operands) + " " + op).strip()

        if op == "q" and not operands:
            stack.append((fill_rgb, stroke_rgb, fill_spot, stroke_spot, cs_fill, cs_stroke))
            out.append("q")
        elif op == "Q" and not operands:
            if stack:
                fill_rgb, stroke_rgb, fill_spot, stroke_spot, cs_fill, cs_stroke = stack.pop()
            out.append("Q")
        elif op == "cs" and operands:
            cs_fill = operands[-1]
        elif op == "CS" and operands:
            cs_stroke = operands[-1]
        elif op in ("g", "G") and len(operands) >= 1 and _is_num(operands[-1]):
            v = max(0.0, min(1.0, float(operands[-1])))
            rgb = (v, v, v)
            if op == "G":
                stroke_rgb, stroke_spot = rgb, None
                out.append(ko_stroke if is_white_rgb(rgb) else ink_stroke)
            else:
                fill_rgb, fill_spot = rgb, None
                out.append(ko_fill if is_white_rgb(rgb) else ink_fill)
        elif op in ("rg", "RG") and len(operands) >= 3 and all(_is_num(x) for x in operands[-3:]):
            rgb = (float(operands[-3]), float(operands[-2]), float(operands[-1]))
            if op == "RG":
                stroke_rgb, stroke_spot = rgb, None
                out.append(ko_stroke if is_white_rgb(rgb) else ink_stroke)
            else:
                fill_rgb, fill_spot = rgb, None
                out.append(ko_fill if is_white_rgb(rgb) else ink_fill)
        elif op in ("k", "K") and len(operands) >= 4 and all(_is_num(x) for x in operands[-4:]):
            rgb = cmyk_to_rgb(*(float(x) for x in operands[-4:]))
            if op == "K":
                stroke_rgb, stroke_spot = rgb, None
                out.append(ko_stroke if is_white_rgb(rgb) else ink_stroke)
            else:
                fill_rgb, fill_spot = rgb, None
                out.append(ko_fill if is_white_rgb(rgb) else ink_fill)
        elif op in ("sc", "SC", "scn", "SCN"):
            is_s = op in ("SC", "SCN")
            cur_cs = cs_stroke if is_s else cs_fill
            nums = [float(x) for x in operands if _is_num(x)]
            sp_nm: Optional[str] = None
            if cur_cs in spot_table:
                sp_nm, base_rgb = spot_table[cur_cs]
                tint = nums[-1] if nums else 1.0
                rgb = (1.0, 1.0, 1.0) if tint <= 0.02 else tuple(1.0 - (1.0 - c) * tint for c in base_rgb)
            elif len(nums) == 1:
                v = max(0.0, min(1.0, nums[0]))
                rgb = (v, v, v)
            elif len(nums) == 3:
                rgb = (nums[0], nums[1], nums[2])
            elif len(nums) >= 4:
                rgb = cmyk_to_rgb(nums[0], nums[1], nums[2], nums[3])
            else:
                rgb = (0.0, 0.0, 0.0)
            if is_s:
                stroke_rgb, stroke_spot = rgb, sp_nm
                out.append(ko_stroke if is_white_rgb(rgb) else ink_stroke)
            else:
                fill_rgb, fill_spot = rgb, sp_nm
                out.append(ko_fill if is_white_rgb(rgb) else ink_fill)
        elif op in ("S", "s"):
            if _matches(stroke_rgb, stroke_spot):
                out.append(f"{ink_stroke} {op}")
            elif is_white_rgb(stroke_rgb):
                out.append(f"{ko_stroke} {op}")
            else:
                out.append("n")
        elif op in ("f", "F", "f*"):
            if _matches(fill_rgb, fill_spot):
                if trapping_pt > 0.01:
                    b_op = "B*" if op == "f*" else "B"
                    out.append(f"q {ink_fill} {ink_stroke} {trapping_pt:.4f} w 1 j {b_op} Q")
                else:
                    out.append(f"{ink_fill} {op}")
            elif is_white_rgb(fill_rgb):
                out.append(f"{ko_fill} {op}")
            else:
                out.append("n")
        elif op in ("B", "B*", "b", "b*"):
            f_ok = _matches(fill_rgb, fill_spot)
            s_ok = _matches(stroke_rgb, stroke_spot)
            close_pre = "h " if op in ("b", "b*") else ""
            f_op = "f*" if "*" in op else "f"
            if f_ok and s_ok:
                out.append(f"{ink_fill} {ink_stroke} {op}")
            elif f_ok:
                out.append(f"{close_pre}{ink_fill} {f_op}")
            elif s_ok:
                out.append(f"{close_pre}{ink_stroke} S")
            elif is_white_rgb(fill_rgb):
                out.append(f"{close_pre}{ko_fill} {f_op}")
            else:
                out.append("n")
        elif op in ("Tj", "TJ", "'", '"'):
            if _matches(fill_rgb, fill_spot):
                out.append(f"{ink_fill} {cmd_str}")
            elif is_white_rgb(fill_rgb):
                out.append(f"{ko_fill} {cmd_str}")
        else:
            out.append(cmd_str)

        operands.clear()

    return "\n".join(out).encode("latin1")


def _build_reg_marks_cmd(w_pt: float, h_pt: float, pad_pt: float, negative: bool) -> str:
    """Draws 4 corner registration crosshairs inside the `pad_pt` margin."""
    c = "1 G" if negative else "0 G"
    r = mm_to_pt(1.4)
    arm = mm_to_pt(2.4)
    k = 0.55228475 * r
    centers = [
        (pad_pt * 0.5, pad_pt * 0.5),
        (w_pt - pad_pt * 0.5, pad_pt * 0.5),
        (pad_pt * 0.5, h_pt - pad_pt * 0.5),
        (w_pt - pad_pt * 0.5, h_pt - pad_pt * 0.5),
    ]
    cmds = [f"q {c} 0.35 w [] 0 d"]
    for cx, cy in centers:
        cmds.append(f"{cx - arm:.3f} {cy:.3f} m {cx + arm:.3f} {cy:.3f} l")
        cmds.append(f"{cx:.3f} {cy - arm:.3f} m {cx:.3f} {cy + arm:.3f} l")
        cmds.append(
            f"{cx + r:.3f} {cy:.3f} m "
            f"{cx + r:.3f} {cy + k:.3f} {cx + k:.3f} {cy + r:.3f} {cx:.3f} {cy + r:.3f} c "
            f"{cx - k:.3f} {cy + r:.3f} {cx - r:.3f} {cy + k:.3f} {cx - r:.3f} {cy:.3f} c "
            f"{cx - r:.3f} {cy - k:.3f} {cx - k:.3f} {cy - r:.3f} {cx:.3f} {cy - r:.3f} c "
            f"{cx + k:.3f} {cy - r:.3f} {cx + r:.3f} {cy - k:.3f} {cx + r:.3f} {cy:.3f} c"
        )
    cmds.append("S Q")
    return "\n".join(cmds) + "\n"


def export_color_plates(
    input_pdf: Path | str,
    swatches: List[StudioColorSwatch],
    out_dir: Path,
    options: Optional[PlateExportOptions] = None,
    tolerance: float = 0.06,
    stem: str = "plate",
) -> List[Dict[str, Any]]:
    """
    Exports one 100% Pure Grayscale Black vector separation PDF per swatch in `swatches`.
    Returns metadata list `{swatch, filename, path, width_mm, height_mm}`.
    """
    opts = options or PlateExportOptions()
    out_dir.mkdir(parents=True, exist_ok=True)
    in_path = Path(input_pdf)
    tol = max(0.03, float(tolerance))
    pad_pt = mm_to_pt(6.0) if opts.registration_marks else 0.0

    results: List[Dict[str, Any]] = []
    for idx, sw in enumerate(swatches, start=1):
        # Apply trapping only to non-black color plates when requested
        trap_pt = mm_to_pt(max(0.0, min(0.5, float(opts.trapping_mm)))) if (opts.trapping_mm > 0 and not sw.is_black_like) else 0.0
        doc = pymupdf.open(str(in_path))
        try:
            spot_table = _resolve_spot_cs_table(doc)
            out_doc = pymupdf.open()

            for pno in range(len(doc)):
                src_p = doc[pno]
                orig_w = float(src_p.rect.width)
                orig_h = float(src_p.rect.height)

                # Separate source page & its forms in place on a fresh single-page copy
                tmp_doc = pymupdf.open()
                tmp_doc.insert_pdf(doc, from_page=pno, to_page=pno)
                tp = tmp_doc[0]
                tp.clean_contents()
                xrefs = tp.get_contents()
                if xrefs:
                    sep_s = _separate_stream_for_plate(
                        tp.read_contents(),
                        target_rgb=sw.rgb,
                        target_spot=sw.spot_name,
                        spot_table=spot_table,
                        tolerance=tol,
                        negative=opts.negative,
                        trapping_pt=trap_pt,
                    )
                    tmp_doc.update_stream(xrefs[0], sep_s)
                visited: Set[int] = set()
                for fxref in _collect_all_form_xrefs(tmp_doc, tp.xref, visited):
                    try:
                        fs = tmp_doc.xref_stream(fxref)
                        if fs:
                            sep_fs = _separate_stream_for_plate(
                                fs,
                                target_rgb=sw.rgb,
                                target_spot=sw.spot_name,
                                spot_table=spot_table,
                                tolerance=tol,
                                negative=opts.negative,
                                trapping_pt=trap_pt,
                            )
                            tmp_doc.update_stream(fxref, sep_fs)
                    except Exception:
                        continue

                new_w = orig_w + 2.0 * pad_pt
                new_h = orig_h + 2.0 * pad_pt
                out_p = out_doc.new_page(width=new_w, height=new_h)
                out_p.show_pdf_page(
                    pymupdf.Rect(pad_pt, pad_pt, pad_pt + orig_w, pad_pt + orig_h),
                    tmp_doc,
                    0,
                    keep_proportion=False,
                )
                tmp_doc.close()

                out_p.clean_contents()
                oxrefs = out_p.get_contents()
                if oxrefs:
                    body = strip_clip_paths_from_stream(out_p.read_contents()).decode("latin1")
                    if opts.mirror_x:
                        body = f"q -1 0 0 1 {new_w:.4f} 0 cm\n{body}\nQ\n"
                    bg_neg = f"q 0 g 0 0 {new_w:.4f} {new_h:.4f} re f Q\n" if opts.negative else ""
                    marks = _build_reg_marks_cmd(new_w, new_h, pad_pt, opts.negative) if opts.registration_marks else ""
                    out_doc.update_stream(oxrefs[0], (bg_neg + body + "\n" + marks).encode("latin1"))

            ensure_font_cap_height(out_doc)
            clean_cname = re.sub(r"[^A-Za-z0-9_\-]+", "_", sw.name)[:22].strip("_") or f"rang_{idx}"
            fname = f"{idx:02d}_{stem}_plyonka_{clean_cname}.pdf"
            fpath = out_dir / fname
            out_doc.save(str(fpath), garbage=3, deflate=True)
            w_mm = round(out_doc[0].rect.width * 25.4 / 72.0, 2)
            h_mm = round(out_doc[0].rect.height * 25.4 / 72.0, 2)
            out_doc.close()

            results.append({
                "index": idx,
                "swatch": sw.to_dict(),
                "filename": fname,
                "path": fpath,
                "width_mm": w_mm,
                "height_mm": h_mm,
            })
        finally:
            doc.close()

    return results
