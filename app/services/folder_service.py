"""Service wrapper for Buklama Etiketka (Center-Fold / Loop-Fold / Book-Fold / End-Fold)."""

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
from engines.label_folder.folder_engine import (
    FoldSpec,
    build_folded_label_doc,
)
from engines.label_resizer.resizer_engine import inspect_page_for_resize


def _sanitize_stem(text: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_\-]+", "_", text.strip())
    clean = re.sub(r"_+", "_", clean).strip("_")
    return clean or "buklama"


def _render_page_png(page: pymupdf.Page, out_path: Path, max_px: int = 1200) -> Tuple[int, int]:
    rect = page.rect
    max_side = max(rect.width, rect.height, 1.0)
    zoom = min(2.5, max_px / max_side)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    pix.save(str(out_path))
    return pix.width, pix.height


def inspect_pdfs_for_fold(
    uploaded_files: Optional[List[Tuple[str, bytes]]] = None,
    from_job_id: Optional[str] = None,
    from_filenames: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Saves uploaded or handed-off PDFs into `folder_src` job and inspects all pages."""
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
        raise ValueError("Kamida bitta .pdf fayl yuklang yoki boshqa utilitdan yuboring.")

    job_id, job_dir = create_job("folder_src")
    in_dir = job_dir / "inputs"
    out_dir = job_dir / "outputs"

    stored_files: List[Dict[str, Any]] = []
    pages_meta: List[Dict[str, Any]] = []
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
                px_w, px_h = _render_page_png(page, out_dir / preview_name, max_px=1000)

                label = (
                    f"{Path(safe_name).stem} ({pno + 1}-bet)"
                    if page_count > 1
                    else Path(safe_name).stem
                )
                pages_meta.append({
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
                    "preview_file": preview_name,
                    "preview_px": [px_w, px_h],
                })
        finally:
            doc.close()

    if not pages_meta:
        raise ValueError("Yuklangan PDF fayllarda sahifalar topilmadi.")

    payload = {
        "source_job_id": job_id,
        "tool": "folder_src",
        "files_count": len(stored_files),
        "total_pages": len(pages_meta),
        "source_files": stored_files,
        "pages": pages_meta,
    }
    save_job_meta(job_id, payload)
    return payload


def run_fold_job(
    source_job_id: str,
    pairs: List[Dict[str, Any]],
    preset: str = "vertical-bottom-fold",
    sew_start_mm: float = 10.0,
    sew_end_mm: float = 10.0,
    fold_gap_mm: float = 0.0,
    front_rotation: Optional[int] = None,
    back_rotation: Optional[int] = None,
    end_fold_axis: str = "horizontal",
    strip_inner_borders: bool = True,
    border_mode: str = "auto",
    border_width_mm: Optional[float] = None,
    extend_background: bool = True,
    fold_mark_style: str = "dashed",
    sew_mark_style: str = "none",
) -> Dict[str, Any]:
    """Builds folded vector PDFs for all requested front/back pairs."""
    if not pairs:
        raise ValueError("Kamida bitta etiketka juftini tanlang.")

    src_dir = get_job_dir(source_job_id)
    src_in_dir = src_dir / "inputs"
    src_meta = load_job_meta(source_job_id)

    page_by_id: Dict[str, Dict[str, Any]] = {
        str(p["id"]): p for p in src_meta.get("pages", [])
    }
    stored_by_idx: Dict[int, str] = {
        int(sf["file_index"]): str(sf["stored_filename"])
        for sf in src_meta.get("source_files", [])
    }

    def _resolve_ref(ref: Any) -> Optional[Tuple[Path, int, str]]:
        if not ref:
            return None
        if isinstance(ref, str):
            pmeta = page_by_id.get(ref)
            if not pmeta:
                raise FileNotFoundError(f"Sahifa topilmadi: {ref}")
            return (
                src_in_dir / Path(str(pmeta["stored_filename"])).name,
                int(pmeta["page_index"]),
                str(pmeta.get("label") or pmeta["filename"]),
            )
        if isinstance(ref, dict):
            pid = ref.get("id")
            if pid and str(pid) in page_by_id:
                return _resolve_ref(str(pid))
            fi = int(ref.get("file_index", 0))
            pi = int(ref.get("page_index", 0))
            sname = ref.get("stored_filename") or stored_by_idx.get(fi)
            if not sname:
                raise FileNotFoundError(f"Manba fayl topilmadi (file_index={fi}).")
            return (
                src_in_dir / Path(str(sname)).name,
                pi,
                str(ref.get("label") or sname),
            )
        return None

    job_id, job_dir = create_job("folder")
    out_dir = job_dir / "outputs"

    folded_items: List[Dict[str, Any]] = []
    output_files_meta: List[Dict[str, Any]] = []
    folded_filenames: List[str] = []

    merged_doc = pymupdf.open()
    try:
        for idx, pair in enumerate(pairs, start=1):
            front_info = _resolve_ref(pair.get("front") or pair.get("front_id"))
            if front_info is None:
                raise ValueError(f"{idx}-juftda old tomon (Front) ko'rsatilmagan.")
            front_path, front_pidx, front_label = front_info

            back_raw = pair.get("back") if "back" in pair else pair.get("back_id")
            back_info = _resolve_ref(back_raw) if back_raw else None
            back_path = back_info[0] if back_info else None
            back_pidx = back_info[1] if back_info else 0
            back_label = back_info[2] if back_info else "Bo'sh orqa"

            spec = FoldSpec(
                preset=str(pair.get("preset") or preset),
                sew_start_mm=float(pair["sew_start_mm"]) if pair.get("sew_start_mm") is not None else float(sew_start_mm),
                sew_end_mm=float(pair["sew_end_mm"]) if pair.get("sew_end_mm") is not None else float(sew_end_mm),
                fold_gap_mm=float(pair["fold_gap_mm"]) if pair.get("fold_gap_mm") is not None else float(fold_gap_mm),
                front_rotation=pair.get("front_rotation") if pair.get("front_rotation") is not None else front_rotation,
                back_rotation=pair.get("back_rotation") if pair.get("back_rotation") is not None else back_rotation,
                end_fold_axis=str(pair.get("end_fold_axis") or end_fold_axis),
                strip_inner_borders=(
                    bool(pair["strip_inner_borders"])
                    if pair.get("strip_inner_borders") is not None
                    else bool(strip_inner_borders)
                ),
                border_mode=str(pair.get("border_mode") or border_mode),
                border_width_mm=(
                    float(pair["border_width_mm"])
                    if pair.get("border_width_mm") is not None
                    else (float(border_width_mm) if border_width_mm is not None else None)
                ),
                extend_background=(
                    bool(pair["extend_background"])
                    if pair.get("extend_background") is not None
                    else bool(extend_background)
                ),
                fold_mark_style=str(pair.get("fold_mark_style") or fold_mark_style),
                sew_mark_style=str(pair.get("sew_mark_style") or sew_mark_style),
            )

            single_doc, geom = build_folded_label_doc(
                front_pdf_path=front_path,
                front_page_index=front_pidx,
                back_pdf_path=back_path,
                back_page_index=back_pidx,
                spec=spec,
            )
            try:
                out_w = round(geom.total_w_mm, 2)
                out_h = round(geom.total_h_mm, 2)
                stem = _sanitize_stem(pair.get("name") or front_label)[:26]
                dim_tag = f"{out_w:g}x{out_h:g}mm".replace(".", "_")
                pdf_fname = f"{idx:02d}_{stem}_fold_{dim_tag}.pdf"
                pdf_out_path = out_dir / pdf_fname
                single_doc.save(str(pdf_out_path), garbage=3, deflate=True)

                thumb_fname = f"{idx:02d}_thumb.png"
                _render_page_png(single_doc[0], out_dir / thumb_fname, max_px=600)

                merged_doc.insert_pdf(single_doc)
                folded_filenames.append(pdf_fname)

                size_kb = round(pdf_out_path.stat().st_size / 1024, 1)
                output_files_meta.append({
                    "filename": pdf_fname,
                    "size_kb": size_kb,
                    "role": "folded",
                    "width_mm": out_w,
                    "height_mm": out_h,
                    "preview_file": pdf_fname,
                    "thumb_file": thumb_fname,
                })
                folded_items.append({
                    "index": idx,
                    "label": str(pair.get("name") or f"{front_label} + {back_label}"),
                    "front_label": front_label,
                    "back_label": back_label if geom.preset != "end-fold" else None,
                    "preset": geom.preset,
                    "width_mm": out_w,
                    "height_mm": out_h,
                    "filename": pdf_fname,
                    "thumb_file": thumb_fname,
                    "size_kb": size_kb,
                    "geometry": geom.to_dict(),
                })
            finally:
                single_doc.close()

        combined_file: Optional[str] = None
        if len(merged_doc) > 1:
            first_stem = _sanitize_stem(folded_items[0]["front_label"])[:20]
            combined_file = f"00_{first_stem}_buklama_{len(merged_doc)}bet.pdf"
            c_path = out_dir / combined_file
            merged_doc.save(str(c_path), garbage=3, deflate=True)
            output_files_meta.insert(0, {
                "filename": combined_file,
                "size_kb": round(c_path.stat().st_size / 1024, 1),
                "role": "combined",
                "width_mm": folded_items[0]["width_mm"],
                "height_mm": folded_items[0]["height_mm"],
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

    primary_file = combined_file or folded_filenames[0]
    payload = {
        "job_id": job_id,
        "tool": "folder",
        "source_job_id": source_job_id,
        "items_count": len(folded_items),
        "items": folded_items,
        "output_files": output_files_meta,
        "folded_files": folded_filenames,
        "combined_file": combined_file,
        "primary_file": primary_file,
        "zip_file": zip_filename,
        "outputs": all_pdf_names,
    }
    save_job_meta(job_id, payload)
    return payload
