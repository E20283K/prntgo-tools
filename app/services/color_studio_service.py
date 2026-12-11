"""Service wrapper for Rang Ustasi (2A — Color Inspector, Merge/Replace & Separation Plates)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf

from app.jobs import (
    bundle_job_outputs_zip,
    create_job,
    get_job_dir,
    get_job_output_file,
    load_job_meta,
    save_job_meta,
)
from engines.color_studio.color_engine import (
    ColorActionSpec,
    PlateExportOptions,
    export_color_plates,
    inspect_pdf_colors,
    remap_pdf_colors,
)
from engines.design_extractor.extractor_engine import pt_to_mm


def _sanitize_stem(text: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_\-]+", "_", text.strip())
    clean = re.sub(r"_+", "_", clean).strip("_")
    return clean or "rang"


def _render_page_png(page: pymupdf.Page, out_path: Path, max_px: int = 900) -> Tuple[int, int]:
    rect = page.rect
    max_side = max(rect.width, rect.height, 1.0)
    zoom = min(2.5, max_px / max_side)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    pix.save(str(out_path))
    return pix.width, pix.height


def inspect_pdf_for_colors(
    uploaded_file: Optional[Tuple[str, bytes]] = None,
    from_job_id: Optional[str] = None,
    from_filename: Optional[str] = None,
    tolerance: float = 0.04,
) -> Dict[str, Any]:
    """Saves source PDF into `color_src` job, renders preview, and inspects all vector colors."""
    if from_job_id and from_filename:
        p = get_job_output_file(from_job_id, from_filename)
        orig_name, raw_bytes = p.name, p.read_bytes()
    elif uploaded_file is not None:
        orig_name, raw_bytes = uploaded_file
    else:
        raise ValueError("Kamida bitta .pdf fayl yuklang yoki boshqa utilitdan yuboring.")

    safe_name = Path(orig_name).name
    if not safe_name.lower().endswith(".pdf"):
        raise ValueError("Faqat .pdf fayl qo'llab-quvvatlanadi.")

    job_id, job_dir = create_job("color_src")
    in_dir = job_dir / "inputs"
    out_dir = job_dir / "outputs"

    stored_name = f"src_{_sanitize_stem(Path(safe_name).stem)[:36]}.pdf"
    pdf_path = in_dir / stored_name
    pdf_path.write_bytes(raw_bytes)

    swatches = inspect_pdf_colors(pdf_path, tolerance=tolerance)

    doc = pymupdf.open(str(pdf_path))
    try:
        page_count = len(doc)
        if page_count == 0:
            raise ValueError("PDF faylda sahifa topilmadi.")
        page0 = doc[0]
        w_mm = round(pt_to_mm(page0.rect.width), 2)
        h_mm = round(pt_to_mm(page0.rect.height), 2)
        preview_name = "src_preview.png"
        px_w, px_h = _render_page_png(page0, out_dir / preview_name, max_px=1000)
    finally:
        doc.close()

    payload = {
        "source_job_id": job_id,
        "tool": "color_src",
        "filename": safe_name,
        "stored_filename": stored_name,
        "page_count": page_count,
        "width_mm": w_mm,
        "height_mm": h_mm,
        "tolerance": float(tolerance),
        "preview_file": preview_name,
        "preview_px": [px_w, px_h],
        "colors": [s.to_dict() for s in swatches],
    }
    save_job_meta(job_id, payload)
    return payload


def reinspect_colors_in_job(source_job_id: str, tolerance: float = 0.04) -> Dict[str, Any]:
    """Re-runs color clustering on an existing `color_src` job with a new tolerance slider value."""
    src_dir = get_job_dir(source_job_id)
    src_meta = load_job_meta(source_job_id)
    pdf_path = src_dir / "inputs" / Path(str(src_meta["stored_filename"])).name
    swatches = inspect_pdf_colors(pdf_path, tolerance=tolerance)
    src_meta["tolerance"] = float(tolerance)
    src_meta["colors"] = [s.to_dict() for s in swatches]
    save_job_meta(source_job_id, src_meta)
    return src_meta


def run_color_studio_job(
    source_job_id: str,
    actions: List[Dict[str, Any]],
    export_plates: bool = True,
    mirror_x: bool = False,
    negative: bool = False,
    trapping_mm: float = 0.0,
    registration_marks: bool = False,
    tolerance: Optional[float] = None,
) -> Dict[str, Any]:
    """Applies color merge/replace/delete actions and optionally exports 100% Grayscale Black plates."""
    src_dir = get_job_dir(source_job_id)
    src_meta = load_job_meta(source_job_id)
    in_pdf = src_dir / "inputs" / Path(str(src_meta["stored_filename"])).name
    orig_stem = _sanitize_stem(Path(str(src_meta.get("filename", "rang"))).stem)[:24]
    tol = float(tolerance) if tolerance is not None else float(src_meta.get("tolerance", 0.04))

    action_specs: List[ColorActionSpec] = []
    for raw in actions:
        rgb_raw = raw.get("rgb") or [0.0, 0.0, 0.0]
        action_specs.append(
            ColorActionSpec(
                id=str(raw.get("id") or ""),
                source_rgb=(float(rgb_raw[0]), float(rgb_raw[1]), float(rgb_raw[2])),
                source_spot=raw.get("spot_name") or None,
                action=str(raw.get("action") or "keep"),
                target_id=raw.get("target_id") or None,
                target_hex=raw.get("target_hex") or None,
                target_pure_k100=bool(raw.get("target_pure_k100", False)),
            )
        )

    job_id, job_dir = create_job("color_studio")
    out_dir = job_dir / "outputs"

    remapped_fname = f"00_{orig_stem}_ranglar.pdf"
    remapped_path = out_dir / remapped_fname
    remap_pdf_colors(in_pdf, remapped_path, action_specs, tolerance=max(0.03, tol + 0.01))

    # Inspect surviving colors after remapping
    final_swatches = inspect_pdf_colors(remapped_path, tolerance=max(0.04, tol))

    output_files_meta: List[Dict[str, Any]] = []
    rdoc = pymupdf.open(str(remapped_path))
    try:
        w_mm = round(pt_to_mm(rdoc[0].rect.width), 2)
        h_mm = round(pt_to_mm(rdoc[0].rect.height), 2)
        remapped_thumb = "00_ranglar_preview.png"
        _render_page_png(rdoc[0], out_dir / remapped_thumb, max_px=900)
    finally:
        rdoc.close()

    output_files_meta.append({
        "filename": remapped_fname,
        "size_kb": round(remapped_path.stat().st_size / 1024, 1),
        "role": "remapped",
        "width_mm": w_mm,
        "height_mm": h_mm,
        "preview_file": remapped_fname,
        "thumb_file": remapped_thumb,
    })

    plates_meta: List[Dict[str, Any]] = []
    plate_filenames: List[str] = []
    combined_plates_file: Optional[str] = None

    if export_plates and final_swatches:
        plate_opts = PlateExportOptions(
            mirror_x=bool(mirror_x),
            negative=bool(negative),
            trapping_mm=float(trapping_mm or 0.0),
            registration_marks=bool(registration_marks),
        )
        plate_items = export_color_plates(
            remapped_path,
            final_swatches,
            out_dir=out_dir,
            options=plate_opts,
            tolerance=max(0.05, tol + 0.02),
            stem=orig_stem,
        )
        merged_plates = pymupdf.open()
        try:
            for pit in plate_items:
                p_path: Path = pit["path"]
                p_fname: str = pit["filename"]
                pdoc = pymupdf.open(str(p_path))
                try:
                    t_name = f"plate_{pit['index']:02d}_thumb.png"
                    _render_page_png(pdoc[0], out_dir / t_name, max_px=700)
                    merged_plates.insert_pdf(pdoc)
                finally:
                    pdoc.close()

                size_kb = round(p_path.stat().st_size / 1024, 1)
                plate_filenames.append(p_fname)
                output_files_meta.append({
                    "filename": p_fname,
                    "size_kb": size_kb,
                    "role": "plate",
                    "width_mm": pit["width_mm"],
                    "height_mm": pit["height_mm"],
                    "preview_file": p_fname,
                    "thumb_file": t_name,
                })
                plates_meta.append({
                    "index": pit["index"],
                    "swatch": pit["swatch"],
                    "filename": p_fname,
                    "thumb_file": t_name,
                    "width_mm": pit["width_mm"],
                    "height_mm": pit["height_mm"],
                    "size_kb": size_kb,
                })

            if len(plate_items) > 1 and len(merged_plates) > 1:
                combined_plates_file = f"00_{orig_stem}_barcha_plyonkalar_{len(plate_items)}rang.pdf"
                cp_path = out_dir / combined_plates_file
                merged_plates.save(str(cp_path), garbage=3, deflate=True)
                output_files_meta.insert(1, {
                    "filename": combined_plates_file,
                    "size_kb": round(cp_path.stat().st_size / 1024, 1),
                    "role": "combined_plates",
                    "width_mm": plates_meta[0]["width_mm"],
                    "height_mm": plates_meta[0]["height_mm"],
                    "preview_file": combined_plates_file,
                    "thumb_file": plates_meta[0]["thumb_file"],
                })
        finally:
            merged_plates.close()

    all_pdf_names = [f["filename"] for f in output_files_meta]
    zip_filename: Optional[str] = None
    if len(all_pdf_names) > 1:
        zip_path = bundle_job_outputs_zip(job_id, all_pdf_names)
        zip_filename = zip_path.name

    payload = {
        "job_id": job_id,
        "tool": "color_studio",
        "source_job_id": source_job_id,
        "remapped_file": remapped_fname,
        "remapped_thumb": remapped_thumb,
        "final_colors": [s.to_dict() for s in final_swatches],
        "plates_count": len(plates_meta),
        "plates": plates_meta,
        "plate_files": plate_filenames,
        "combined_plates_file": combined_plates_file,
        "primary_file": remapped_fname,
        "output_files": output_files_meta,
        "zip_file": zip_filename,
        "outputs": all_pdf_names,
    }
    save_job_meta(job_id, payload)
    return payload
