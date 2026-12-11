"""Service wrapper for Tasdiqlash Blankasi (2C — Multilingual Client Proof Sheet Generator)."""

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
from engines.bleed_dieline.bleed_engine import inspect_page_for_bleed
from engines.client_proof.proof_engine import (
    ProofColorEntry,
    ProofSpec,
    build_proof_sheet_doc,
)
from engines.color_studio.color_engine import inspect_pdf_colors


def _sanitize_stem(text: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_\-]+", "_", text.strip())
    clean = re.sub(r"_+", "_", clean).strip("_")
    return clean or "tasdiqlash"


def _render_page_png(page: pymupdf.Page, out_path: Path, dpi: int = 200) -> Tuple[int, int]:
    zoom = dpi / 72.0
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    pix.save(str(out_path))
    return pix.width, pix.height


def inspect_pdfs_for_proof(
    uploaded_files: Optional[List[Tuple[str, bytes]]] = None,
    from_job_id: Optional[str] = None,
    from_filenames: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Saves source PDFs into `proof_src` job, inspects dimensions, TrimBox, and auto color palette."""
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

    job_id, job_dir = create_job("proof_src")
    in_dir = job_dir / "inputs"
    out_dir = job_dir / "outputs"

    stored_files: List[Dict[str, Any]] = []
    pages_meta: List[Dict[str, Any]] = []
    detected_colors: List[Dict[str, Any]] = []
    seen_hex: set[str] = set()
    global_idx = 0

    for file_idx, (orig_name, raw_bytes) in enumerate(sources):
        safe_name = Path(orig_name).name
        stored_name = f"{file_idx + 1:02d}_{_sanitize_stem(Path(safe_name).stem)[:40]}.pdf"
        pdf_path = in_dir / stored_name
        pdf_path.write_bytes(raw_bytes)

        # Auto-detect color palette across uploaded designs
        for sw in inspect_pdf_colors(pdf_path, tolerance=0.10):
            key = sw.spot_name or sw.hex
            if key not in seen_hex:
                seen_hex.add(key)
                c, m, y, k = sw.cmyk_pct
                detected_colors.append({
                    "name": sw.spot_name or sw.name.split(" (")[0],
                    "hex": sw.hex,
                    "cmyk_label": f"C{c} M{m} Y{y} K{k}" if not sw.spot_name else f"Spot ({sw.hex})",
                })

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
                bmeta = inspect_page_for_bleed(page, page_index=pno)
                preview_name = f"src_{global_idx:03d}_p{pno + 1:02d}.png"
                _render_page_png(page, out_dir / preview_name, dpi=110)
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
                    "label": label,
                    "width_mm": round(bmeta.trim_w_mm, 2),
                    "height_mm": round(bmeta.trim_h_mm, 2),
                    "media_w_mm": round(bmeta.media_w_mm, 2),
                    "media_h_mm": round(bmeta.media_h_mm, 2),
                    "existing_bleed_mm": round(bmeta.existing_bleed_mm, 2),
                    "preview_file": preview_name,
                })
        finally:
            doc.close()

    if not pages_meta:
        raise ValueError("Yuklangan PDF fayllarda sahifalar topilmadi.")

    payload = {
        "source_job_id": job_id,
        "tool": "proof_src",
        "files_count": len(stored_files),
        "total_pages": len(pages_meta),
        "source_files": stored_files,
        "pages": pages_meta,
        "detected_colors": detected_colors[:8],
    }
    save_job_meta(job_id, payload)
    return payload


def run_proof_job(
    source_job_id: str,
    page_ids: Optional[List[str]] = None,
    language: str = "uz",
    orientation: str = "landscape",
    order_number: str = "№ 2026-001",
    revision: str = "v1",
    date_str: str = "",
    client_name: str = "",
    product_name: str = "",
    material: str = "Satin / Neylon",
    quantity: str = "",
    finishing: str = "",
    notes: str = "",
    contact_footer: str = "PrintGoo  •  @printgoo  •  Toshkent",
    pair_front_back: bool = True,
    show_trimbox: bool = True,
    sew_top_mm: float = 0.0,
    sew_bottom_mm: float = 0.0,
    sew_left_mm: float = 0.0,
    sew_right_mm: float = 0.0,
    fold_axis: str = "none",
    colors: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Generates A4 Client Proof PDF + crisp 200 DPI Telegram/WhatsApp PNGs + ZIP."""
    src_dir = get_job_dir(source_job_id)
    src_in_dir = src_dir / "inputs"
    src_meta = load_job_meta(source_job_id)

    all_pages = src_meta.get("pages", [])
    if page_ids:
        wanted = set(page_ids)
        selected = [p for p in all_pages if str(p["id"]) in wanted]
    else:
        selected = list(all_pages)

    if not selected:
        raise ValueError("Kamida bitta dizayn sahifasini tanlang.")

    source_tuples: List[Tuple[Path, int, str]] = [
        (src_in_dir / Path(str(p["stored_filename"])).name, int(p["page_index"]), str(p["label"]))
        for p in selected
    ]

    raw_colors = colors if colors is not None else src_meta.get("detected_colors", [])
    color_entries = [
        ProofColorEntry(
            name=str(c.get("name") or "Rang"),
            hex=str(c.get("hex") or "#000000"),
            cmyk_label=str(c.get("cmyk_label") or ""),
        )
        for c in raw_colors
    ]

    spec = ProofSpec(
        language=language,
        orientation=orientation,
        order_number=order_number,
        revision=revision,
        date_str=date_str,
        client_name=client_name,
        product_name=product_name,
        material=material,
        quantity=quantity,
        finishing=finishing,
        notes=notes,
        contact_footer=contact_footer,
        pair_front_back=pair_front_back,
        show_trimbox=show_trimbox,
        sew_top_mm=sew_top_mm,
        sew_bottom_mm=sew_bottom_mm,
        sew_left_mm=sew_left_mm,
        sew_right_mm=sew_right_mm,
        fold_axis=fold_axis,
        colors=color_entries,
    )

    job_id, job_dir = create_job("proof")
    out_dir = job_dir / "outputs"

    stem = _sanitize_stem(order_number or product_name or selected[0]["label"])[:24]
    pdf_fname = f"Tasdiqlash_{stem}_{language.upper()}.pdf"
    pdf_path = out_dir / pdf_fname

    proof_doc = build_proof_sheet_doc(source_tuples, spec)
    png_files: List[str] = []
    try:
        sheet_count = len(proof_doc)
        proof_doc.save(str(pdf_path), garbage=3, deflate=True)

        for idx in range(sheet_count):
            png_name = f"Tasdiqlash_{stem}_p{idx + 1}.png"
            _render_page_png(proof_doc[idx], out_dir / png_name, dpi=200)
            png_files.append(png_name)
    finally:
        proof_doc.close()

    pdf_size_kb = round(pdf_path.stat().st_size / 1024, 1)
    all_files = [pdf_fname, *png_files]
    zip_path = bundle_job_outputs_zip(job_id, all_files)

    payload = {
        "job_id": job_id,
        "tool": "proof",
        "source_job_id": source_job_id,
        "sheet_count": sheet_count,
        "language": language,
        "orientation": orientation,
        "pdf_file": pdf_fname,
        "pdf_size_kb": pdf_size_kb,
        "png_files": png_files,
        "primary_png": png_files[0],
        "zip_file": zip_path.name,
        "outputs": all_files,
    }
    save_job_meta(job_id, payload)
    return payload
