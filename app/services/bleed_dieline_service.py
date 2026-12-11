"""Service wrapper for Bleed & Pichoq Ustasi (2B — Auto-Bleed, CutContour, Crease, Hangtag Hole)."""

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
from engines.bleed_dieline.bleed_engine import (
    BleedDielineSpec,
    build_bleed_and_dieline_docs,
    inspect_page_for_bleed,
)


def _sanitize_stem(text: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_\-]+", "_", text.strip())
    clean = re.sub(r"_+", "_", clean).strip("_")
    return clean or "bleed"


def _render_page_png(page: pymupdf.Page, out_path: Path, max_px: int = 1000) -> Tuple[int, int]:
    rect = page.rect
    max_side = max(rect.width, rect.height, 1.0)
    zoom = min(2.5, max_px / max_side)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    pix.save(str(out_path))
    return pix.width, pix.height


def inspect_pdfs_for_bleed(
    uploaded_files: Optional[List[Tuple[str, bytes]]] = None,
    from_job_id: Optional[str] = None,
    from_filenames: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Saves uploaded/handed-off PDFs into `bleed_src` job and inspects trim/bleed/edge colors."""
    sources: List[Tuple[str, bytes]] = []
    if from_job_id and from_filenames:
        for fn in from_filenames:
            if not fn:
                continue
            p = get_job_output_file(from_job_id, fn)
            if p.suffix.lower() == ".pdf":
                sources.append((p.name, p.read_bytes()))
    for name, raw in (uploaded_files or []):
        if not name:
            continue
        safe = Path(name).name
        if safe.lower().endswith(".pdf"):
            sources.append((safe, raw))

    if not sources:
        raise ValueError("Kamida bitta .pdf fayl yuklang yoki boshqa utilitdan yuboring.")

    job_id, job_dir = create_job("bleed_src")
    in_dir = job_dir / "inputs"
    out_dir = job_dir / "outputs"

    stored_files: List[Dict[str, Any]] = []
    items_meta: List[Dict[str, Any]] = []
    global_idx = 0

    for file_idx, (orig_name, raw_bytes) in enumerate(sources):
        safe_name = Path(orig_name).name
        stored_name = f"{file_idx + 1:02d}_{_sanitize_stem(Path(safe_name).stem)[:40]}.pdf"
        pdf_path = in_dir / stored_name
        pdf_path.write_bytes(raw_bytes)

        doc = pymupdf.open(str(pdf_path))
        try:
            page_count = len(doc)
            stored_files.append({
                "file_index": file_idx,
                "orig_filename": safe_name,
                "stored_filename": stored_name,
                "page_count": page_count,
            })
            for pno in range(page_count):
                global_idx += 1
                page = doc[pno]
                meta = inspect_page_for_bleed(page, page_index=pno)
                preview_name = f"src_{global_idx:03d}_p{pno + 1:02d}.png"
                px_w, px_h = _render_page_png(page, out_dir / preview_name, max_px=1000)
                label = (
                    f"{Path(safe_name).stem} ({pno + 1}-bet)"
                    if page_count > 1
                    else Path(safe_name).stem
                )
                items_meta.append({
                    "id": f"f{file_idx}_p{pno}",
                    "index": global_idx,
                    "file_index": file_idx,
                    "filename": safe_name,
                    "stored_filename": stored_name,
                    "page_index": pno,
                    "page_number": pno + 1,
                    "label": label,
                    **meta.to_dict(),
                    "preview_file": preview_name,
                    "preview_px": [px_w, px_h],
                })
        finally:
            doc.close()

    if not items_meta:
        raise ValueError("Yuklangan PDF fayllarda sahifalar topilmadi.")

    payload = {
        "source_job_id": job_id,
        "tool": "bleed_src",
        "files_count": len(stored_files),
        "total_pages": len(items_meta),
        "source_files": stored_files,
        "items": items_meta,
    }
    save_job_meta(job_id, payload)
    return payload


def run_bleed_dieline_job(
    source_job_id: str,
    item_ids: Optional[List[str]] = None,
    bleed_mode: str = "edge_clamp",
    bleed_top_mm: float = 2.0,
    bleed_bottom_mm: float = 2.0,
    bleed_left_mm: float = 2.0,
    bleed_right_mm: float = 2.0,
    solid_color_hex: str = "auto",
    cut_enabled: bool = True,
    cut_spot_name: str = "CutContour",
    cut_shape: str = "rect",
    corner_radius_mm: float = 0.0,
    cut_inset_mm: float = 0.0,
    cut_stroke_pt: float = 0.25,
    include_cutcontour_on_design: bool = True,
    export_separate_dieline: bool = True,
    hole_enabled: bool = False,
    hole_diameter_mm: float = 4.0,
    hole_position: str = "top-center",
    hole_offset_mm: float = 7.0,
    hole_custom_x_mm: Optional[float] = None,
    hole_custom_y_mm: Optional[float] = None,
    crease_enabled: bool = False,
    crease_axis: str = "horizontal",
    crease_position_mm: Optional[float] = None,
) -> Dict[str, Any]:
    """Generates print-ready bled design PDFs AND separate clean dieline PDFs."""
    src_dir = get_job_dir(source_job_id)
    src_in_dir = src_dir / "inputs"
    src_meta = load_job_meta(source_job_id)

    all_items = src_meta.get("items", [])
    if item_ids:
        wanted = set(item_ids)
        selected = [it for it in all_items if str(it["id"]) in wanted]
    else:
        selected = list(all_items)

    if not selected:
        raise ValueError("Kamida bitta sahifani tanlang.")

    spec = BleedDielineSpec(
        bleed_mode=bleed_mode,
        bleed_top_mm=bleed_top_mm,
        bleed_bottom_mm=bleed_bottom_mm,
        bleed_left_mm=bleed_left_mm,
        bleed_right_mm=bleed_right_mm,
        solid_color_hex=solid_color_hex,
        cut_enabled=cut_enabled,
        cut_spot_name=cut_spot_name,
        cut_shape=cut_shape,
        corner_radius_mm=corner_radius_mm,
        cut_inset_mm=cut_inset_mm,
        cut_stroke_pt=cut_stroke_pt,
        include_cutcontour_on_design=include_cutcontour_on_design,
        export_separate_dieline=export_separate_dieline,
        hole_enabled=hole_enabled,
        hole_diameter_mm=hole_diameter_mm,
        hole_position=hole_position,
        hole_offset_mm=hole_offset_mm,
        hole_custom_x_mm=hole_custom_x_mm,
        hole_custom_y_mm=hole_custom_y_mm,
        crease_enabled=crease_enabled,
        crease_axis=crease_axis,
        crease_position_mm=crease_position_mm,
    )

    job_id, job_dir = create_job("bleed")
    out_dir = job_dir / "outputs"

    output_files_meta: List[Dict[str, Any]] = []
    design_files: List[str] = []
    dieline_files: List[str] = []
    items_out: List[Dict[str, Any]] = []

    merged_design = pymupdf.open()
    merged_dieline = pymupdf.open()
    try:
        for idx, it in enumerate(selected, start=1):
            pdf_path = src_in_dir / Path(str(it["stored_filename"])).name
            pno = int(it["page_index"])
            stem = _sanitize_stem(str(it.get("label") or it["filename"]))[:26]

            d_doc, dl_doc, geom = build_bleed_and_dieline_docs(pdf_path, pno, spec)
            try:
                d_fname = f"{idx:02d}_{stem}_bleed.pdf"
                d_path = out_dir / d_fname
                d_doc.save(str(d_path), garbage=3, deflate=True)
                d_thumb = f"{idx:02d}_bleed_thumb.png"
                _render_page_png(d_doc[0], out_dir / d_thumb, max_px=650)
                merged_design.insert_pdf(d_doc)
                design_files.append(d_fname)

                d_size = round(d_path.stat().st_size / 1024, 1)
                output_files_meta.append({
                    "filename": d_fname,
                    "size_kb": d_size,
                    "role": "design",
                    "width_mm": geom["full_w_mm"],
                    "height_mm": geom["full_h_mm"],
                    "preview_file": d_fname,
                    "thumb_file": d_thumb,
                })

                dl_fname: Optional[str] = None
                if dl_doc is not None:
                    dl_fname = f"{idx:02d}_{stem}_dieline.pdf"
                    dl_path = out_dir / dl_fname
                    dl_doc.save(str(dl_path), garbage=3, deflate=True)
                    merged_dieline.insert_pdf(dl_doc)
                    dieline_files.append(dl_fname)
                    output_files_meta.append({
                        "filename": dl_fname,
                        "size_kb": round(dl_path.stat().st_size / 1024, 1),
                        "role": "dieline",
                        "width_mm": geom["full_w_mm"],
                        "height_mm": geom["full_h_mm"],
                        "preview_file": dl_fname,
                        "thumb_file": None,
                    })

                items_out.append({
                    "index": idx,
                    "label": str(it["label"]),
                    "design_file": d_fname,
                    "dieline_file": dl_fname,
                    "thumb_file": d_thumb,
                    "size_kb": d_size,
                    **geom,
                })
            finally:
                d_doc.close()
                if dl_doc is not None:
                    dl_doc.close()

        combined_design_file: Optional[str] = None
        if len(merged_design) > 1:
            combined_design_file = f"00_barcha_bleed_{len(merged_design)}bet.pdf"
            cp = out_dir / combined_design_file
            merged_design.save(str(cp), garbage=3, deflate=True)
            output_files_meta.insert(0, {
                "filename": combined_design_file,
                "size_kb": round(cp.stat().st_size / 1024, 1),
                "role": "combined",
                "width_mm": items_out[0]["full_w_mm"],
                "height_mm": items_out[0]["full_h_mm"],
                "preview_file": combined_design_file,
                "thumb_file": items_out[0]["thumb_file"],
            })

        combined_dieline_file: Optional[str] = None
        if len(merged_dieline) > 1:
            combined_dieline_file = f"00_barcha_dieline_{len(merged_dieline)}bet.pdf"
            dlp = out_dir / combined_dieline_file
            merged_dieline.save(str(dlp), garbage=3, deflate=True)
            output_files_meta.insert(1 if combined_design_file else 0, {
                "filename": combined_dieline_file,
                "size_kb": round(dlp.stat().st_size / 1024, 1),
                "role": "combined_dieline",
                "width_mm": items_out[0]["full_w_mm"],
                "height_mm": items_out[0]["full_h_mm"],
                "preview_file": combined_dieline_file,
                "thumb_file": None,
            })
    finally:
        merged_design.close()
        merged_dieline.close()

    all_pdf_names = [f["filename"] for f in output_files_meta]
    zip_filename: Optional[str] = None
    if len(all_pdf_names) > 1:
        zip_path = bundle_job_outputs_zip(job_id, all_pdf_names)
        zip_filename = zip_path.name

    primary_file = combined_design_file or design_files[0]
    first = items_out[0]
    payload = {
        "job_id": job_id,
        "tool": "bleed",
        "source_job_id": source_job_id,
        "items_count": len(items_out),
        "items": items_out,
        "design_files": design_files,
        "dieline_files": dieline_files,
        "combined_design_file": combined_design_file,
        "combined_dieline_file": combined_dieline_file,
        "primary_file": primary_file,
        "primary_dieline_file": dieline_files[0] if dieline_files else None,
        "trim_w_mm": first["trim_w_mm"],
        "trim_h_mm": first["trim_h_mm"],
        "output_files": output_files_meta,
        "zip_file": zip_filename,
        "outputs": all_pdf_names,
    }
    save_job_meta(job_id, payload)
    return payload
