"""Service wrapper for PDF Ustasi (1B Page Organizer & 1C Prepress Fixer)."""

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
from engines.design_extractor.extractor_engine import pt_to_mm
from engines.pdf_prep.fixer import (
    PrepressFixSpec,
    audit_pdf_prepress,
    fix_pdf_prepress,
)
from engines.pdf_prep.gs_runner import get_ghostscript_info
from engines.pdf_prep.organizer import (
    PageTransformItem,
    build_organized_pdfs,
)


def _sanitize_stem(text: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_\-]+", "_", text.strip())
    clean = re.sub(r"_+", "_", clean).strip("_")
    return clean or "pdf_prep"


def _render_page_png(page: pymupdf.Page, out_path: Path, max_px: int = 800) -> Tuple[int, int]:
    rect = page.rect
    max_side = max(rect.width, rect.height, 1.0)
    zoom = min(2.0, max_px / max_side)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    pix.save(str(out_path))
    return pix.width, pix.height


def inspect_pdfs_for_prep(
    uploaded_files: Optional[List[Tuple[str, bytes]]] = None,
    from_job_id: Optional[str] = None,
    from_filenames: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Saves source PDFs into `pdf_prep_src` job, renders thumbnails, and runs prepress audit."""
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

    job_id, job_dir = create_job("pdf_prep_src")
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

        audit = audit_pdf_prepress(pdf_path)

        doc = pymupdf.open(str(pdf_path))
        try:
            page_count = len(doc)
            stored_files.append({
                "file_index": file_idx,
                "orig_filename": safe_name,
                "stored_filename": stored_name,
                "page_count": page_count,
                "size_kb": round(len(raw_bytes) / 1024, 1),
                "audit": audit.to_dict(),
            })

            for pno in range(page_count):
                global_idx += 1
                page = doc[pno]
                preview_name = f"src_{global_idx:03d}_p{pno + 1:02d}.png"
                px_w, px_h = _render_page_png(page, out_dir / preview_name, max_px=700)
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
                    "width_mm": round(pt_to_mm(page.rect.width), 2),
                    "height_mm": round(pt_to_mm(page.rect.height), 2),
                    "rotation": int(page.rotation % 360),
                    "preview_file": preview_name,
                    "preview_px": [px_w, px_h],
                })
        finally:
            doc.close()

    if not pages_meta:
        raise ValueError("Yuklangan PDF fayllarda sahifalar topilmadi.")

    # Aggregate audit summary across all uploaded files
    agg_fonts: set[str] = set()
    agg_spots: set[str] = set()
    agg_low_dpi: List[Dict[str, Any]] = []
    agg_rgb = agg_cmyk = agg_gray = agg_rich = agg_hair = agg_clips = 0
    for sf in stored_files:
        a = sf["audit"]
        agg_fonts.update(a["font_names"])
        agg_spots.update(a["spot_color_names"])
        agg_rgb += int(a["rgb_objects_count"])
        agg_cmyk += int(a["cmyk_objects_count"])
        agg_gray += int(a["gray_objects_count"])
        agg_rich += int(a["rich_black_count"])
        agg_hair += int(a["hairline_count"])
        agg_clips += int(a["fullpage_clip_count"])
        for img in a["low_dpi_images"]:
            agg_low_dpi.append({**img, "filename": sf["orig_filename"]})

    payload = {
        "source_job_id": job_id,
        "tool": "pdf_prep_src",
        "files_count": len(stored_files),
        "total_pages": len(pages_meta),
        "ghostscript": get_ghostscript_info(),
        "source_files": stored_files,
        "pages": pages_meta,
        "aggregate_audit": {
            "page_count": len(pages_meta),
            "fonts_count": len(agg_fonts),
            "font_names": sorted(agg_fonts),
            "rgb_objects_count": agg_rgb,
            "cmyk_objects_count": agg_cmyk,
            "gray_objects_count": agg_gray,
            "spot_color_names": sorted(agg_spots),
            "rich_black_count": agg_rich,
            "hairline_count": agg_hair,
            "fullpage_clip_count": agg_clips,
            "low_dpi_images": agg_low_dpi,
        },
    }
    save_job_meta(job_id, payload)
    return payload


def run_organize_job(
    source_job_id: str,
    items: List[Dict[str, Any]],
    output_mode: str = "merged",  # "merged" | "split" | "both"
    output_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Executes Milestone 1B page organization & vector transforms."""
    if not items:
        raise ValueError("Kamida bitta sahifa tanlanishi kerak.")

    src_dir = get_job_dir(source_job_id)
    src_in_dir = src_dir / "inputs"
    src_meta = load_job_meta(source_job_id)

    page_by_id = {str(p["id"]): p for p in src_meta.get("pages", [])}
    stored_by_idx = {
        int(sf["file_index"]): str(sf["stored_filename"])
        for sf in src_meta.get("source_files", [])
    }

    transform_items: List[PageTransformItem] = []
    for idx, raw in enumerate(items, start=1):
        pid = raw.get("id")
        if pid and str(pid) in page_by_id:
            pmeta = page_by_id[str(pid)]
            pdf_path = src_in_dir / Path(str(pmeta["stored_filename"])).name
            pidx = int(pmeta["page_index"])
            label = str(raw.get("label") or pmeta.get("label") or f"sahifa_{idx}")
        else:
            fi = int(raw.get("file_index", 0))
            pidx = int(raw.get("page_index", 0))
            sname = raw.get("stored_filename") or stored_by_idx.get(fi)
            if not sname:
                raise FileNotFoundError(f"Manba fayl topilmadi (file_index={fi}).")
            pdf_path = src_in_dir / Path(str(sname)).name
            label = str(raw.get("label") or f"sahifa_{idx}")

        transform_items.append(
            PageTransformItem(
                pdf_path=pdf_path,
                page_index=pidx,
                rotation=int(raw.get("rotation") or 0),
                flip_h=bool(raw.get("flip_h", False)),
                flip_v=bool(raw.get("flip_v", False)),
                copies=max(1, min(200, int(raw.get("copies") or 1))),
                label=label,
            )
        )

    job_id, job_dir = create_job("pdf_prep_org")
    out_dir = job_dir / "outputs"

    mode = (output_mode or "merged").strip().lower()
    if mode not in ("merged", "split", "both"):
        mode = "merged"

    merged_doc, singles = build_organized_pdfs(transform_items)
    output_files_meta: List[Dict[str, Any]] = []
    split_files: List[str] = []
    combined_file: Optional[str] = None

    try:
        base_stem = _sanitize_stem(output_name or transform_items[0].label)[:24]
        total_out_pages = len(merged_doc)

        if mode in ("merged", "both"):
            combined_file = f"00_{base_stem}_{total_out_pages}bet.pdf"
            c_path = out_dir / combined_file
            merged_doc.save(str(c_path), garbage=3, deflate=True)
            thumb_name = "00_thumb.png"
            _render_page_png(merged_doc[0], out_dir / thumb_name, max_px=600)
            output_files_meta.append({
                "filename": combined_file,
                "size_kb": round(c_path.stat().st_size / 1024, 1),
                "role": "combined",
                "width_mm": round(pt_to_mm(merged_doc[0].rect.width), 2),
                "height_mm": round(pt_to_mm(merged_doc[0].rect.height), 2),
                "preview_file": combined_file,
                "thumb_file": thumb_name,
            })

        if mode in ("split", "both"):
            for idx, (titem, sdoc) in enumerate(singles, start=1):
                w_mm = round(pt_to_mm(sdoc[0].rect.width), 2)
                h_mm = round(pt_to_mm(sdoc[0].rect.height), 2)
                stem = _sanitize_stem(titem.label)[:24]
                fname = f"{idx:02d}_{stem}.pdf"
                fpath = out_dir / fname
                sdoc.save(str(fpath), garbage=3, deflate=True)
                thumb_name = f"{idx:02d}_thumb.png"
                _render_page_png(sdoc[0], out_dir / thumb_name, max_px=500)
                split_files.append(fname)
                output_files_meta.append({
                    "filename": fname,
                    "size_kb": round(fpath.stat().st_size / 1024, 1),
                    "role": "page",
                    "width_mm": w_mm,
                    "height_mm": h_mm,
                    "preview_file": fname,
                    "thumb_file": thumb_name,
                })
    finally:
        merged_doc.close()
        for _, sdoc in singles:
            sdoc.close()

    all_pdf_names = [f["filename"] for f in output_files_meta]
    zip_filename: Optional[str] = None
    if len(all_pdf_names) > 1:
        zip_path = bundle_job_outputs_zip(job_id, all_pdf_names)
        zip_filename = zip_path.name

    primary_file = combined_file or split_files[0]
    payload = {
        "job_id": job_id,
        "tool": "pdf_prep_org",
        "source_job_id": source_job_id,
        "output_mode": mode,
        "total_output_pages": total_out_pages,
        "output_files": output_files_meta,
        "split_files": split_files,
        "combined_file": combined_file,
        "primary_file": primary_file,
        "zip_file": zip_filename,
        "outputs": all_pdf_names,
    }
    save_job_meta(job_id, payload)
    return payload


def run_fix_job(
    source_job_id: str,
    file_indices: Optional[List[int]] = None,
    convert_to_curves: bool = True,
    color_mode: str = "keep",
    preserve_spot_colors: bool = True,
    force_pure_black_k100: bool = True,
    black_overprint: bool = False,
    fix_hairlines: bool = True,
    min_line_mm: float = 0.15,
    strip_redundant_clips: bool = True,
) -> Dict[str, Any]:
    """Executes Milestone 1C prepress sanitization on selected source PDFs."""
    src_dir = get_job_dir(source_job_id)
    src_in_dir = src_dir / "inputs"
    src_meta = load_job_meta(source_job_id)

    source_files = src_meta.get("source_files", [])
    if file_indices:
        idx_set = {int(i) for i in file_indices}
        selected = [sf for sf in source_files if int(sf["file_index"]) in idx_set]
    else:
        selected = list(source_files)

    if not selected:
        raise ValueError("Tozalash uchun kamida bitta PDF fayl tanlang.")

    spec = PrepressFixSpec(
        convert_to_curves=bool(convert_to_curves),
        color_mode=str(color_mode or "keep"),
        preserve_spot_colors=bool(preserve_spot_colors),
        force_pure_black_k100=bool(force_pure_black_k100),
        black_overprint=bool(black_overprint),
        fix_hairlines=bool(fix_hairlines),
        min_line_mm=float(min_line_mm),
        strip_redundant_clips=bool(strip_redundant_clips),
    )

    job_id, job_dir = create_job("pdf_prep_fix")
    out_dir = job_dir / "outputs"

    output_files_meta: List[Dict[str, Any]] = []
    file_reports: List[Dict[str, Any]] = []
    fixed_filenames: List[str] = []

    merged_doc = pymupdf.open()
    try:
        for seq, sf in enumerate(selected, start=1):
            in_path = src_in_dir / Path(str(sf["stored_filename"])).name
            orig_name = str(sf["orig_filename"])
            stem = _sanitize_stem(Path(orig_name).stem)[:28]
            suffix_tag = "curves" if spec.convert_to_curves else "fixed"
            out_fname = f"{seq:02d}_{stem}_{suffix_tag}.pdf"
            out_path = out_dir / out_fname

            res = fix_pdf_prepress(in_path, out_path, spec)
            fixed_filenames.append(out_fname)

            fdoc = pymupdf.open(str(out_path))
            try:
                w_mm = round(pt_to_mm(fdoc[0].rect.width), 2)
                h_mm = round(pt_to_mm(fdoc[0].rect.height), 2)
                thumb_name = f"{seq:02d}_thumb.png"
                _render_page_png(fdoc[0], out_dir / thumb_name, max_px=600)
                merged_doc.insert_pdf(fdoc)
            finally:
                fdoc.close()

            size_kb = round(out_path.stat().st_size / 1024, 1)
            output_files_meta.append({
                "filename": out_fname,
                "size_kb": size_kb,
                "role": "fixed",
                "width_mm": w_mm,
                "height_mm": h_mm,
                "preview_file": out_fname,
                "thumb_file": thumb_name,
            })
            file_reports.append({
                "index": seq,
                "source_filename": orig_name,
                "output_filename": out_fname,
                "size_kb": size_kb,
                **res.to_dict(),
            })

        combined_file: Optional[str] = None
        if len(selected) > 1 and len(merged_doc) > 1:
            combined_file = f"00_barcha_tozalangan_{len(merged_doc)}bet.pdf"
            c_path = out_dir / combined_file
            merged_doc.save(str(c_path), garbage=3, deflate=True)
            output_files_meta.insert(0, {
                "filename": combined_file,
                "size_kb": round(c_path.stat().st_size / 1024, 1),
                "role": "combined",
                "width_mm": output_files_meta[0]["width_mm"],
                "height_mm": output_files_meta[0]["height_mm"],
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

    # Aggregate before/after totals across all processed files
    def _sum_audit(key: str) -> Dict[str, Any]:
        return {
            "page_count": sum(r[key]["page_count"] for r in file_reports),
            "fonts_count": sum(r[key]["fonts_count"] for r in file_reports),
            "rgb_objects_count": sum(r[key]["rgb_objects_count"] for r in file_reports),
            "cmyk_objects_count": sum(r[key]["cmyk_objects_count"] for r in file_reports),
            "gray_objects_count": sum(r[key]["gray_objects_count"] for r in file_reports),
            "rich_black_count": sum(r[key]["rich_black_count"] for r in file_reports),
            "hairline_count": sum(r[key]["hairline_count"] for r in file_reports),
            "fullpage_clip_count": sum(r[key]["fullpage_clip_count"] for r in file_reports),
            "low_dpi_count": sum(len(r[key]["low_dpi_images"]) for r in file_reports),
        }

    primary_file = combined_file or fixed_filenames[0]
    payload = {
        "job_id": job_id,
        "tool": "pdf_prep_fix",
        "source_job_id": source_job_id,
        "files_count": len(file_reports),
        "reports": file_reports,
        "summary_before": _sum_audit("before"),
        "summary_after": _sum_audit("after"),
        "actions_applied": file_reports[0]["actions_applied"] if file_reports else [],
        "output_files": output_files_meta,
        "fixed_files": fixed_filenames,
        "combined_file": combined_file,
        "primary_file": primary_file,
        "zip_file": zip_filename,
        "outputs": all_pdf_names,
    }
    save_job_meta(job_id, payload)
    return payload
