"""Short-token persistent handoff registry for Telegram Bot inline keyboards.

Telegram enforces a strict 64-byte UTF-8 limit on ``InlineKeyboardButton.callback_data``.
Instead of embedding ``job_id`` and full filenames directly into callback strings, every
job output bundle is registered under an 8-character hex token stored inside
``JOBS_DIR/_tg_tokens/<token>.json``. Resulting callbacks stay under ~24 bytes even for
multi-file jobs with long Cyrillic/Latin filenames and survive bot restarts within TTL.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from app.config import JOB_TTL_HOURS, JOBS_DIR
from app.jobs import get_job_dir, get_job_output_file

TOKEN_RE = re.compile(r"^[0-9a-fA-F]{6,16}$")
MAX_CALLBACK_BYTES = 64


def _tokens_dir() -> Path:
    d = JOBS_DIR / "_tg_tokens"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cleanup_expired_tokens() -> int:
    """Remove expired token metadata files older than JOB_TTL_HOURS."""
    if JOB_TTL_HOURS <= 0:
        return 0
    cutoff = time.time() - (max(1, JOB_TTL_HOURS) * 3600)
    removed = 0
    tdir = _tokens_dir()
    for p in tdir.glob("*.json"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
                removed += 1
        except OSError:
            pass
    return removed


def make_callback(prefix: str, *parts: str) -> str:
    """Build a callback_data string and guarantee it fits Telegram's 64-byte limit."""
    cb = ":".join([prefix, *parts])
    raw_len = len(cb.encode("utf-8"))
    if raw_len > MAX_CALLBACK_BYTES:
        raise ValueError(
            f"Telegram callback_data exceeds {MAX_CALLBACK_BYTES} bytes ({raw_len}): {cb!r}"
        )
    return cb


def register_handoff(
    job_id: str,
    filenames: Sequence[str],
    *,
    dieline_filename: Optional[str] = None,
    combined_file: Optional[str] = None,
    zip_file: Optional[str] = None,
    source_tool: str = "",
    label: str = "",
    extra: Optional[Dict[str, Any]] = None,
) -> str:
    """Register a job output set and return an 8-character lookup token."""
    cleanup_expired_tokens()
    clean_names: List[str] = []
    for fn in filenames:
        if not fn:
            continue
        safe = Path(str(fn)).name
        if safe not in clean_names:
            clean_names.append(safe)

    token = uuid.uuid4().hex[:8]
    payload: Dict[str, Any] = {
        "token": token,
        "job_id": Path(str(job_id)).name,
        "filenames": clean_names,
        "dieline_filename": Path(dieline_filename).name if dieline_filename else None,
        "combined_file": Path(combined_file).name if combined_file else None,
        "zip_file": Path(zip_file).name if zip_file else None,
        "source_tool": source_tool,
        "label": label,
        "extra": dict(extra or {}),
        "created_at": time.time(),
    }
    target = _tokens_dir() / f"{token}.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return token


def resolve_handoff(token: str) -> Optional[Dict[str, Any]]:
    """Resolve a short token back to its handoff payload, or None if missing/expired."""
    if not token or not TOKEN_RE.match(token):
        return None
    target = _tokens_dir() / f"{token}.json"
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    job_id = data.get("job_id")
    if not job_id:
        return None
    try:
        get_job_dir(str(job_id))
    except FileNotFoundError:
        return None
    return data


def resolve_handoff_paths(
    payload: Dict[str, Any],
    *,
    pdf_only: bool = False,
) -> List[Path]:
    """Return existing output Path objects for all filenames stored in a handoff payload."""
    job_id = str(payload.get("job_id") or "")
    if not job_id:
        return []
    paths: List[Path] = []
    for fn in payload.get("filenames") or []:
        try:
            p = get_job_output_file(job_id, str(fn))
        except FileNotFoundError:
            continue
        if pdf_only and p.suffix.lower() != ".pdf":
            continue
        paths.append(p)
    return paths
