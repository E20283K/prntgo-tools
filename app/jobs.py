"""Job directory management, file lookup, ZIP bundling, and automatic cleanup."""

from __future__ import annotations

import json
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import JOB_TTL_HOURS, JOBS_DIR


def create_job(tool: str) -> tuple[str, Path]:
    """Create a fresh job directory under data/jobs/<job_id>."""
    cleanup_old_jobs()
    job_id = f"{tool}_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    job_dir = JOBS_DIR / job_id
    (job_dir / "inputs").mkdir(parents=True, exist_ok=True)
    (job_dir / "outputs").mkdir(parents=True, exist_ok=True)
    save_job_meta(job_id, {"job_id": job_id, "tool": tool, "created_at": time.time(), "outputs": []})
    return job_id, job_dir


def get_job_dir(job_id: str) -> Path:
    # Prevent path traversal
    safe_id = Path(job_id).name
    job_dir = JOBS_DIR / safe_id
    if not job_dir.is_dir():
        raise FileNotFoundError(f"Job topilmadi: {safe_id}")
    return job_dir


def save_job_meta(job_id: str, meta: Dict[str, Any]) -> None:
    job_dir = JOBS_DIR / Path(job_id).name
    meta_path = job_dir / "meta.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def load_job_meta(job_id: str) -> Dict[str, Any]:
    job_dir = get_job_dir(job_id)
    meta_path = job_dir / "meta.json"
    if not meta_path.is_file():
        return {"job_id": job_id, "outputs": []}
    return json.loads(meta_path.read_text(encoding="utf-8"))


def get_job_output_file(job_id: str, filename: str) -> Path:
    job_dir = get_job_dir(job_id)
    safe_name = Path(filename).name
    file_path = job_dir / "outputs" / safe_name
    if not file_path.is_file():
        raise FileNotFoundError(f"Fayl topilmadi: {safe_name}")
    return file_path


def bundle_job_outputs_zip(job_id: str, filenames: Optional[List[str]] = None) -> Path:
    """Bundle output files of a job into a single ZIP archive."""
    job_dir = get_job_dir(job_id)
    out_dir = job_dir / "outputs"
    zip_path = out_dir / f"{job_id}_all.zip"
    targets = (
        [out_dir / Path(f).name for f in filenames]
        if filenames
        else [p for p in sorted(out_dir.iterdir()) if p.is_file() and p.suffix.lower() != ".zip"]
    )
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in targets:
            if p.is_file():
                zf.write(p, arcname=p.name)
    return zip_path


def cleanup_old_jobs() -> int:
    """Delete job folders older than JOB_TTL_HOURS."""
    if JOB_TTL_HOURS <= 0:
        return 0
    cutoff = time.time() - (JOB_TTL_HOURS * 3600)
    removed = 0
    for item in JOBS_DIR.iterdir():
        if not item.is_dir():
            continue
        try:
            mtime = item.stat().st_mtime
            if mtime < cutoff:
                shutil.rmtree(item, ignore_errors=True)
                removed += 1
        except OSError:
            pass
    return removed


def delete_job(job_id: str) -> None:
    """Delete a single job directory safely."""
    job_dir = get_job_dir(job_id)
    shutil.rmtree(job_dir, ignore_errors=False)


def _summarize_job_meta(tool: str, meta: Dict[str, Any], pdf_count: int) -> str:
    if tool == "label_imp":
        n = meta.get("designs_count") or len(meta.get("designs") or [])
        tag = " · Krivoy" if meta.get("converted_to_curves") else ""
        return f"{n} ta stiker{tag}" if n else f"{pdf_count} ta PDF{tag}"
    if tool == "print_imp":
        sheet = meta.get("sheet_mm") or []
        sheets = meta.get("calculated_sheets")
        parts = []
        if len(sheet) == 2:
            parts.append(f"{sheet[0]:g}×{sheet[1]:g} mm")
        if sheets:
            parts.append(f"{sheets} list")
        if meta.get("converted_to_curves"):
            parts.append("Krivoy")
        return " · ".join(parts) if parts else f"{pdf_count} ta PDF"
    if tool == "extractor":
        n = meta.get("items_count") or pdf_count
        return f"{n} ta ajratilgan obyekt"
    if tool == "sela":
        lbl = meta.get("total_labels")
        pg = meta.get("page_count")
        if lbl:
            return f"{lbl} ta etiketka ({pg or 1} bet)"
    if tool == "vdp":
        rows = meta.get("rows_count")
        pg = meta.get("total_pages")
        if rows:
            return f"{rows} variant ({pg or rows} bet)"
    if tool == "proof":
        sc = meta.get("sheet_count")
        return f"{sc or 1} varaq tasdiqlash blankasi"
    if tool in ("resizer", "folder", "bleed_dieline"):
        n = meta.get("items_count") or pdf_count
        return f"{n} ta vektor dizayn"
    if tool in ("pdf_prep", "pdf_prep_organize", "pdf_prep_fix"):
        n = meta.get("total_output_pages") or meta.get("files_count") or pdf_count
        return f"{n} ta fayl/sahifa"
    if tool == "color_studio":
        plates = meta.get("plates_count") or 0
        cols = len(meta.get("final_colors") or [])
        return f"{cols} rang · {plates} plyonka" if plates else f"{cols} rang"
    return f"{pdf_count} ta PDF"


def list_recent_jobs(limit: int = 30) -> List[Dict[str, Any]]:
    """Lists recent completed jobs with real output files, newest first."""
    safe_limit = max(1, min(int(limit), 100))
    if not JOBS_DIR.is_dir():
        return []

    records: List[Dict[str, Any]] = []
    for item in JOBS_DIR.iterdir():
        if not item.is_dir():
            continue
        job_id = item.name
        if job_id.startswith("test_") or job_id.startswith("preflight_"):
            continue
        out_dir = item / "outputs"
        if not out_dir.is_dir():
            continue

        meta_path = item / "meta.json"
        meta: Dict[str, Any] = {}
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}

        tool = str(meta.get("tool") or job_id.split("_")[0])
        if tool.endswith("_src") or tool == "preflight":
            continue

        pdf_files: List[Dict[str, Any]] = []
        other_files: List[Dict[str, Any]] = []
        zip_file: Optional[str] = meta.get("zip_file")
        try:
            for p in sorted(out_dir.iterdir()):
                if not p.is_file():
                    continue
                low = p.name.lower()
                if low.endswith("_thumb.png") or low.endswith("_preview.png"):
                    continue
                size_kb = round(p.stat().st_size / 1024, 1)
                if low.endswith(".zip"):
                    if not zip_file:
                        zip_file = p.name
                elif low.endswith(".pdf"):
                    pdf_files.append({"filename": p.name, "size_kb": size_kb})
                elif low.endswith((".png", ".svg", ".eps")):
                    other_files.append({"filename": p.name, "size_kb": size_kb})
        except OSError:
            continue

        if not pdf_files and not zip_file and not other_files:
            continue

        if zip_file and not (out_dir / Path(zip_file).name).is_file():
            zip_file = None

        primary_file = (
            meta.get("primary_file")
            or meta.get("primary_design_file")
            or meta.get("remapped_file")
            or meta.get("pdf_file")
            or meta.get("output_file")
            or (pdf_files[0]["filename"] if pdf_files else None)
            or (other_files[0]["filename"] if other_files else zip_file)
        )
        if primary_file and not (out_dir / Path(str(primary_file)).name).is_file():
            primary_file = pdf_files[0]["filename"] if pdf_files else zip_file

        try:
            created_at = float(meta.get("created_at") or meta_path.stat().st_mtime if meta_path.is_file() else item.stat().st_mtime)
        except Exception:
            created_at = 0.0

        records.append({
            "job_id": job_id,
            "tool": tool,
            "created_at": created_at,
            "primary_file": primary_file,
            "pdf_files": pdf_files[:20],
            "pdf_count": len(pdf_files),
            "zip_file": zip_file,
            "summary": _summarize_job_meta(tool, meta, len(pdf_files)),
        })

    records.sort(key=lambda r: r["created_at"], reverse=True)
    return records[:safe_limit]
