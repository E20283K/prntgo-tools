"""Shared filesystem bridge between Web (FastAPI) and Telegram Bot containers.

Both containers share ``DATA_DIR`` (``/app/data``). This module coordinates:
- Bot online heartbeat (``tg_bridge/heartbeat.json``)
- Authorized Telegram recipients registry (``tg_bridge/recipients.json``)
- Short-lived deep-link tokens for 1-click Web -> Bot linking (``tg_bridge/link_tokens/``)
- Crash-safe atomic outbox queue (``tg_bridge/outbox/{pending,processing,done,failed}/``)
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import app.config as app_config
from app.jobs import get_job_dir

BOT_ONLINE_TTL_SEC = 90.0
LINK_TOKEN_TTL_SEC = 600.0  # 10 minutes
DELIVERY_RETENTION_HOURS = 48
RECIPIENT_TOUCH_MIN_INTERVAL_SEC = 60.0

DELIVERY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
LINK_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{6,24}$")

_RECIPIENTS_LOCK = threading.Lock()
_RECIPIENT_TOUCH_CACHE: Dict[int, tuple[float, str, str]] = {}


def get_bridge_dir() -> Path:
    d = Path(app_config.TG_BRIDGE_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _link_tokens_dir() -> Path:
    d = get_bridge_dir() / "link_tokens"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _outbox_dirs() -> Dict[str, Path]:
    root = get_bridge_dir() / "outbox"
    dirs = {
        "pending": root / "pending",
        "processing": root / "processing",
        "done": root / "done",
        "failed": root / "failed",
    }
    for p in dirs.values():
        p.mkdir(parents=True, exist_ok=True)
    return dirs


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(path))


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


# ---------------------------------------------------------------------------
# Bot Heartbeat
# ---------------------------------------------------------------------------
def write_bot_heartbeat(
    bot_username: str,
    bot_name: str = "",
    bot_id: Optional[int] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "bot_username": (bot_username or "").lstrip("@").strip(),
        "bot_name": (bot_name or "").strip(),
        "bot_id": bot_id,
        "pid": os.getpid(),
        "updated_at": time.time(),
    }
    _atomic_write_json(get_bridge_dir() / "heartbeat.json", payload)
    return payload


def get_bot_status() -> Dict[str, Any]:
    data = _read_json(get_bridge_dir() / "heartbeat.json") or {}
    updated_at = float(data.get("updated_at") or 0.0)
    online = updated_at > 0 and (time.time() - updated_at) <= BOT_ONLINE_TTL_SEC
    return {
        "bot_online": online,
        "bot_username": str(data.get("bot_username") or ""),
        "bot_name": str(data.get("bot_name") or ""),
        "updated_at": updated_at or None,
    }


# ---------------------------------------------------------------------------
# Recipients Registry
# ---------------------------------------------------------------------------
def _recipients_path() -> Path:
    return get_bridge_dir() / "recipients.json"


def _load_recipients_map() -> Dict[str, Dict[str, Any]]:
    data = _read_json(_recipients_path()) or {}
    raw = data.get("recipients")
    return dict(raw) if isinstance(raw, dict) else {}


def _is_recipient_allowed(rec: Dict[str, Any], allowed_ids: set[int]) -> bool:
    if not allowed_ids:
        return True
    try:
        cid = int(rec.get("chat_id"))
    except (TypeError, ValueError):
        return False
    if cid in allowed_ids:
        return True
    chat_type = str(rec.get("chat_type") or "private")
    if chat_type in ("group", "supergroup"):
        try:
            linked_by = int(rec.get("linked_by") or 0)
        except (TypeError, ValueError):
            linked_by = 0
        if linked_by and linked_by in allowed_ids:
            return True
    return False


def upsert_recipient(
    chat_id: int,
    *,
    name: str,
    username: str = "",
    chat_type: str = "private",
    linked_by: Optional[int] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Register or refresh an authorized Telegram chat in ``recipients.json``."""
    cid = int(chat_id)
    clean_name = (name or "").strip() or f"Chat {cid}"
    clean_username = (username or "").lstrip("@").strip()
    clean_type = (chat_type or "private").strip() or "private"
    now = time.time()

    with _RECIPIENTS_LOCK:
        cached = _RECIPIENT_TOUCH_CACHE.get(cid)
        if (
            not force
            and cached is not None
            and (now - cached[0]) < RECIPIENT_TOUCH_MIN_INTERVAL_SEC
            and cached[1] == clean_name
            and cached[2] == clean_username
        ):
            existing = _load_recipients_map().get(str(cid))
            if existing:
                return existing

        items = _load_recipients_map()
        prev = items.get(str(cid)) or {}
        record: Dict[str, Any] = {
            "chat_id": cid,
            "name": clean_name,
            "username": clean_username,
            "chat_type": clean_type,
            "linked_by": int(linked_by) if linked_by is not None else prev.get("linked_by"),
            "first_seen_at": float(prev.get("first_seen_at") or now),
            "last_seen_at": now,
        }
        items[str(cid)] = record
        _atomic_write_json(_recipients_path(), {"recipients": items, "updated_at": now})
        _RECIPIENT_TOUCH_CACHE[cid] = (now, clean_name, clean_username)
        return record


def remove_recipient(chat_id: int) -> bool:
    cid = int(chat_id)
    with _RECIPIENTS_LOCK:
        items = _load_recipients_map()
        if str(cid) not in items:
            return False
        items.pop(str(cid), None)
        _RECIPIENT_TOUCH_CACHE.pop(cid, None)
        _atomic_write_json(_recipients_path(), {"recipients": items, "updated_at": time.time()})
        return True


def list_recipients() -> List[Dict[str, Any]]:
    allowed = app_config.get_allowed_telegram_ids()
    items = _load_recipients_map()
    out: List[Dict[str, Any]] = []
    for rec in items.values():
        if not isinstance(rec, dict):
            continue
        if not _is_recipient_allowed(rec, allowed):
            continue
        out.append(rec)
    out.sort(key=lambda r: float(r.get("last_seen_at") or 0.0), reverse=True)
    return out


def get_recipient(chat_id: int) -> Optional[Dict[str, Any]]:
    cid = int(chat_id)
    for rec in list_recipients():
        if int(rec.get("chat_id") or 0) == cid:
            return rec
    return None


def is_valid_recipient(chat_id: int) -> bool:
    return get_recipient(chat_id) is not None


# ---------------------------------------------------------------------------
# 1-Click Web -> Bot Deep-Link Tokens
# ---------------------------------------------------------------------------
def create_link_token() -> Dict[str, Any]:
    now = time.time()
    token = uuid.uuid4().hex[:10]
    expires_at = now + LINK_TOKEN_TTL_SEC
    payload: Dict[str, Any] = {
        "token": token,
        "created_at": now,
        "expires_at": expires_at,
        "linked": False,
        "recipient": None,
    }
    _atomic_write_json(_link_tokens_dir() / f"{token}.json", payload)
    status = get_bot_status()
    uname = status.get("bot_username") or ""
    deep_link = f"https://t.me/{uname}?start=link_{token}" if uname else ""
    return {
        "token": token,
        "deep_link_url": deep_link,
        "bot_username": uname,
        "bot_online": status["bot_online"],
        "expires_at": expires_at,
    }


def consume_link_token(
    token: str,
    *,
    chat_id: int,
    name: str,
    username: str = "",
    chat_type: str = "private",
    linked_by: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    if not token or not LINK_TOKEN_RE.match(token):
        return None
    path = _link_tokens_dir() / f"{token}.json"
    data = _read_json(path)
    if not data:
        return None
    if time.time() > float(data.get("expires_at") or 0.0):
        return None
    if data.get("linked"):
        return None

    rec = upsert_recipient(
        chat_id,
        name=name,
        username=username,
        chat_type=chat_type,
        linked_by=linked_by,
        force=True,
    )
    data["linked"] = True
    data["linked_at"] = time.time()
    data["recipient"] = rec
    _atomic_write_json(path, data)
    return rec


def check_link_token(token: str) -> Dict[str, Any]:
    if not token or not LINK_TOKEN_RE.match(token):
        return {"token": token, "linked": False, "expired": True, "recipient": None}
    data = _read_json(_link_tokens_dir() / f"{token}.json")
    if not data:
        return {"token": token, "linked": False, "expired": True, "recipient": None}
    expired = time.time() > float(data.get("expires_at") or 0.0)
    return {
        "token": token,
        "linked": bool(data.get("linked")),
        "expired": expired and not bool(data.get("linked")),
        "recipient": data.get("recipient"),
    }


# ---------------------------------------------------------------------------
# Outbox Queue (Web -> Bot)
# ---------------------------------------------------------------------------
def _safe_filenames(filenames: Optional[Sequence[str]]) -> Optional[List[str]]:
    if not filenames:
        return None
    cleaned: List[str] = []
    for fn in filenames:
        safe = Path(str(fn)).name
        if safe and safe not in cleaned:
            cleaned.append(safe)
    return cleaned or None


def enqueue_job_delivery(
    job_id: str,
    chat_id: int,
    *,
    filenames: Optional[Sequence[str]] = None,
    note: str = "",
    include_cdr: bool = False,
    cdr_version: int = 18,
    source: str = "web_manual",
    title: str = "",
) -> Dict[str, Any]:
    """Queue a completed job's outputs for delivery via Telegram Bot."""
    cid = int(chat_id)
    recipient = get_recipient(cid)
    if not recipient:
        raise ValueError(
            "Tanlangan Telegram qabul qiluvchi topilmadi yoki ruxsat etilmagan. "
            "Avval botga /start yuboring."
        )

    safe_job_id = Path(str(job_id)).name
    get_job_dir(safe_job_id)  # Raises FileNotFoundError if missing

    dirs = _outbox_dirs()
    delivery_id = f"tg_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    now = time.time()
    payload: Dict[str, Any] = {
        "delivery_id": delivery_id,
        "kind": "job",
        "chat_id": cid,
        "recipient_name": recipient.get("name", ""),
        "job_id": safe_job_id,
        "filenames": _safe_filenames(filenames),
        "include_cdr": bool(include_cdr),
        "cdr_version": max(12, min(26, int(cdr_version or 18))),
        "title": (title or "").strip(),
        "note": (note or "").strip()[:300],
        "source": source,
        "status": "pending",
        "attempts": 0,
        "created_at": now,
        "updated_at": now,
        "error": None,
    }
    _atomic_write_json(dirs["pending"] / f"{delivery_id}.json", payload)
    return payload


def enqueue_error_notice(
    chat_id: int,
    *,
    title: str,
    error: str,
    note: str = "",
    source: str = "web_async",
) -> Optional[Dict[str, Any]]:
    """Queue an error notification for an async background job; never raises on invalid chat."""
    try:
        cid = int(chat_id)
    except (TypeError, ValueError):
        return None
    recipient = get_recipient(cid)
    if not recipient:
        return None

    dirs = _outbox_dirs()
    delivery_id = f"tg_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    now = time.time()
    payload: Dict[str, Any] = {
        "delivery_id": delivery_id,
        "kind": "error",
        "chat_id": cid,
        "recipient_name": recipient.get("name", ""),
        "title": (title or "Topshiriq").strip(),
        "error_message": (error or "Noma'lum xatolik").strip()[:1200],
        "note": (note or "").strip()[:300],
        "source": source,
        "status": "pending",
        "attempts": 0,
        "created_at": now,
        "updated_at": now,
        "error": None,
    }
    _atomic_write_json(dirs["pending"] / f"{delivery_id}.json", payload)
    return payload


def claim_next_pending_deliveries(limit: int = 5) -> List[Dict[str, Any]]:
    """Atomically move up to ``limit`` pending deliveries into ``processing/``."""
    dirs = _outbox_dirs()
    claimed: List[Dict[str, Any]] = []
    candidates = sorted(
        (p for p in dirs["pending"].glob("*.json") if not p.name.startswith(".")),
        key=lambda p: p.name,
    )
    for src in candidates[: max(1, int(limit))]:
        dst = dirs["processing"] / src.name
        try:
            os.replace(str(src), str(dst))
        except FileNotFoundError:
            continue
        except OSError:
            continue
        data = _read_json(dst)
        if not data:
            dst.unlink(missing_ok=True)
            continue
        data["status"] = "processing"
        data["attempts"] = int(data.get("attempts") or 0) + 1
        data["claimed_at"] = time.time()
        data["updated_at"] = time.time()
        _atomic_write_json(dst, data)
        claimed.append(data)
    return claimed


def complete_delivery(
    delivery_id: str,
    *,
    ok: bool,
    error: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Move a delivery record from ``processing/`` to ``done/`` or ``failed/``."""
    if not delivery_id or not DELIVERY_ID_RE.match(delivery_id):
        return None
    dirs = _outbox_dirs()
    src = dirs["processing"] / f"{delivery_id}.json"
    if not src.is_file():
        src = dirs["pending"] / f"{delivery_id}.json"
    data = _read_json(src)
    if not data:
        return None

    now = time.time()
    data["status"] = "done" if ok else "failed"
    data["finished_at"] = now
    data["updated_at"] = now
    data["error"] = None if ok else (str(error or "Yuborishda xatolik")[:800])

    target_dir = dirs["done"] if ok else dirs["failed"]
    _atomic_write_json(target_dir / f"{delivery_id}.json", data)
    src.unlink(missing_ok=True)
    return data


def recover_stale_processing(stale_after_sec: float = 300.0, max_attempts: int = 3) -> int:
    """Re-queue stale ``processing/`` files left behind after a bot restart/crash."""
    dirs = _outbox_dirs()
    now = time.time()
    recovered = 0
    for p in dirs["processing"].glob("*.json"):
        if p.name.startswith("."):
            continue
        data = _read_json(p)
        if not data:
            p.unlink(missing_ok=True)
            continue
        claimed_at = float(data.get("claimed_at") or data.get("updated_at") or 0.0)
        if (now - claimed_at) < stale_after_sec:
            continue
        attempts = int(data.get("attempts") or 0)
        if attempts >= max_attempts:
            data["status"] = "failed"
            data["error"] = "Yuborish vaqti tugadi (bot qayta ishga tushgan)."
            data["finished_at"] = now
            data["updated_at"] = now
            _atomic_write_json(dirs["failed"] / p.name, data)
        else:
            data["status"] = "pending"
            data["updated_at"] = now
            _atomic_write_json(dirs["pending"] / p.name, data)
        p.unlink(missing_ok=True)
        recovered += 1
    return recovered


def get_delivery_status(delivery_id: str) -> Optional[Dict[str, Any]]:
    if not delivery_id or not DELIVERY_ID_RE.match(delivery_id):
        return None
    dirs = _outbox_dirs()
    for state in ("done", "failed", "processing", "pending"):
        p = dirs[state] / f"{delivery_id}.json"
        data = _read_json(p)
        if data:
            return {
                "delivery_id": data.get("delivery_id", delivery_id),
                "status": data.get("status", state),
                "kind": data.get("kind", "job"),
                "chat_id": data.get("chat_id"),
                "recipient_name": data.get("recipient_name", ""),
                "job_id": data.get("job_id"),
                "created_at": data.get("created_at"),
                "finished_at": data.get("finished_at"),
                "error": data.get("error"),
            }
    return None


def cleanup_old_bridge_files() -> int:
    """Remove expired link tokens and old completed/failed outbox records."""
    now = time.time()
    removed = 0

    for p in _link_tokens_dir().glob("*.json"):
        data = _read_json(p)
        expires_at = float((data or {}).get("expires_at") or 0.0)
        if not data or now > (expires_at + 600.0):
            try:
                p.unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass

    dirs = _outbox_dirs()
    cutoff = now - (DELIVERY_RETENTION_HOURS * 3600.0)
    for bucket in ("done", "failed"):
        for p in dirs[bucket].glob("*.json"):
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                pass

    return removed
