"""
PDF Prepress Audit & Sanitizer Engine (Milestone 1C — Convert to Curves, CMYK/K100, Hairline, Clips).

Combines:
1. Deep vector & resource prepress audit (fonts, RGB/CMYK/Gray/Spot, Rich Black, hairlines,
   redundant full-page clipping masks, and low-DPI raster images).
2. Ghostscript `pdfwrite` pass for 100% vector font outlining (`-dNoOutputFonts`) and
   professional CMYK / Grayscale color conversion.
3. PyMuPDF content-stream post-processor (tracking CTM scale for Ghostscript 0.1x streams!)
   to enforce pure `K=100%` (`0 0 0 1 k/K`), optional black overprint (`/OP true /op true /OPM 1`),
   minimum stroke thickness (`>= min_line_mm`), and removal of full-page `re W n` ghost clip boxes.
"""

from __future__ import annotations

import math
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import pymupdf

from engines.design_extractor.extractor_engine import (
    _STREAM_TOKEN_RE,
    _get_xobject_map,
    _is_num,
    mm_to_pt,
    pt_to_mm,
)
from engines.label_resizer.resizer_engine import ensure_font_cap_height
from engines.pdf_prep.gs_runner import run_gs_pdfwrite


@dataclass
class LowDpiImageInfo:
    page_number: int
    width_px: int
    height_px: int
    effective_dpi: float


@dataclass
class PrepressAuditReport:
    page_count: int
    fonts_count: int
    font_names: List[str] = field(default_factory=list)
    rgb_objects_count: int = 0
    cmyk_objects_count: int = 0
    gray_objects_count: int = 0
    spot_color_names: List[str] = field(default_factory=list)
    rich_black_count: int = 0
    hairline_count: int = 0
    fullpage_clip_count: int = 0
    low_dpi_images: List[LowDpiImageInfo] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "page_count": self.page_count,
            "fonts_count": self.fonts_count,
            "font_names": self.font_names,
            "rgb_objects_count": self.rgb_objects_count,
            "cmyk_objects_count": self.cmyk_objects_count,
            "gray_objects_count": self.gray_objects_count,
            "spot_color_names": self.spot_color_names,
            "rich_black_count": self.rich_black_count,
            "hairline_count": self.hairline_count,
            "fullpage_clip_count": self.fullpage_clip_count,
            "low_dpi_images": [
                {
                    "page_number": img.page_number,
                    "width_px": img.width_px,
                    "height_px": img.height_px,
                    "effective_dpi": round(img.effective_dpi, 1),
                }
                for img in self.low_dpi_images
            ],
        }


@dataclass
class PrepressFixSpec:
    convert_to_curves: bool = True
    color_mode: str = "keep"  # "keep" | "cmyk" | "grayscale"
    preserve_spot_colors: bool = True
    force_pure_black_k100: bool = True
    black_overprint: bool = False
    fix_hairlines: bool = True
    min_line_mm: float = 0.15
    strip_redundant_clips: bool = True


@dataclass
class PrepressFixResult:
    before: PrepressAuditReport
    after: PrepressAuditReport
    used_ghostscript: bool
    actions_applied: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "before": self.before.to_dict(),
            "after": self.after.to_dict(),
            "used_ghostscript": self.used_ghostscript,
            "actions_applied": self.actions_applied,
        }


def _cmyk_to_rgb_approx(c: float, m: float, y: float, k: float) -> Tuple[float, float, float]:
    r = (1.0 - min(1.0, c)) * (1.0 - min(1.0, k))
    g = (1.0 - min(1.0, m)) * (1.0 - min(1.0, k))
    b = (1.0 - min(1.0, y)) * (1.0 - min(1.0, k))
    return (r, g, b)


def _is_rich_black_cmyk(c: float, m: float, y: float, k: float) -> bool:
    """True if CMYK color looks black/near-black but mixes C/M/Y ink instead of pure K."""
    cmy_sum = c + m + y
    if cmy_sum <= 0.08:
        return False
    r, g, b = _cmyk_to_rgb_approx(c, m, y, k)
    if r <= 0.14 and g <= 0.14 and b <= 0.14:
        return True
    if k >= 0.85 and cmy_sum >= 0.25:
        return True
    return False


def _is_near_black_rgb(r: float, g: float, b: float) -> bool:
    return r <= 0.12 and g <= 0.12 and b <= 0.12 and (max(r, g, b) - min(r, g, b)) <= 0.05


def _ctm_scale(ctm: pymupdf.Matrix) -> float:
    det = abs(ctm.a * ctm.d - ctm.b * ctm.c)
    if det <= 1e-12:
        return 1.0
    return math.sqrt(det)


def _rect_covers_page(
    rect_pts: Tuple[float, float, float, float],
    page_w_pt: float,
    page_h_pt: float,
    tol_pt: float = 2.0,
) -> bool:
    x0, y0, x1, y1 = rect_pts
    w = x1 - x0
    h = y1 - y0
    if w <= 0 or h <= 0:
        return False
    return (
        x0 <= tol_pt
        and y0 <= tol_pt
        and x1 >= (page_w_pt - tol_pt)
        and y1 >= (page_h_pt - tol_pt)
    )


def _extract_spot_colors_from_owner(doc: pymupdf.Document, owner_xref: int) -> Set[str]:
    spots: Set[str] = set()
    try:
        t, val = doc.xref_get_key(owner_xref, "Resources/ColorSpace")
        if t == "xref" and val:
            val = doc.xref_object(int(val.split()[0]))
            t = "dict"
        if t != "dict" or not val:
            return spots
        for m in re.finditer(r"(\d+)\s+0\s+R", val):
            cs_obj = doc.xref_object(int(m.group(1)))
            sep_m = re.search(r"/Separation\s+/([^\s/\[\]<>()]+)", cs_obj)
            if sep_m:
                name = sep_m.group(1)
                if name not in ("All", "None"):
                    spots.add(name)
            dev_m = re.search(r"/DeviceN\s*\[([^\]]+)\]", cs_obj)
            if dev_m:
                for nm in re.findall(r"/([^\s/\[\]<>()]+)", dev_m.group(1)):
                    if nm not in ("Cyan", "Magenta", "Yellow", "Black", "All", "None"):
                        spots.add(nm)
    except Exception:
        pass
    return spots


def _collect_form_xobjects(doc: pymupdf.Document, owner_xref: int, visited: Set[int]) -> List[int]:
    forms: List[int] = []
    for _name, xref in _get_xobject_map(doc, owner_xref).items():
        if xref in visited:
            continue
        try:
            st, sval = doc.xref_get_key(xref, "Subtype")
            if st == "name" and sval == "/Form":
                visited.add(xref)
                forms.append(xref)
                forms.extend(_collect_form_xobjects(doc, xref, visited))
        except Exception:
            continue
    return forms


def _audit_stream_metrics(
    stream_bytes: bytes,
    page_w_pt: float,
    page_h_pt: float,
) -> Dict[str, int]:
    metrics = {
        "rgb": 0,
        "cmyk": 0,
        "gray": 0,
        "rich_black": 0,
        "fullpage_clip": 0,
    }
    try:
        text = stream_bytes.decode("latin1")
    except Exception:
        return metrics

    tokens = [m.group(0) for m in _STREAM_TOKEN_RE.finditer(text)]
    operands: List[str] = []
    ctm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
    ctm_stack: List[pymupdf.Matrix] = []

    pending_re_bbox: Optional[Tuple[float, float, float, float]] = None
    saw_clip = False
    path_has_other = False

    for tok in tokens:
        if _is_num(tok) or tok.startswith(("/", "(", "<", "[")):
            operands.append(tok)
            continue

        op = tok
        if op == "q" and not operands:
            ctm_stack.append(pymupdf.Matrix(ctm))
        elif op == "Q" and not operands:
            if ctm_stack:
                ctm = ctm_stack.pop()
        elif op == "cm" and len(operands) >= 6 and all(_is_num(x) for x in operands[-6:]):
            vals = [float(x) for x in operands[-6:]]
            ctm = pymupdf.Matrix(*vals) * ctm
        elif op in ("rg", "RG") and len(operands) >= 3 and all(_is_num(x) for x in operands[-3:]):
            metrics["rgb"] += 1
        elif op in ("k", "K") and len(operands) >= 4 and all(_is_num(x) for x in operands[-4:]):
            metrics["cmyk"] += 1
            c, m, y, k = [float(x) for x in operands[-4:]]
            if _is_rich_black_cmyk(c, m, y, k):
                metrics["rich_black"] += 1
        elif op in ("g", "G") and len(operands) >= 1 and _is_num(operands[-1]):
            metrics["gray"] += 1
        elif op == "re" and len(operands) >= 4 and all(_is_num(x) for x in operands[-4:]):
            rx, ry, rw, rh = [float(x) for x in operands[-4:]]
            pts = [
                pymupdf.Point(rx, ry) * ctm,
                pymupdf.Point(rx + rw, ry) * ctm,
                pymupdf.Point(rx + rw, ry + rh) * ctm,
                pymupdf.Point(rx, ry + rh) * ctm,
            ]
            xs = [p.x for p in pts]
            ys = [p.y for p in pts]
            pending_re_bbox = (min(xs), min(ys), max(xs), max(ys))
        elif op in ("m", "l", "c", "v", "y"):
            path_has_other = True
        elif op in ("W", "W*") and not operands:
            saw_clip = True
        elif op in ("n", "S", "s", "f", "F", "f*", "B", "B*", "b", "b*"):
            if op == "n" and saw_clip and pending_re_bbox is not None and not path_has_other:
                if _rect_covers_page(pending_re_bbox, page_w_pt, page_h_pt):
                    metrics["fullpage_clip"] += 1
            pending_re_bbox = None
            saw_clip = False
            path_has_other = False

        operands.clear()

    return metrics


def audit_pdf_prepress(
    pdf_path: Path | str,
    min_line_mm: float = 0.15,
    min_dpi: float = 250.0,
) -> PrepressAuditReport:
    """Inspects every page of `pdf_path` for common prepress issues."""
    doc = pymupdf.open(str(pdf_path))
    try:
        font_names_set: Set[str] = set()
        spot_names_set: Set[str] = set()
        rgb_count = 0
        cmyk_count = 0
        gray_count = 0
        rich_black_count = 0
        hairline_count = 0
        fullpage_clip_count = 0
        low_dpi_images: List[LowDpiImageInfo] = []

        min_line_pt = mm_to_pt(max(0.01, float(min_line_mm)))

        for pno in range(len(doc)):
            page = doc[pno]
            pw = float(page.rect.width)
            ph = float(page.rect.height)

            for f in page.get_fonts(full=True):
                raw_name = str(f[3] or f[4] or "UnknownFont")
                clean_name = raw_name.split("+", 1)[1] if "+" in raw_name else raw_name
                font_names_set.add(clean_name)

            spot_names_set.update(_extract_spot_colors_from_owner(doc, page.xref))

            # Stream audit on page + nested Form XObjects
            page_stream = page.read_contents()
            m_page = _audit_stream_metrics(page_stream, pw, ph)
            rgb_count += m_page["rgb"]
            cmyk_count += m_page["cmyk"]
            gray_count += m_page["gray"]
            rich_black_count += m_page["rich_black"]
            fullpage_clip_count += m_page["fullpage_clip"]

            visited_forms: Set[int] = set()
            for fxref in _collect_form_xobjects(doc, page.xref, visited_forms):
                spot_names_set.update(_extract_spot_colors_from_owner(doc, fxref))
                try:
                    fstream = doc.xref_stream(fxref)
                    if fstream:
                        mf = _audit_stream_metrics(fstream, pw, ph)
                        rgb_count += mf["rgb"]
                        cmyk_count += mf["cmyk"]
                        gray_count += mf["gray"]
                        rich_black_count += mf["rich_black"]
                        fullpage_clip_count += mf["fullpage_clip"]
                except Exception:
                    pass

            # Hairlines via PyMuPDF evaluated drawings (handles CTM scaling accurately!)
            for d in page.get_drawings():
                if d.get("color") is not None:
                    w_pt = float(d.get("width") or 0.0)
                    if 0.0 < w_pt < (min_line_pt - 0.02):
                        hairline_count += 1

            # Low-DPI raster images
            try:
                for info in page.get_image_info(xrefs=True):
                    iw = int(info.get("width") or 0)
                    ih = int(info.get("height") or 0)
                    bbox = info.get("bbox")
                    if iw > 0 and ih > 0 and bbox:
                        bw_in = max((bbox[2] - bbox[0]) / 72.0, 1e-4)
                        bh_in = max((bbox[3] - bbox[1]) / 72.0, 1e-4)
                        eff_dpi = min(iw / bw_in, ih / bh_in)
                        if eff_dpi < min_dpi:
                            low_dpi_images.append(
                                LowDpiImageInfo(
                                    page_number=pno + 1,
                                    width_px=iw,
                                    height_px=ih,
                                    effective_dpi=eff_dpi,
                                )
                            )
            except Exception:
                pass

        font_list = sorted(font_names_set)
        return PrepressAuditReport(
            page_count=len(doc),
            fonts_count=len(font_list),
            font_names=font_list,
            rgb_objects_count=rgb_count,
            cmyk_objects_count=cmyk_count,
            gray_objects_count=gray_count,
            spot_color_names=sorted(spot_names_set),
            rich_black_count=rich_black_count,
            hairline_count=hairline_count,
            fullpage_clip_count=fullpage_clip_count,
            low_dpi_images=low_dpi_images,
        )
    finally:
        doc.close()


def _register_overprint_extgstates(doc: pymupdf.Document, owner_xref: int) -> Tuple[str, str]:
    """Ensures ExtGState `/GS_OP1` (overprint on) and `/GS_OP0` (overprint off) exist."""
    op_on_xref = doc.get_new_xref()
    doc.update_object(op_on_xref, "<< /Type /ExtGState /op true /OP true /OPM 1 >>")
    op_off_xref = doc.get_new_xref()
    doc.update_object(op_off_xref, "<< /Type /ExtGState /op false /OP false /OPM 0 >>")

    entries: Dict[str, str] = {}
    try:
        pt, pval = doc.xref_get_key(owner_xref, "Resources/ExtGState")
        if pt == "xref" and pval:
            pval = doc.xref_object(int(pval.split()[0]))
            pt = "dict"
        if pt == "dict" and pval:
            for m in re.finditer(r"(/[A-Za-z0-9_.\-+]+)\s+(\d+\s+0\s+R)", pval):
                entries[m.group(1)] = m.group(2)
    except Exception:
        pass

    entries["/GS_OP1"] = f"{op_on_xref} 0 R"
    entries["/GS_OP0"] = f"{op_off_xref} 0 R"
    merged = "<<" + " ".join(f"{k} {v}" for k, v in entries.items()) + ">>"
    doc.xref_set_key(owner_xref, "Resources/ExtGState", merged)
    return "/GS_OP1", "/GS_OP0"


def _rewrite_prepress_stream(
    stream_bytes: bytes,
    page_w_pt: float,
    page_h_pt: float,
    force_pure_black_k100: bool,
    use_gray_black: bool,
    black_overprint: bool,
    fix_hairlines: bool,
    min_line_pt: float,
    strip_redundant_clips: bool,
) -> Tuple[bytes, bool]:
    """
    Rewrites vector content stream applying:
    - Pure K=100% black normalization (and optional black overprint ExtGState toggle)
    - CTM-aware hairline stroke widening
    - Redundant full-page `re W n` / `re W* n` clip removal
    Returns `(new_stream_bytes, used_overprint_extgstate)`.
    """
    try:
        text = stream_bytes.decode("latin1")
    except Exception:
        return stream_bytes, False

    tokens = [m.group(0) for m in _STREAM_TOKEN_RE.finditer(text)]
    out_cmds: List[str] = []
    operands: List[str] = []

    ctm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
    ctm_stack: List[pymupdf.Matrix] = []

    path_cmds: List[str] = []
    pending_re_bbox: Optional[Tuple[float, float, float, float]] = None
    path_has_other = False
    has_clip = False

    used_overprint = False
    overprint_active = False

    path_build_ops = {"m", "l", "c", "v", "y", "h", "re"}
    path_end_ops = {"S", "s", "f", "F", "f*", "B", "B*", "b", "b*", "n"}

    def _emit_overprint(enable: bool) -> None:
        nonlocal used_overprint, overprint_active
        if not black_overprint:
            return
        if enable and not overprint_active:
            out_cmds.append("/GS_OP1 gs")
            overprint_active = True
            used_overprint = True
        elif not enable and overprint_active:
            out_cmds.append("/GS_OP0 gs")
            overprint_active = False

    for tok in tokens:
        if _is_num(tok) or tok.startswith(("/", "(", "<", "[")):
            operands.append(tok)
            continue

        op = tok
        cmd_str = (" ".join(operands) + " " + op).strip()

        if op in path_build_ops:
            if op == "re" and len(operands) >= 4 and all(_is_num(x) for x in operands[-4:]):
                rx, ry, rw, rh = [float(x) for x in operands[-4:]]
                pts = [
                    pymupdf.Point(rx, ry) * ctm,
                    pymupdf.Point(rx + rw, ry) * ctm,
                    pymupdf.Point(rx + rw, ry + rh) * ctm,
                    pymupdf.Point(rx, ry + rh) * ctm,
                ]
                xs = [p.x for p in pts]
                ys = [p.y for p in pts]
                pending_re_bbox = (min(xs), min(ys), max(xs), max(ys))
            else:
                path_has_other = True
            path_cmds.append(cmd_str)
            operands.clear()
            continue

        if op in ("W", "W*") and not operands:
            has_clip = True
            path_cmds.append(op)
            operands.clear()
            continue

        if op in path_end_ops:
            drop_clip = (
                strip_redundant_clips
                and op == "n"
                and has_clip
                and pending_re_bbox is not None
                and not path_has_other
                and _rect_covers_page(pending_re_bbox, page_w_pt, page_h_pt)
            )
            if not drop_clip:
                out_cmds.extend(path_cmds)
                out_cmds.append(op)
            path_cmds.clear()
            pending_re_bbox = None
            path_has_other = False
            has_clip = False
            operands.clear()
            continue

        if path_cmds:
            out_cmds.extend(path_cmds)
            path_cmds.clear()
            pending_re_bbox = None
            path_has_other = False
            has_clip = False

        if op == "q" and not operands:
            ctm_stack.append(pymupdf.Matrix(ctm))
            out_cmds.append("q")
            operands.clear()
            continue

        if op == "Q" and not operands:
            if ctm_stack:
                ctm = ctm_stack.pop()
            overprint_active = False
            out_cmds.append("Q")
            operands.clear()
            continue

        if op == "cm" and len(operands) >= 6 and all(_is_num(x) for x in operands[-6:]):
            vals = [float(x) for x in operands[-6:]]
            ctm = pymupdf.Matrix(*vals) * ctm
            out_cmds.append(cmd_str)
            operands.clear()
            continue

        if fix_hairlines and op == "w" and len(operands) >= 1 and _is_num(operands[-1]):
            w_val = float(operands[-1])
            scale = _ctm_scale(ctm)
            eff_w = w_val * scale
            if 0.0 < eff_w < min_line_pt:
                new_w = min_line_pt / max(scale, 1e-6)
                out_cmds.append(f"{new_w:.4f} w")
            else:
                out_cmds.append(cmd_str)
            operands.clear()
            continue

        if op in ("k", "K") and len(operands) >= 4 and all(_is_num(x) for x in operands[-4:]):
            c, m, y, k = [float(x) for x in operands[-4:]]
            is_pure_k_black = (c + m + y) <= 0.02 and k >= 0.95
            if force_pure_black_k100 and _is_rich_black_cmyk(c, m, y, k):
                _emit_overprint(True)
                if use_gray_black:
                    out_cmds.append("0 G" if op == "K" else "0 g")
                else:
                    out_cmds.append("0 0 0 1 K" if op == "K" else "0 0 0 1 k")
            elif is_pure_k_black:
                _emit_overprint(True)
                out_cmds.append(cmd_str)
            else:
                _emit_overprint(False)
                out_cmds.append(cmd_str)
            operands.clear()
            continue

        if op in ("rg", "RG") and len(operands) >= 3 and all(_is_num(x) for x in operands[-3:]):
            r, g, b = [float(x) for x in operands[-3:]]
            if force_pure_black_k100 and _is_near_black_rgb(r, g, b):
                _emit_overprint(True)
                if use_gray_black:
                    out_cmds.append("0 G" if op == "RG" else "0 g")
                else:
                    out_cmds.append("0 0 0 1 K" if op == "RG" else "0 0 0 1 k")
            else:
                _emit_overprint(False)
                out_cmds.append(cmd_str)
            operands.clear()
            continue

        if op in ("g", "G") and len(operands) >= 1 and _is_num(operands[-1]):
            gv = float(operands[-1])
            if gv <= 0.08:
                _emit_overprint(True)
            else:
                _emit_overprint(False)
            out_cmds.append(cmd_str)
            operands.clear()
            continue

        out_cmds.append(cmd_str)
        operands.clear()

    if path_cmds:
        out_cmds.extend(path_cmds)

    return "\n".join(out_cmds).encode("latin1"), used_overprint


def fix_pdf_prepress(
    input_pdf: Path | str,
    output_pdf: Path | str,
    spec: Optional[PrepressFixSpec] = None,
) -> PrepressFixResult:
    """
    Runs full prepress sanitization pipeline (Ghostscript curves/color + PyMuPDF vector
    stream fixer) and returns before/after audit reports.
    """
    fix_spec = spec or PrepressFixSpec()
    in_path = Path(input_pdf)
    out_path = Path(output_pdf)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    before_audit = audit_pdf_prepress(in_path, min_line_mm=fix_spec.min_line_mm)

    cmode = (fix_spec.color_mode or "keep").strip().lower()
    need_gs = bool(fix_spec.convert_to_curves) or cmode in ("cmyk", "grayscale")
    actions: List[str] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        work_path = Path(tmpdir) / "gs_pass.pdf"
        if need_gs:
            run_gs_pdfwrite(
                input_pdf=in_path,
                output_pdf=work_path,
                convert_to_curves=bool(fix_spec.convert_to_curves),
                color_mode=cmode,
                preserve_spot_colors=bool(fix_spec.preserve_spot_colors),
            )
            if fix_spec.convert_to_curves:
                actions.append("Shriftlar vektor egri chiziqqa (Curves) o'girildi")
            if cmode == "cmyk":
                actions.append("Rang fazosi CMYK ga o'tkazildi")
            elif cmode == "grayscale":
                actions.append("Rang fazosi Grayscale (1-rang) ga o'tkazildi")
        else:
            work_path.write_bytes(in_path.read_bytes())

        # Vector stream post-processing pass
        need_stream_pass = (
            fix_spec.force_pure_black_k100
            or fix_spec.black_overprint
            or fix_spec.fix_hairlines
            or fix_spec.strip_redundant_clips
        )
        doc = pymupdf.open(str(work_path))
        try:
            if need_stream_pass:
                min_line_pt = mm_to_pt(max(0.05, float(fix_spec.min_line_mm)))
                use_gray = cmode == "grayscale"

                for pno in range(len(doc)):
                    page = doc[pno]
                    pw = float(page.rect.width)
                    ph = float(page.rect.height)
                    page.clean_contents()
                    xrefs = page.get_contents()
                    if xrefs:
                        raw = page.read_contents()
                        new_s, used_op = _rewrite_prepress_stream(
                            raw,
                            page_w_pt=pw,
                            page_h_pt=ph,
                            force_pure_black_k100=bool(fix_spec.force_pure_black_k100),
                            use_gray_black=use_gray,
                            black_overprint=bool(fix_spec.black_overprint),
                            fix_hairlines=bool(fix_spec.fix_hairlines),
                            min_line_pt=min_line_pt,
                            strip_redundant_clips=bool(fix_spec.strip_redundant_clips),
                        )
                        doc.update_stream(xrefs[0], new_s)
                        if used_op:
                            _register_overprint_extgstates(doc, page.xref)

                    visited_forms: Set[int] = set()
                    for fxref in _collect_form_xobjects(doc, page.xref, visited_forms):
                        try:
                            fstream = doc.xref_stream(fxref)
                            if not fstream:
                                continue
                            new_fs, used_fop = _rewrite_prepress_stream(
                                fstream,
                                page_w_pt=pw,
                                page_h_pt=ph,
                                force_pure_black_k100=bool(fix_spec.force_pure_black_k100),
                                use_gray_black=use_gray,
                                black_overprint=bool(fix_spec.black_overprint),
                                fix_hairlines=bool(fix_spec.fix_hairlines),
                                min_line_pt=min_line_pt,
                                strip_redundant_clips=bool(fix_spec.strip_redundant_clips),
                            )
                            doc.update_stream(fxref, new_fs)
                            if used_fop:
                                _register_overprint_extgstates(doc, fxref)
                        except Exception:
                            continue

                if fix_spec.force_pure_black_k100:
                    actions.append("Qora ranglar sof K=100% ga normallandi")
                if fix_spec.black_overprint:
                    actions.append("Qora matn/chiziqlarga Overprint yoqildi")
                if fix_spec.fix_hairlines:
                    actions.append(f"Yupqa chiziqlar ≥ {fix_spec.min_line_mm:g} mm ga ko'tarildi")
                if fix_spec.strip_redundant_clips:
                    actions.append("Ortiqcha to'liq sahifali clipping maskalar tozalandi")

            ensure_font_cap_height(doc)
            doc.save(str(out_path), garbage=3, deflate=True)
        finally:
            doc.close()

    after_audit = audit_pdf_prepress(out_path, min_line_mm=fix_spec.min_line_mm)
    return PrepressFixResult(
        before=before_audit,
        after=after_audit,
        used_ghostscript=need_gs,
        actions_applied=actions,
    )
