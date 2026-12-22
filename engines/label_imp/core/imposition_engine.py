"""
Core Vector Imposition Engine for Sticker / Textile Labels (Nylon, Satin, etc.).

Implements:
- Single-sticker PDF, multi-page PDF, and multi-sticker sheet (e.g., 26 stickers in 1 PDF) automatic splitting.
- Automatic or manual Gear & Copy-Count (N) matching.
- Outer border removal while preserving 100% vector quality (including interior stitch lines and barcodes).
- Color detection & vector color separation (1, 2, or more colors -> separate plates).
- Slot placement (centering if L <= Slot, scaling if L > Slot) and Film Length vertical compression.
- Regmark drawing (horizontal line + 0.7mm downward vertical tick, 0.2mm stroke width).
- 100% Grayscale Black enforcement and audit (`DeviceGray 0.0`).
- Single-file, batch multi-file, and side-by-side (same-gear) combined output in Vector PDF, SVG, and EPS.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path
import sys
import tempfile
from typing import Callable, Dict, List, Optional, Tuple

import pymupdf
from PIL import Image

from core.color_separator import (
    DetectedColor,
    GrayscaleAuditReport,
    create_color_separated_docs,
    detect_design_colors,
    enforce_and_audit_grayscale_black,
)
from core.gear_manager import GearManager, GearMatch
from core.pdf_inspector import (
    PDFDesignInfo,
    inspect_pdf_design,
    inspect_pdf_designs,
    mm_to_pt,
    prepare_borderless_source_doc,
)


def resolve_design_orientation(
    width_mm: float,
    length_mm: float,
    rotation_mode: str = "auto",
) -> Tuple[float, float, int]:
    """
    Resolves effective (width_mm, length_mm, rotation_cw_deg) for a sticker design.
    - "auto": ensures the narrower side is width (eni) and the longer side is length (bo'yi).
              If width_mm > length_mm, rotates 90 deg CW so width = min, length = max.
    - "0":    keep original orientation (0 deg)
    - "90":   rotate 90 deg CW (swaps width and length)
    - "180":  rotate 180 deg (same width and length)
    - "270":  rotate 270 deg CW / 90 deg CCW (swaps width and length)
    """
    mode = (rotation_mode or "auto").strip().lower()
    if mode == "auto":
        if width_mm > length_mm + 0.05:
            return length_mm, width_mm, 90
        return width_mm, length_mm, 0
    try:
        deg = int(mode) % 360
    except ValueError:
        deg = 0
    if deg in (90, 270):
        return length_mm, width_mm, deg
    if deg == 180:
        return width_mm, length_mm, 180
    return width_mm, length_mm, 0


@dataclass
class ImpositionConfig:
    remove_outer_border: bool = True
    separate_colors: bool = True
    # "side_by_side" (plates as columns on one page) or "separate_files" (one PDF per color plate)
    color_output_mode: str = "side_by_side"
    # Label orientation: "auto" (narrower side = width), "0", "90", "180", "270" (CW degrees)
    rotation_mode: str = "auto"
    # Regmark parameters
    regmark_enabled: bool = True
    regmark_stroke_mm: float = 0.2
    regmark_tick_mm: float = 0.7
    # If None or <= 0, horizontal regmark width equals sticker width (e.g. 15mm, 10mm, 20mm)
    regmark_custom_width_mm: Optional[float] = None
    # Side-by-side spacing between columns (mm)
    column_gap_mm: float = 5.0
    max_cylinder_width_mm: float = 0.0  # 0.0 means unlimited
    # Also export SVG / EPS alongside PDF
    export_svg: bool = False
    export_eps: bool = False
    # Optional PDF Prep cleanup & Convert to Curves (qotirish)
    convert_to_curves: bool = False
    fix_hairlines: bool = False
    min_line_mm: float = 0.15
    strip_redundant_clips: bool = False


@dataclass
class StripColumnSpec:
    """Represents one vertical strip column to be placed on an output cylinder plate."""
    title: str
    source_doc: pymupdf.Document
    source_clip_rect_pt: pymupdf.Rect
    width_mm: float
    orig_length_mm: float
    gear_match: GearMatch
    color_info: DetectedColor
    rotation_deg: int = 0  # Clockwise degrees (0, 90, 180, 270)


@dataclass
class ImpositionItemResult:
    input_path: Path
    design_info: PDFDesignInfo
    gear_match: GearMatch
    detected_colors: List[DetectedColor]
    output_files: List[Path] = field(default_factory=list)
    audit_report: Optional[GrayscaleAuditReport] = None
    effective_width_mm: float = 0.0
    effective_length_mm: float = 0.0
    rotation_deg: int = 0

    def __post_init__(self) -> None:
        if self.effective_width_mm <= 0:
            self.effective_width_mm = self.design_info.width_mm
        if self.effective_length_mm <= 0:
            self.effective_length_mm = self.design_info.length_mm


def _draw_regmark_on_page(
    page: pymupdf.Page,
    col_x0_mm: float,
    col_width_mm: float,
    y_mm: float,
    config: ImpositionConfig,
    shape: Optional[pymupdf.Shape] = None,
) -> None:
    """
    Draws a T-shaped regmark at vertical position `y_mm`:
    - Horizontal line of width `col_width_mm` (or `config.regmark_custom_width_mm`), thickness `0.2 mm`.
    - Vertical tick at horizontal center pointing DOWN by `0.7 mm`, thickness `0.2 mm`.
    - Drawn in 100% Grayscale Black (`color=(0,)`).
    If `shape` is provided, appends to that shared Shape (caller finishes/commits once).
    """
    if not config.regmark_enabled:
        return

    stroke_pt = mm_to_pt(config.regmark_stroke_mm)
    tick_pt = mm_to_pt(config.regmark_tick_mm)

    if config.regmark_custom_width_mm and config.regmark_custom_width_mm > 0:
        horiz_w_mm = config.regmark_custom_width_mm
    else:
        horiz_w_mm = col_width_mm

    center_x_mm = col_x0_mm + (col_width_mm / 2.0)
    x0_pt = mm_to_pt(center_x_mm - horiz_w_mm / 2.0)
    x1_pt = mm_to_pt(center_x_mm + horiz_w_mm / 2.0)
    xm_pt = mm_to_pt(center_x_mm)
    y_pt = mm_to_pt(y_mm)

    if shape is not None:
        shape.draw_line(pymupdf.Point(x0_pt, y_pt), pymupdf.Point(x1_pt, y_pt))
        shape.draw_line(pymupdf.Point(xm_pt, y_pt), pymupdf.Point(xm_pt, y_pt + tick_pt))
        return

    local_shape = page.new_shape()
    local_shape.draw_line(pymupdf.Point(x0_pt, y_pt), pymupdf.Point(x1_pt, y_pt))
    local_shape.draw_line(pymupdf.Point(xm_pt, y_pt), pymupdf.Point(xm_pt, y_pt + tick_pt))
    local_shape.finish(color=(0.0,), width=stroke_pt, lineCap=0)
    local_shape.commit(overlay=True)


def _apply_prepress_cleanup_to_columns(
    columns: List[StripColumnSpec],
    config: ImpositionConfig,
) -> Tuple[List[StripColumnSpec], List[pymupdf.Document]]:
    """
    Optionally runs the PDF Prep sanitizer (Ghostscript `-dNoOutputFonts` curves,
    hairline widening, and full-page ghost clip removal) in a single batched pass
    across all unique sticker column documents BEFORE placing/repeating copies on
    the cylinder sheet. This keeps Form XObject reuse intact, leaves regmarks and
    TrimBox untouched, and launches Ghostscript at most once per cylinder plate.
    """
    need_curves = bool(config.convert_to_curves)
    need_hairlines = bool(config.fix_hairlines)
    need_clips = bool(config.strip_redundant_clips)
    if not (need_curves or need_hairlines or need_clips):
        return columns, []

    repo_root = str(Path(__file__).resolve().parents[3])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)

    from engines.pdf_prep.fixer import PrepressFixSpec, fix_pdf_prepress

    unique_docs: List[pymupdf.Document] = []
    doc_id_to_page: Dict[int, int] = {}
    for col in columns:
        did = id(col.source_doc)
        if did not in doc_id_to_page:
            doc_id_to_page[did] = len(unique_docs)
            unique_docs.append(col.source_doc)

    cleaned_by_page: List[pymupdf.Document] = []
    try:
        with tempfile.TemporaryDirectory() as td:
            tmp_dir = Path(td)
            in_pdf = tmp_dir / "columns_in.pdf"
            out_pdf = tmp_dir / "columns_out.pdf"

            batch_in = pymupdf.open()
            try:
                for src in unique_docs:
                    batch_in.insert_pdf(src, from_page=0, to_page=0)
                batch_in.save(str(in_pdf), garbage=2, deflate=True)
            finally:
                batch_in.close()

            spec = PrepressFixSpec(
                convert_to_curves=need_curves,
                color_mode="grayscale" if need_curves else "keep",
                preserve_spot_colors=False,
                force_pure_black_k100=False,
                black_overprint=False,
                fix_hairlines=need_hairlines,
                min_line_mm=max(0.05, float(config.min_line_mm or 0.15)),
                strip_redundant_clips=need_clips,
            )
            fix_pdf_prepress(in_pdf, out_pdf, spec)

            fixed_batch = pymupdf.open(str(out_pdf))
            try:
                if len(fixed_batch) != len(unique_docs):
                    raise RuntimeError(
                        f"Prepress tozalash sahifalar sonini o'zgartirdi ({len(unique_docs)} -> {len(fixed_batch)})"
                    )
                for pno in range(len(fixed_batch)):
                    single = pymupdf.open()
                    single.insert_pdf(fixed_batch, from_page=pno, to_page=pno)
                    cleaned_by_page.append(single)
            finally:
                fixed_batch.close()
    except Exception:
        for d in cleaned_by_page:
            try:
                d.close()
            except Exception:
                pass
        raise

    updated_cols = [
        replace(
            col,
            source_doc=cleaned_by_page[doc_id_to_page[id(col.source_doc)]],
        )
        for col in columns
    ]
    return updated_cols, cleaned_by_page


def build_imposed_pdf_from_columns(
    columns: List[StripColumnSpec],
    config: ImpositionConfig,
) -> Tuple[pymupdf.Document, GrayscaleAuditReport]:
    """
    Places one or more vertical strip columns (each sharing the same Gear / Film length)
    side-by-side onto a new 100% vector PDF document, applies Film Length scaling,
    draws regmarks, and runs the 100% Grayscale Black enforcement & audit module.
    """
    if not columns:
        raise ValueError("At least one StripColumnSpec is required.")

    effective_columns, temp_cleaned_docs = _apply_prepress_cleanup_to_columns(columns, config)
    try:
        film_length_mm = effective_columns[0].gear_match.film_length_mm
        gap_mm = config.column_gap_mm if len(effective_columns) > 1 else 0.0
        total_width_mm = sum(c.width_mm for c in effective_columns) + gap_mm * (len(effective_columns) - 1)

        top_pad_mm = 0.0
        bottom_pad_mm = config.regmark_tick_mm + config.regmark_stroke_mm if config.regmark_enabled else 0.0

        page_w_pt = mm_to_pt(total_width_mm)
        film_h_pt = mm_to_pt(film_length_mm)
        page_h_pt = mm_to_pt(film_length_mm + top_pad_mm + bottom_pad_mm)

        out_doc = pymupdf.open()
        out_page = out_doc.new_page(width=page_w_pt, height=page_h_pt)

        try:
            out_page.set_trimbox(
                pymupdf.Rect(
                    0,
                    0,
                    out_page.mediabox.width,
                    min(film_h_pt, out_page.mediabox.height),
                )
            )
        except Exception:
            pass

        regmark_shape = out_page.new_shape() if config.regmark_enabled else None

        cursor_x_mm = 0.0
        for col in effective_columns:
            gm = col.gear_match
            n_copies = gm.copies_count
            slot_print_mm = gm.slot_printing_length_mm
            slot_film_mm = gm.slot_film_length_mm
            comp_ratio = gm.gear_data.compression_ratio

            if col.orig_length_mm <= slot_print_mm:
                offset_print_mm = (slot_print_mm - col.orig_length_mm) / 2.0
                design_print_h_mm = col.orig_length_mm
            else:
                offset_print_mm = 0.0
                design_print_h_mm = slot_print_mm

            offset_film_mm = offset_print_mm * comp_ratio
            design_film_h_mm = design_print_h_mm * comp_ratio

            col_x0_pt = mm_to_pt(cursor_x_mm)
            col_x1_pt = mm_to_pt(cursor_x_mm + col.width_mm)

            # PyMuPDF show_pdf_page `rotate` is counter-clockwise; convert from CW degrees
            pymupdf_rotate = (-int(col.rotation_deg)) % 360

            for i in range(n_copies):
                slot_y0_mm = top_pad_mm + (i * slot_film_mm)
                design_y0_mm = slot_y0_mm + offset_film_mm
                design_y1_mm = design_y0_mm + design_film_h_mm

                target_rect = pymupdf.Rect(
                    col_x0_pt,
                    mm_to_pt(design_y0_mm),
                    col_x1_pt,
                    mm_to_pt(design_y1_mm),
                )
                out_page.show_pdf_page(
                    target_rect,
                    col.source_doc,
                    0,
                    rotate=pymupdf_rotate,
                    keep_proportion=False,
                    overlay=True,
                )

            if regmark_shape is not None:
                for i in range(n_copies + 1):
                    boundary_y_mm = top_pad_mm + (i * slot_film_mm)
                    _draw_regmark_on_page(
                        out_page,
                        col_x0_mm=cursor_x_mm,
                        col_width_mm=col.width_mm,
                        y_mm=boundary_y_mm,
                        config=config,
                        shape=regmark_shape,
                    )

            cursor_x_mm += col.width_mm + gap_mm

        if regmark_shape is not None:
            regmark_shape.finish(color=(0.0,), width=mm_to_pt(config.regmark_stroke_mm), lineCap=0)
            regmark_shape.commit(overlay=True)

        audit_report = enforce_and_audit_grayscale_black(out_doc)
        return out_doc, audit_report
    finally:
        for td in temp_cleaned_docs:
            try:
                td.close()
            except Exception:
                pass


def _ensure_corel_compatible_pdf(doc: pymupdf.Document) -> None:
    """
    Ensures every /FontDescriptor in `doc` contains `/CapHeight` (required by CorelDRAW's
    PDF import filter; missing `/CapHeight` causes CorelDRAW `OpenDocument` to fail with
    'Object required').
    """
    for xref in range(1, doc.xref_length()):
        try:
            t_type, t_val = doc.xref_get_key(xref, "Type")
            if t_type == "name" and t_val == "/FontDescriptor":
                ch_type, _ = doc.xref_get_key(xref, "CapHeight")
                if ch_type == "null":
                    ascent_type, ascent_val = doc.xref_get_key(xref, "Ascent")
                    cap_h = ascent_val if (ascent_type in ("int", "float") and ascent_val) else "700"
                    doc.xref_set_key(xref, "CapHeight", str(cap_h))
        except Exception:
            continue


def save_output_formats(
    doc: pymupdf.Document,
    pdf_output_path: Path,
    export_svg: bool = False,
    export_eps: bool = False,
) -> List[Path]:
    """Saves the imposed vector PDF and optionally exports vector SVG and EPS files."""
    pdf_output_path.parent.mkdir(parents=True, exist_ok=True)
    _ensure_corel_compatible_pdf(doc)
    # Use garbage=2 (O(N) xref compaction & dead-object removal) instead of garbage=4
    # (O(N^2) stream byte comparison) which hangs for minutes on large multi-column sheets.
    doc.save(pdf_output_path, garbage=2, deflate=True)
    saved: List[Path] = [pdf_output_path]

    if export_svg:
        svg_path = pdf_output_path.with_suffix(".svg")
        svg_text = doc[0].get_svg_image()
        svg_path.write_text(svg_text, encoding="utf-8")
        saved.append(svg_path)

    if export_eps:
        eps_path = pdf_output_path.with_suffix(".eps")
        _export_page_to_eps(doc[0], eps_path)
        saved.append(eps_path)

    return saved


def _export_page_to_eps(page: pymupdf.Page, eps_path: Path) -> None:
    """Exports vector paths of the page to a clean encapsulated PostScript (.eps) file."""
    rect = page.rect
    w_pt = rect.width
    h_pt = rect.height
    lines = [
        "%!PS-Adobe-3.0 EPSF-3.0",
        f"%%BoundingBox: 0 0 {int(round(w_pt))} {int(round(h_pt))}",
        f"%%HiResBoundingBox: 0.0 0.0 {w_pt:.4f} {h_pt:.4f}",
        "%%LanguageLevel: 2",
        "%%Pages: 1",
        "%%EndComments",
        "gsave",
        "0 setgray",
    ]
    for d in page.get_drawings():
        width = d.get("width") or 0.5
        lines.append(f"{width:.4f} setlinewidth")
        lines.append("newpath")
        for item in d.get("items", []):
            kind = item[0]
            if kind == "l":
                p1, p2 = item[1], item[2]
                lines.append(f"{p1.x:.4f} {h_pt - p1.y:.4f} moveto {p2.x:.4f} {h_pt - p2.y:.4f} lineto")
            elif kind == "re":
                r = item[1]
                lines.append(
                    f"{r.x0:.4f} {h_pt - r.y1:.4f} {r.width:.4f} {r.height:.4f} rectstroke"
                )
            elif kind == "c":
                p1, p2, p3, p4 = item[1], item[2], item[3], item[4]
                lines.append(
                    f"{p1.x:.4f} {h_pt - p1.y:.4f} moveto "
                    f"{p2.x:.4f} {h_pt - p2.y:.4f} {p3.x:.4f} {h_pt - p3.y:.4f} {p4.x:.4f} {h_pt - p4.y:.4f} curveto"
                )
        if d.get("fill") is not None and d.get("color") is not None:
            lines.append("gsave fill grestore stroke")
        elif d.get("fill") is not None:
            lines.append("fill")
        else:
            lines.append("stroke")
    lines.append("grestore")
    lines.append("%%EOF")
    eps_path.write_text("\n".join(lines), encoding="ascii")


class ImpositionEngine:
    """High-level orchestrator for single-file, multi-sticker sheet, batch, and combined same-gear imposition."""

    def __init__(self, gear_manager: Optional[GearManager] = None) -> None:
        self.gear_manager = gear_manager or GearManager()

    def expand_pdf_designs(self, pdf_path: Path | str) -> List[PDFDesignInfo]:
        """Returns all individual sticker designs found inside `pdf_path` (1 or N, e.g. 26)."""
        return inspect_pdf_designs(pdf_path)

    def analyze_design_info(
        self,
        info: PDFDesignInfo,
        custom_gear: Optional[int] = None,
        custom_copies: Optional[int] = None,
        remove_outer_border: bool = True,
        rotation_mode: str = "auto",
    ) -> Tuple[PDFDesignInfo, GearMatch, List[DetectedColor]]:
        _, eff_length_mm, _ = resolve_design_orientation(
            info.width_mm, info.length_mm, rotation_mode
        )
        gear_match = self.gear_manager.find_best_gear(
            design_length_mm=eff_length_mm,
            custom_copies=custom_copies,
            custom_gear=custom_gear,
        )
        clean_doc, clip_rect = prepare_borderless_source_doc(
            info.file_path, info=info, remove_border=remove_outer_border
        )
        try:
            colors = detect_design_colors(clean_doc, clip_rect=clip_rect)
        finally:
            clean_doc.close()
        return info, gear_match, colors

    def analyze_file(
        self,
        pdf_path: Path | str,
        custom_gear: Optional[int] = None,
        custom_copies: Optional[int] = None,
        remove_outer_border: bool = True,
        rotation_mode: str = "auto",
    ) -> Tuple[PDFDesignInfo, GearMatch, List[DetectedColor]]:
        info = inspect_pdf_design(pdf_path)
        return self.analyze_design_info(
            info,
            custom_gear=custom_gear,
            custom_copies=custom_copies,
            remove_outer_border=remove_outer_border,
            rotation_mode=rotation_mode,
        )

    def process_design_info(
        self,
        info: PDFDesignInfo,
        output_dir: Path | str,
        config: Optional[ImpositionConfig] = None,
        custom_gear: Optional[int] = None,
        custom_copies: Optional[int] = None,
        src_doc: Optional[pymupdf.Document] = None,
    ) -> ImpositionItemResult:
        """Processes a single `PDFDesignInfo` (either a standalone file or 1 of N stickers on a sheet)."""
        cfg = config or ImpositionConfig()
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        eff_width_mm, eff_length_mm, rot_deg = resolve_design_orientation(
            info.width_mm, info.length_mm, cfg.rotation_mode
        )

        gear_match = self.gear_manager.find_best_gear(
            design_length_mm=eff_length_mm,
            custom_copies=custom_copies,
            custom_gear=custom_gear,
        )

        clean_doc, clip_rect = prepare_borderless_source_doc(
            info.file_path, info=info, remove_border=cfg.remove_outer_border, src_doc=src_doc
        )
        separated_docs: List[Tuple[DetectedColor, pymupdf.Document]] = []
        try:
            detected_colors = detect_design_colors(clean_doc, clip_rect=clip_rect)
            separated_docs = create_color_separated_docs(
                clean_doc,
                detected_colors=detected_colors,
                separate_colors=cfg.separate_colors,
                in_place=True,
            )
            saved_files: List[Path] = []
            last_audit: Optional[GrayscaleAuditReport] = None
            stem = info.output_stem

            if cfg.color_output_mode == "separate_files" and len(separated_docs) > 1:
                for col_info, col_doc in separated_docs:
                    safe_col = col_info.name.split()[0].lower()
                    col_spec = StripColumnSpec(
                        title=f"{stem}_{safe_col}",
                        source_doc=col_doc,
                        source_clip_rect_pt=clip_rect,
                        width_mm=eff_width_mm,
                        orig_length_mm=eff_length_mm,
                        gear_match=gear_match,
                        color_info=col_info,
                        rotation_deg=rot_deg,
                    )
                    imposed_doc, audit = build_imposed_pdf_from_columns([col_spec], cfg)
                    try:
                        out_pdf = out_dir / f"{stem}_val{gear_match.gear}_film{gear_match.film_length_mm:.2f}mm_rang{col_info.color_id}_{safe_col}.pdf"
                        saved_files.extend(
                            save_output_formats(
                                imposed_doc,
                                out_pdf,
                                export_svg=cfg.export_svg,
                                export_eps=cfg.export_eps,
                            )
                        )
                        last_audit = audit
                    finally:
                        imposed_doc.close()
            else:
                columns = [
                    StripColumnSpec(
                        title=f"{stem}_{col_info.name}",
                        source_doc=col_doc,
                        source_clip_rect_pt=clip_rect,
                        width_mm=eff_width_mm,
                        orig_length_mm=eff_length_mm,
                        gear_match=gear_match,
                        color_info=col_info,
                        rotation_deg=rot_deg,
                    )
                    for col_info, col_doc in separated_docs
                ]
                imposed_doc, audit = build_imposed_pdf_from_columns(columns, cfg)
                try:
                    color_tag = f"_{len(separated_docs)}rang" if len(separated_docs) > 1 else ""
                    out_pdf = out_dir / f"{stem}_val{gear_match.gear}_film{gear_match.film_length_mm:.2f}mm{color_tag}.pdf"
                    saved_files.extend(
                        save_output_formats(
                            imposed_doc,
                            out_pdf,
                            export_svg=cfg.export_svg,
                            export_eps=cfg.export_eps,
                        )
                    )
                    last_audit = audit
                finally:
                    imposed_doc.close()

            return ImpositionItemResult(
                input_path=info.file_path,
                design_info=info,
                gear_match=gear_match,
                detected_colors=detected_colors,
                output_files=saved_files,
                audit_report=last_audit,
                effective_width_mm=eff_width_mm,
                effective_length_mm=eff_length_mm,
                rotation_deg=rot_deg,
            )
        finally:
            closed_ids: set[int] = set()
            for _, d in separated_docs:
                if id(d) not in closed_ids:
                    closed_ids.add(id(d))
                    d.close()
            if id(clean_doc) not in closed_ids:
                clean_doc.close()

    def process_single_file(
        self,
        pdf_path: Path | str,
        output_dir: Path | str,
        config: Optional[ImpositionConfig] = None,
        custom_gear: Optional[int] = None,
        custom_copies: Optional[int] = None,
    ) -> ImpositionItemResult:
        """
        Processes a file. If the file contains multiple stickers on a sheet, processes all of them
        and returns a combined summary result (or use `process_all_designs_in_file` for per-sticker results).
        """
        designs = inspect_pdf_designs(pdf_path)
        if len(designs) == 1:
            return self.process_design_info(
                designs[0],
                output_dir=output_dir,
                config=config,
                custom_gear=custom_gear,
                custom_copies=custom_copies,
            )

        all_results = self.process_all_designs_in_file(
            pdf_path,
            output_dir=output_dir,
            config=config,
            custom_gear=custom_gear,
            custom_copies=custom_copies,
        )
        merged = all_results[0]
        for r in all_results[1:]:
            merged.output_files.extend(r.output_files)
        return merged

    def process_all_designs_in_file(
        self,
        pdf_path: Path | str,
        output_dir: Path | str,
        config: Optional[ImpositionConfig] = None,
        custom_gear: Optional[int] = None,
        custom_copies: Optional[int] = None,
    ) -> List[ImpositionItemResult]:
        designs = inspect_pdf_designs(pdf_path)
        src_doc = pymupdf.open(pdf_path)
        try:
            return [
                self.process_design_info(
                    d,
                    output_dir=output_dir,
                    config=config,
                    custom_gear=custom_gear,
                    custom_copies=custom_copies,
                    src_doc=src_doc,
                )
                for d in designs
            ]
        finally:
            src_doc.close()

    def process_batch_combined_by_gear(
        self,
        items_or_paths: List[PDFDesignInfo | Path | str],
        output_dir: Path | str,
        config: Optional[ImpositionConfig] = None,
        overrides: Optional[Dict[str, Tuple[Optional[int], Optional[int]]]] = None,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        group_by_file: bool = False,
    ) -> List[ImpositionItemResult]:
        """
        Groups multiple sticker designs (across multiple files OR 26 stickers extracted from 1 sheet)
        that match the SAME Gear (val) and places their columns side-by-side onto combined cylinder PDF(s).
        When `group_by_file=True`, designs are grouped by `(source_file, gear)` so each uploaded file
        produces its own separate imposed PDF(s) named after that file.
        """
        cfg = config or ImpositionConfig()
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        overrides = overrides or {}

        design_infos: List[PDFDesignInfo] = []
        for entry in items_or_paths:
            if isinstance(entry, PDFDesignInfo):
                design_infos.append(entry)
            else:
                design_infos.extend(inspect_pdf_designs(entry))

        total_items = max(1, len(design_infos))
        total_steps = total_items * 2 + 1
        current_step = 0

        def report(msg: str) -> None:
            if progress_callback is not None:
                progress_callback(min(current_step, total_steps), total_steps, msg)

        grouped: Dict[Tuple[Optional[Path], int], List[Tuple[PDFDesignInfo, GearMatch, float, float, int]]] = {}
        results_map: Dict[str, ImpositionItemResult] = {}
        src_docs: Dict[Path, pymupdf.Document] = {}

        try:
            # Open each unique source PDF once instead of reopening per page/design
            for info in design_infos:
                if info.file_path not in src_docs:
                    src_docs[info.file_path] = pymupdf.open(info.file_path)

            for idx, info in enumerate(design_infos, start=1):
                current_step += 1
                report(f"[{idx}/{total_items}] Tahlil qilinmoqda: {info.display_name}...")
                key = info.item_key
                c_gear, c_copies = overrides.get(key, overrides.get(str(info.file_path), (None, None)))
                eff_w, eff_l, rot_deg = resolve_design_orientation(
                    info.width_mm, info.length_mm, cfg.rotation_mode
                )
                match = self.gear_manager.find_best_gear(
                    design_length_mm=eff_l,
                    custom_copies=c_copies,
                    custom_gear=c_gear,
                )
                group_key = (info.file_path if group_by_file else None, match.gear)
                grouped.setdefault(group_key, []).append((info, match, eff_w, eff_l, rot_deg))
                if key not in results_map:
                    results_map[key] = ImpositionItemResult(
                        input_path=info.file_path,
                        design_info=info,
                        gear_match=match,
                        detected_colors=[],
                        effective_width_mm=eff_w,
                        effective_length_mm=eff_l,
                        rotation_deg=rot_deg,
                    )

            for (group_file, gear_num), group_items in grouped.items():
                open_docs: List[pymupdf.Document] = []
                sep_cache: Dict[str, Tuple[pymupdf.Rect, List[Tuple[DetectedColor, pymupdf.Document]]]] = {}
                try:
                    all_cols_with_owner: List[Tuple[str, StripColumnSpec]] = []
                    for info, match, eff_w, eff_l, rot_deg in group_items:
                        current_step += 1
                        if info.item_key in sep_cache:
                            clip_rect, sep_docs = sep_cache[info.item_key]
                        else:
                            report(f"{gear_num} val uchun rang va hoshiya tayyorlanmoqda: {info.display_name}...")
                            clean_doc, clip_rect = prepare_borderless_source_doc(
                                info.file_path,
                                info=info,
                                remove_border=cfg.remove_outer_border,
                                src_doc=src_docs[info.file_path],
                            )
                            cols = detect_design_colors(clean_doc, clip_rect=clip_rect)
                            results_map[info.item_key].detected_colors = cols
                            sep_docs = create_color_separated_docs(
                                clean_doc,
                                detected_colors=cols,
                                separate_colors=cfg.separate_colors,
                                in_place=True,
                            )
                            reused_clean = any(d is clean_doc for _, d in sep_docs)
                            if not reused_clean:
                                clean_doc.close()
                            for _, col_doc in sep_docs:
                                open_docs.append(col_doc)
                            sep_cache[info.item_key] = (clip_rect, sep_docs)

                        for col_info, col_doc in sep_docs:
                            all_cols_with_owner.append(
                                (
                                    info.item_key,
                                    StripColumnSpec(
                                        title=f"{info.output_stem}_{col_info.name}",
                                        source_doc=col_doc,
                                        source_clip_rect_pt=clip_rect,
                                        width_mm=eff_w,
                                        orig_length_mm=eff_l,
                                        gear_match=match,
                                        color_info=col_info,
                                        rotation_deg=rot_deg,
                                    ),
                                )
                            )

                    batches: List[List[Tuple[str, StripColumnSpec]]] = []
                    current_batch: List[Tuple[str, StripColumnSpec]] = []
                    current_width = 0.0

                    for owner_key, spec in all_cols_with_owner:
                        added_w = spec.width_mm if not current_batch else (cfg.column_gap_mm + spec.width_mm)
                        if (
                            cfg.max_cylinder_width_mm > 0
                            and current_batch
                            and (current_width + added_w) > cfg.max_cylinder_width_mm
                        ):
                            batches.append(current_batch)
                            current_batch = [(owner_key, spec)]
                            current_width = spec.width_mm
                        else:
                            current_batch.append((owner_key, spec))
                            current_width += added_w
                    if current_batch:
                        batches.append(current_batch)

                    film_len = group_items[0][1].film_length_mm
                    for b_idx, batch in enumerate(batches, start=1):
                        report(f"{gear_num} val ({b_idx}/{len(batches)}) umumiy PDF va Grayscale Audit bajarilmoqda...")
                        batch_specs = [s for _, s in batch]
                        imposed_doc, audit = build_imposed_pdf_from_columns(batch_specs, cfg)
                        try:
                            suffix = f"_part{b_idx}" if len(batches) > 1 else ""
                            if group_file is not None:
                                out_pdf = out_dir / f"{group_file.stem}_val{gear_num}_film{film_len:.2f}mm{suffix}.pdf"
                            else:
                                names_tag = "_".join(
                                    dict.fromkeys(results_map[k].design_info.output_stem for k, _ in batch)
                                )[:40]
                                out_pdf = out_dir / f"combined_val{gear_num}_film{film_len:.2f}mm_{names_tag}{suffix}.pdf"
                            saved = save_output_formats(
                                imposed_doc,
                                out_pdf,
                                export_svg=cfg.export_svg,
                                export_eps=cfg.export_eps,
                            )
                            for owner_key, _ in batch:
                                res = results_map[owner_key]
                                for sf in saved:
                                    if sf not in res.output_files:
                                        res.output_files.append(sf)
                                res.audit_report = audit
                        finally:
                            imposed_doc.close()
                finally:
                    for d in open_docs:
                        try:
                            d.close()
                        except Exception:
                            pass
        finally:
            for d in src_docs.values():
                try:
                    d.close()
                except Exception:
                    pass

        current_step = total_steps
        report("Barcha fayllar muvaffaqiyatli yakunlandi!")
        return list(results_map.values())

    def render_preview_images(
        self,
        design_or_path: PDFDesignInfo | Path | str,
        config: Optional[ImpositionConfig] = None,
        custom_gear: Optional[int] = None,
        custom_copies: Optional[int] = None,
        dpi: int = 180,
    ) -> Tuple[Image.Image, Image.Image, PDFDesignInfo, GearMatch, List[DetectedColor], GrayscaleAuditReport]:
        """
        Renders (original_pil_image, imposed_pil_image, info, gear_match, detected_colors, audit_report)
        for live visual preview in the GUI. Works for both single-sticker files and individual stickers
        extracted from a 26-sticker sheet.
        """
        cfg = config or ImpositionConfig()
        info = design_or_path if isinstance(design_or_path, PDFDesignInfo) else inspect_pdf_design(design_or_path)
        eff_w, eff_l, rot_deg = resolve_design_orientation(
            info.width_mm, info.length_mm, cfg.rotation_mode
        )
        gear_match = self.gear_manager.find_best_gear(
            design_length_mm=eff_l,
            custom_copies=custom_copies,
            custom_gear=custom_gear,
        )

        # Render original sticker region
        orig_doc = pymupdf.open(info.file_path)
        try:
            orig_pix = orig_doc[info.page_index].get_pixmap(
                dpi=dpi, alpha=False, clip=info.design_rect_pt
            )
            orig_img = Image.open(BytesIO(orig_pix.tobytes("png")))
        finally:
            orig_doc.close()

        clean_doc, clip_rect = prepare_borderless_source_doc(
            info.file_path, info=info, remove_border=cfg.remove_outer_border
        )
        try:
            detected_colors = detect_design_colors(clean_doc, clip_rect=clip_rect)
            sep_docs = create_color_separated_docs(
                clean_doc, detected_colors=detected_colors, separate_colors=cfg.separate_colors
            )
            try:
                columns = [
                    StripColumnSpec(
                        title=f"{info.output_stem}_{col_info.name}",
                        source_doc=col_doc,
                        source_clip_rect_pt=clip_rect,
                        width_mm=eff_w,
                        orig_length_mm=eff_l,
                        gear_match=gear_match,
                        color_info=col_info,
                        rotation_deg=rot_deg,
                    )
                    for col_info, col_doc in sep_docs
                ]
                imposed_doc, audit = build_imposed_pdf_from_columns(columns, cfg)
                try:
                    imp_pix = imposed_doc[0].get_pixmap(dpi=dpi, alpha=False)
                    imp_img = Image.open(BytesIO(imp_pix.tobytes("png")))
                finally:
                    imposed_doc.close()
            finally:
                for _, d in sep_docs:
                    d.close()
        finally:
            clean_doc.close()

        return orig_img, imp_img, info, gear_match, detected_colors, audit
