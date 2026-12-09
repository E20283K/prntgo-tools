"""Service wrapper for Universal VDP (1D — Sizes, Articles, Barcodes, QR, DataMatrix)."""

from __future__ import annotations

import base64
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf

from app.config import FONTS_DIR
from app.jobs import (
    bundle_job_outputs_zip,
    create_job,
    get_job_dir,
    get_job_output_file,
    load_job_meta,
    save_job_meta,
)
from engines.design_extractor.extractor_engine import pt_to_mm
from engines.pdf_prep.gs_runner import get_ghostscript_info, run_gs_pdfwrite
from engines.vdp.data_loader import build_sample_xlsx, parse_tabular_file
from engines.vdp.vdp_engine import (
    VdpFieldSpec,
    detect_template_placeholders,
    list_available_fonts,
    render_vdp_row_to_doc,
)


def _sanitize_stem(text: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_\-]+", "_", text.strip())
    clean = re.sub(r"_+", "_", clean).strip("_")
    return clean or "vdp"


def _render_page_png_bytes(page: pymupdf.Page, max_px: int = 1200) -> Tuple[bytes, int, int]:
    rect = page.rect
    max_side = max(rect.width, rect.height, 1.0)
    zoom = min(3.0, max_px / max_side)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return pix.tobytes("png"), pix.width, pix.height


def _dict_to_field_spec(raw: Dict[str, Any], idx: int) -> VdpFieldSpec:
    rm = raw.get("rect_mm") or [5.0, 5.0, 25.0, 12.0]
    rect_mm = (float(rm[0]), float(rm[1]), float(rm[2]), float(rm[3]))
    return VdpFieldSpec(
        id=str(raw.get("id") or f"field_{idx}"),
        name=str(raw.get("name") or raw.get("column") or f"Maydon {idx}"),
        field_type=str(raw.get("field_type") or "text"),
        column=str(raw.get("column") or ""),
        template_str=str(raw.get("template_str") or ""),
        rect_mm=rect_mm,
        cover_existing=bool(raw.get("cover_existing", True)),
        cover_mode=str(raw.get("cover_mode") or "auto"),
        cover_color_hex=str(raw.get("cover_color_hex") or "#FFFFFF"),
        font_name=str(raw.get("font_name") or "arial"),
        font_size_pt=float(raw.get("font_size_pt") or 9.0),
        auto_shrink=bool(raw.get("auto_shrink", True)),
        align=str(raw.get("align") or "center"),
        valign=str(raw.get("valign") or "middle"),
        color_hex=str(raw.get("color_hex") or "#000000"),
        rotation=int(raw.get("rotation") or 0),
        show_barcode_text=bool(raw.get("show_barcode_text", True)),
        bwr_pt=float(raw.get("bwr_pt") if raw.get("bwr_pt") is not None else 0.08),
        counter_start=int(raw.get("counter_start") if raw.get("counter_start") is not None else 1),
        counter_step=int(raw.get("counter_step") if raw.get("counter_step") is not None else 1),
        counter_pad=int(raw.get("counter_pad") if raw.get("counter_pad") is not None else 4),
        counter_prefix=str(raw.get("counter_prefix") or ""),
        counter_suffix=str(raw.get("counter_suffix") or ""),
        from_placeholder=bool(raw.get("from_placeholder", False)),
    )


def get_vdp_fonts() -> List[Dict[str, str]]:
    return [{"key": f["key"], "label": f["label"], "source": f["source"]} for f in list_available_fonts()]


def upload_vdp_font(filename: str, raw_bytes: bytes) -> Dict[str, Any]:
    safe_name = Path(filename).name
    if Path(safe_name).suffix.lower() not in (".ttf", ".otf"):
        raise ValueError("Faqat .ttf yoki .otf shrift fayllari qabul qilinadi.")
    if len(raw_bytes) < 512 or len(raw_bytes) > 25 * 1024 * 1024:
        raise ValueError("Shrift fayl hajmi noto'g'ri.")
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    target = FONTS_DIR / safe_name
    target.write_bytes(raw_bytes)
    return {
        "uploaded": safe_name,
        "key": target.stem.lower(),
        "fonts": get_vdp_fonts(),
    }


def inspect_template_for_vdp(
    uploaded_file: Optional[Tuple[str, bytes]] = None,
    from_job_id: Optional[str] = None,
    from_filename: Optional[str] = None,
    page_index: int = 0,
) -> Dict[str, Any]:
    """Saves template PDF into `vdp_src` job, renders preview, and detects `{{TAG}}` placeholders."""
    if from_job_id and from_filename:
        p = get_job_output_file(from_job_id, from_filename)
        orig_name, raw_bytes = p.name, p.read_bytes()
    elif uploaded_file is not None:
        orig_name, raw_bytes = uploaded_file
    else:
        raise ValueError("Shablon .pdf fayl yuklang yoki boshqa utilitdan yuboring.")

    safe_name = Path(orig_name).name
    if not safe_name.lower().endswith(".pdf"):
        raise ValueError("Faqat .pdf shablon fayli qo'llab-quvvatlanadi.")

    job_id, job_dir = create_job("vdp_src")
    in_dir = job_dir / "inputs"
    out_dir = job_dir / "outputs"

    stored_name = f"template_{_sanitize_stem(Path(safe_name).stem)[:36]}.pdf"
    pdf_path = in_dir / stored_name
    pdf_path.write_bytes(raw_bytes)

    doc = pymupdf.open(str(pdf_path))
    try:
        page_count = len(doc)
        if page_count == 0:
            raise ValueError("PDF faylda sahifa topilmadi.")
        pidx = max(0, min(int(page_index), page_count - 1))
        page = doc[pidx]
        w_mm = round(pt_to_mm(page.rect.width), 2)
        h_mm = round(pt_to_mm(page.rect.height), 2)

        preview_name = f"tpl_p{pidx + 1:02d}.png"
        png_bytes, px_w, px_h = _render_page_png_bytes(page, max_px=1200)
        (out_dir / preview_name).write_bytes(png_bytes)

        detected = detect_template_placeholders(page)
    finally:
        doc.close()

    payload = {
        "source_job_id": job_id,
        "tool": "vdp_src",
        "filename": safe_name,
        "stored_filename": stored_name,
        "page_count": page_count,
        "page_index": pidx,
        "width_mm": w_mm,
        "height_mm": h_mm,
        "preview_file": preview_name,
        "preview_px": [px_w, px_h],
        "detected_fields": [f.to_dict() for f in detected],
        "fonts": get_vdp_fonts(),
        "ghostscript": get_ghostscript_info(),
    }
    save_job_meta(job_id, payload)
    return payload


def parse_vdp_data_upload(filename: str, raw_bytes: bytes) -> Dict[str, Any]:
    return parse_tabular_file(filename, raw_bytes)


def export_vdp_sample_xlsx(columns: List[str]) -> bytes:
    return build_sample_xlsx(columns)


def render_vdp_preview_row(
    source_job_id: str,
    fields: List[Dict[str, Any]],
    row: Dict[str, Any],
    row_index: int = 0,
    page_index: Optional[int] = None,
) -> Dict[str, Any]:
    """Renders exact server-side vector PDF preview for one data row as base64 PNG."""
    src_dir = get_job_dir(source_job_id)
    src_meta = load_job_meta(source_job_id)
    pdf_path = src_dir / "inputs" / Path(str(src_meta["stored_filename"])).name
    pidx = int(page_index) if page_index is not None else int(src_meta.get("page_index", 0))

    field_specs = [_dict_to_field_spec(f, i + 1) for i, f in enumerate(fields)]
    doc, warnings = render_vdp_row_to_doc(
        template_pdf_path=pdf_path,
        page_index=pidx,
        fields=field_specs,
        row=row,
        row_index=row_index,
    )
    try:
        png_bytes, px_w, px_h = _render_page_png_bytes(doc[0], max_px=1200)
        b64 = base64.b64encode(png_bytes).decode("ascii")
        return {
            "preview_data_url": f"data:image/png;base64,{b64}",
            "preview_px": [px_w, px_h],
            "warnings": warnings,
        }
    finally:
        doc.close()


def run_vdp_job(
    source_job_id: str,
    fields: List[Dict[str, Any]],
    rows: List[Dict[str, Any]],
    page_index: Optional[int] = None,
    output_mode: str = "unique",  # "unique" | "repeat_by_qty"
    qty_column: Optional[str] = None,
    name_column: Optional[str] = None,
    convert_to_curves: bool = False,
) -> Dict[str, Any]:
    """Batch-generates 100% vector VDP PDFs for all rows (individual + combined + ZIP)."""
    if not rows:
        raise ValueError("Kamida bitta ma'lumot qatori (razmer/shtrixkod) kiriting.")
    if not fields:
        raise ValueError("Kamida bitta o'zgaruvchi maydon (matn yoki shtrixkod) belgilang.")
    if len(rows) > 2000:
        raise ValueError("Bir martada maksimum 2000 qator generatsiya qilish mumkin.")

    src_dir = get_job_dir(source_job_id)
    src_meta = load_job_meta(source_job_id)
    pdf_path = src_dir / "inputs" / Path(str(src_meta["stored_filename"])).name
    orig_stem = _sanitize_stem(Path(str(src_meta.get("filename", "vdp"))).stem)[:22]
    pidx = int(page_index) if page_index is not None else int(src_meta.get("page_index", 0))

    field_specs = [_dict_to_field_spec(f, i + 1) for i, f in enumerate(fields)]
    mode = (output_mode or "unique").strip().lower()
    if mode not in ("unique", "repeat_by_qty"):
        mode = "unique"

    job_id, job_dir = create_job("vdp")
    out_dir = job_dir / "outputs"

    all_warnings: List[str] = []
    cached_bgs: Dict[str, Tuple[float, float, float]] = {}
    items_meta: List[Dict[str, Any]] = []
    output_files_meta: List[Dict[str, Any]] = []
    row_filenames: List[str] = []

    merged_doc = pymupdf.open()
    total_pages = 0

    def _get_qty(row_dict: Dict[str, Any]) -> int:
        if mode != "repeat_by_qty":
            return 1
        key = (qty_column or "").strip().lower()
        ci = {str(k).strip().lower(): str(v).strip() for k, v in row_dict.items()}
        val = ci.get(key) if key else (ci.get("qty") or ci.get("soni") or ci.get("count") or "1")
        try:
            q = int(float(val or "1"))
            return max(1, min(500, q))
        except ValueError:
            return 1

    def _get_row_tag(row_dict: Dict[str, Any], idx: int) -> str:
        ci = {str(k).strip().lower(): str(v).strip() for k, v in row_dict.items()}
        if name_column and name_column.strip().lower() in ci and ci[name_column.strip().lower()]:
            return _sanitize_stem(ci[name_column.strip().lower()])[:24]
        for candidate in ("size", "razmer", "art", "artikul", "ean13", "barcode"):
            if candidate in ci and ci[candidate]:
                return _sanitize_stem(ci[candidate])[:24]
        first_non_empty = next((v for v in ci.values() if v), f"row_{idx}")
        return _sanitize_stem(first_non_empty)[:24]

    try:
        for idx, row in enumerate(rows, start=1):
            qty = _get_qty(row)
            single_doc, warns = render_vdp_row_to_doc(
                template_pdf_path=pdf_path,
                page_index=pidx,
                fields=field_specs,
                row=row,
                row_index=idx - 1,
                cached_auto_bgs=cached_bgs,
            )
            all_warnings.extend(warns)

            try:
                tag = _get_row_tag(row, idx)
                pdf_fname = f"{idx:03d}_{orig_stem}_{tag}.pdf"
                pdf_out = out_dir / pdf_fname
                single_doc.save(str(pdf_out), garbage=3, deflate=True)

                if convert_to_curves:
                    with tempfile.TemporaryDirectory() as td:
                        curved = Path(td) / "curved.pdf"
                        run_gs_pdfwrite(pdf_out, curved, convert_to_curves=True, color_mode="keep")
                        pdf_out.write_bytes(curved.read_bytes())

                # Re-open if curved so merged_doc also has curved vectors
                add_doc = pymupdf.open(str(pdf_out)) if convert_to_curves else single_doc
                try:
                    w_mm = round(pt_to_mm(add_doc[0].rect.width), 2)
                    h_mm = round(pt_to_mm(add_doc[0].rect.height), 2)
                    thumb_name = f"{idx:03d}_thumb.png"
                    if idx <= 60:
                        t_bytes, _, _ = _render_page_png_bytes(add_doc[0], max_px=450)
                        (out_dir / thumb_name).write_bytes(t_bytes)
                    else:
                        thumb_name = ""

                    for _ in range(qty):
                        merged_doc.insert_pdf(add_doc)
                        total_pages += 1
                finally:
                    if add_doc is not single_doc:
                        add_doc.close()

                row_filenames.append(pdf_fname)
                size_kb = round(pdf_out.stat().st_size / 1024, 1)
                output_files_meta.append({
                    "filename": pdf_fname,
                    "size_kb": size_kb,
                    "role": "vdp_row",
                    "width_mm": w_mm,
                    "height_mm": h_mm,
                    "preview_file": pdf_fname,
                    "thumb_file": thumb_name or None,
                })
                items_meta.append({
                    "index": idx,
                    "tag": tag,
                    "qty": qty,
                    "width_mm": w_mm,
                    "height_mm": h_mm,
                    "filename": pdf_fname,
                    "thumb_file": thumb_name or None,
                    "size_kb": size_kb,
                })
            finally:
                single_doc.close()

        combined_file: Optional[str] = None
        if len(merged_doc) > 0:
            combined_file = f"00_{orig_stem}_vdp_{len(merged_doc)}bet.pdf"
            c_path = out_dir / combined_file
            merged_doc.save(str(c_path), garbage=3, deflate=True)
            output_files_meta.insert(0, {
                "filename": combined_file,
                "size_kb": round(c_path.stat().st_size / 1024, 1),
                "role": "combined",
                "width_mm": items_meta[0]["width_mm"],
                "height_mm": items_meta[0]["height_mm"],
                "preview_file": combined_file,
                "thumb_file": items_meta[0]["thumb_file"],
            })
    finally:
        merged_doc.close()

    all_pdf_names = [f["filename"] for f in output_files_meta]
    zip_filename: Optional[str] = None
    if len(all_pdf_names) > 1:
        zip_path = bundle_job_outputs_zip(job_id, all_pdf_names)
        zip_filename = zip_path.name

    primary_file = combined_file or row_filenames[0]
    payload = {
        "job_id": job_id,
        "tool": "vdp",
        "source_job_id": source_job_id,
        "rows_count": len(items_meta),
        "total_pages": total_pages,
        "converted_to_curves": bool(convert_to_curves),
        "warnings": all_warnings,
        "items": items_meta,
        "output_files": output_files_meta,
        "row_files": row_filenames,
        "combined_file": combined_file,
        "primary_file": primary_file,
        "zip_file": zip_filename,
        "outputs": all_pdf_names,
    }
    save_job_meta(job_id, payload)
    return payload
