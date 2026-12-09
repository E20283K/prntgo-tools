"""Service wrapper for Label Frame Resizer & Sewing Allowance utility."""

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
from engines.label_resizer.resizer_engine import (
    ResizeSpec,
    inspect_page_for_resize,
    resize_pdf_page_to_doc,
)


def _sanitize_stem(text: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_\-]+", "_", text.strip())
    clean = re.sub(r"_+", "_", clean).strip("_")
    return clean or "etiketka"


def _render_page_png(page: pymupdf.Page, out_path: Path, max_px: int = 1200) -> Tuple[int, int]:
    rect = page.rect
    max_side = max(rect.width, rect.height, 1.0)
    zoom = min(2.5, max_px / max_side)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    pix.save(str(out_path))
    return pix.width, pix.height


def inspect_pdfs_for_resize(
    uploaded_files: Optional[List[Tuple[str, bytes]]] = None,
    from_job_id: Optional[str] = None,
    from_filenames: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Saves uploaded or handed-off PDF file(s) into a fresh `resizer_src` job,
    renders PNG previews for every page, and inspects dimensions, outer borders,
    background fills, and interior content bounding boxes.
    """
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
        if not safe.lower().endswith(".pdf"):
            continue
        sources.append((safe, raw))

    if not sources:
        raise ValueError("Kamida bitta .pdf fayl yuklang yoki Dizayn Ajratishdan yuboring.")

    job_id, job_dir = create_job("resizer_src")
    in_dir = job_dir / "inputs"
    out_dir = job_dir / "outputs"

    stored_files: List[Dict[str, Any]] = []
    items_meta: List[Dict[str, Any]] = []
    global_idx = 0

    for file_idx, (orig_name, raw_bytes) in enumerate(sources):
        safe_name = Path(orig_name).name
        if not safe_name.lower().endswith(".pdf"):
            safe_name += ".pdf"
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
                meta = inspect_page_for_resize(page, page_index=pno)

                preview_name = f"src_{global_idx:03d}_p{pno + 1:02d}.png"
                px_w, px_h = _render_page_png(page, out_dir / preview_name, max_px=1200)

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
                    "total_pages_in_file": page_count,
                    "label": label,
                    "width_mm": round(meta.width_mm, 2),
                    "height_mm": round(meta.height_mm, 2),
                    "has_outer_border": meta.has_outer_border,
                    "border_color_hex": meta.border_color_hex,
                    "border_width_mm": round(meta.border_width_mm, 3),
                    "has_background_fill": meta.has_background_fill,
                    "background_fill_hex": meta.background_fill_hex,
                    "content_bbox_mm": (
                        [round(v, 2) for v in meta.content_bbox_mm]
                        if meta.content_bbox_mm is not None
                        else None
                    ),
                    "preview_file": preview_name,
                    "preview_px": [px_w, px_h],
                })
        finally:
            doc.close()

    if not items_meta:
        raise ValueError("Yuklangan PDF fayllarda sahifalar topilmadi.")

    payload = {
        "source_job_id": job_id,
        "tool": "resizer_src",
        "files_count": len(stored_files),
        "total_pages": len(items_meta),
        "source_files": stored_files,
        "items": items_meta,
    }
    save_job_meta(job_id, payload)
    return payload


def run_resize_job(
    source_job_id: str,
    items: List[Dict[str, Any]],
    mode: str = "exact",
    target_w_mm: Optional[float] = None,
    target_h_mm: Optional[float] = None,
    delta_w_mm: float = 0.0,
    delta_h_mm: float = 0.0,
    anchor: str = "bottom-center",
    border_mode: str = "auto",
    border_width_mm: Optional[float] = None,
    extend_background: bool = True,
    stitch_mark_enabled: bool = False,
    stitch_mark_style: str = "dashed",
) -> Dict[str, Any]:
    """
    Executes vector frame resizing for all selected pages from `source_job_id`.
    Supports global defaults + per-page overrides inside each `items[i]` dict.
    Produces individual 1-page PDFs, a combined multi-page PDF (when >1 item),
    PNG thumbnails, and a ZIP archive.
    """
    if not items:
        raise ValueError("O'zgartirish uchun kamida bitta sahifani belgilang.")

    src_dir = get_job_dir(source_job_id)
    src_in_dir = src_dir / "inputs"
    src_meta = load_job_meta(source_job_id)

    stored_by_idx: Dict[int, str] = {}
    orig_by_idx: Dict[int, str] = {}
    for sf in src_meta.get("source_files", []):
        fi = int(sf["file_index"])
        stored_by_idx[fi] = str(sf["stored_filename"])
        orig_by_idx[fi] = str(sf["orig_filename"])

    job_id, job_dir = create_job("resizer")
    out_dir = job_dir / "outputs"

    resized_items_meta: List[Dict[str, Any]] = []
    output_files_meta: List[Dict[str, Any]] = []
    resized_filenames: List[str] = []

    merged_doc = pymupdf.open()

    try:
        for idx, item in enumerate(items, start=1):
            file_idx = int(item.get("file_index", 0))
            page_idx = int(item.get("page_index", 0))

            stored_name = item.get("stored_filename") or stored_by_idx.get(file_idx)
            if not stored_name:
                raise FileNotFoundError(f"Manba PDF topilmadi (file_index={file_idx}).")
            pdf_path = src_in_dir / Path(str(stored_name)).name
            if not pdf_path.is_file():
                raise FileNotFoundError(f"Manba PDF fayl topilmadi: {stored_name}")

            orig_filename = str(item.get("filename") or orig_by_idx.get(file_idx) or stored_name)
            base_stem = _sanitize_stem(Path(orig_filename).stem)[:28]

            # Per-item overrides fall back to global defaults
            item_mode = str(item.get("mode") or mode)
            item_tw = item.get("target_w_mm") if item.get("target_w_mm") is not None else target_w_mm
            item_th = item.get("target_h_mm") if item.get("target_h_mm") is not None else target_h_mm
            item_dw = float(item.get("delta_w_mm")) if item.get("delta_w_mm") is not None else float(delta_w_mm)
            item_dh = float(item.get("delta_h_mm")) if item.get("delta_h_mm") is not None else float(delta_h_mm)
            item_anchor = str(item.get("anchor") or anchor)
            item_border_mode = str(item.get("border_mode") or border_mode)
            item_bw = (
                float(item["border_width_mm"])
                if item.get("border_width_mm") is not None
                else (float(border_width_mm) if border_width_mm is not None else None)
            )
            item_ext_bg = (
                bool(item["extend_background"])
                if item.get("extend_background") is not None
                else bool(extend_background)
            )
            item_stitch = (
                bool(item["stitch_mark_enabled"])
                if item.get("stitch_mark_enabled") is not None
                else bool(stitch_mark_enabled)
            )
            item_stitch_style = str(item.get("stitch_mark_style") or stitch_mark_style)

            spec = ResizeSpec(
                mode=item_mode,
                target_w_mm=float(item_tw) if item_tw is not None else None,
                target_h_mm=float(item_th) if item_th is not None else None,
                delta_w_mm=item_dw,
                delta_h_mm=item_dh,
                anchor=item_anchor,
                border_mode=item_border_mode,
                border_width_mm=item_bw,
                extend_background=item_ext_bg,
                stitch_mark_enabled=item_stitch,
                stitch_mark_style=item_stitch_style,
            )

            single_doc, geom, _ = resize_pdf_page_to_doc(
                pdf_path=pdf_path,
                page_index=page_idx,
                spec=spec,
            )
            try:
                out_w = round(geom.new_w_mm, 2)
                out_h = round(geom.new_h_mm, 2)
                dim_tag = f"{out_w:g}x{out_h:g}mm".replace(".", "_")
                pdf_fname = f"{idx:02d}_{base_stem}_{dim_tag}.pdf"
                pdf_out_path = out_dir / pdf_fname
                single_doc.save(str(pdf_out_path), garbage=3, deflate=True)

                thumb_fname = f"{idx:02d}_thumb.png"
                _render_page_png(single_doc[0], out_dir / thumb_fname, max_px=600)

                merged_doc.insert_pdf(single_doc)
                resized_filenames.append(pdf_fname)

                size_kb = round(pdf_out_path.stat().st_size / 1024, 1)
                output_files_meta.append({
                    "filename": pdf_fname,
                    "size_kb": size_kb,
                    "role": "resized",
                    "width_mm": out_w,
                    "height_mm": out_h,
                    "preview_file": pdf_fname,
                    "thumb_file": thumb_fname,
                })
                resized_items_meta.append({
                    "index": idx,
                    "id": str(item.get("id") or f"item_{idx}"),
                    "label": str(item.get("label") or orig_filename),
                    "source_filename": orig_filename,
                    "page_index": page_idx,
                    "orig_width_mm": round(geom.orig_w_mm, 2),
                    "orig_height_mm": round(geom.orig_h_mm, 2),
                    "width_mm": out_w,
                    "height_mm": out_h,
                    "pad_left_mm": round(geom.pad_left_mm, 2),
                    "pad_right_mm": round(geom.pad_right_mm, 2),
                    "pad_top_mm": round(geom.pad_top_mm, 2),
                    "pad_bottom_mm": round(geom.pad_bottom_mm, 2),
                    "anchor": geom.anchor,
                    "filename": pdf_fname,
                    "thumb_file": thumb_fname,
                    "size_kb": size_kb,
                })
            finally:
                single_doc.close()

        combined_file: Optional[str] = None
        if len(merged_doc) > 1:
            first_stem = _sanitize_stem(Path(resized_items_meta[0]["source_filename"]).stem)[:22]
            combined_file = f"00_{first_stem}_barcha_{len(merged_doc)}bet.pdf"
            c_path = out_dir / combined_file
            merged_doc.save(str(c_path), garbage=3, deflate=True)
            output_files_meta.insert(0, {
                "filename": combined_file,
                "size_kb": round(c_path.stat().st_size / 1024, 1),
                "role": "combined",
                "width_mm": resized_items_meta[0]["width_mm"],
                "height_mm": resized_items_meta[0]["height_mm"],
                "preview_file": combined_file,
                "thumb_file": None,
            })
    finally:
        merged_doc.close()

    all_pdf_names = [f["filename"] for f in output_files_meta]
    zip_filename: Optional[str] = None
    if len(all_pdf_names) > 1:
        zip_path = bundle_job_outputs_zip(job_id, all_pdf_names)
        zip_filename = zip_path.name

    primary_file = combined_file or resized_filenames[0]

    payload = {
        "job_id": job_id,
        "tool": "resizer",
        "source_job_id": source_job_id,
        "items_count": len(resized_items_meta),
        "items": resized_items_meta,
        "output_files": output_files_meta,
        "resized_files": resized_filenames,
        "combined_file": combined_file,
        "primary_file": primary_file,
        "zip_file": zip_filename,
        "outputs": all_pdf_names,
    }
    save_job_meta(job_id, payload)
    return payload
