"""Universal multi-file upload collector for the Telegram Bot.

Handles:
- Single PDF upload
- Telegram Media Groups (albums of 2..10 PDFs delivered concurrently with shared media_group_id)
- Sequential forwarded documents (user forwards 3..20 PDFs one after another)
- ZIP archives containing multiple PDFs (with zip-slip and file-count safety checks)

Files are staged directly on disk inside a temporary ``tg_batch`` job directory so
FSM memory never holds large binary buffers. A per-user asyncio lock + short debounce
merges album bursts into a single live-edited status message with Continue / Pop / Clear
controls.
"""

from __future__ import annotations

import asyncio
import html
import io
import zipfile
from pathlib import Path
from typing import Any, Callable, Awaitable, Dict, List, Optional, Sequence, Tuple

from app.jobs import create_job, get_job_dir

MAX_TG_DOWNLOAD_BYTES = 20 * 1024 * 1024  # Telegram Bot API standard download cap (20 MB)
MAX_BATCH_FILES = 50
MAX_ZIP_PDF_BYTES = 50 * 1024 * 1024  # Per-entry uncompressed safety limit

_USER_LOCKS: Dict[int, asyncio.Lock] = {}
_USER_TIMERS: Dict[int, asyncio.Task[Any]] = {}


def get_user_lock(user_id: int) -> asyncio.Lock:
    lock = _USER_LOCKS.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _USER_LOCKS[user_id] = lock
    return lock


def cancel_user_timer(user_id: int) -> None:
    task = _USER_TIMERS.pop(user_id, None)
    if task and not task.done():
        task.cancel()


def _safe_unique_filename(out_dir: Path, raw_name: str, fallback_ext: str = ".pdf") -> str:
    """Return a path-safe filename that does not collide with existing files in out_dir."""
    base = Path(raw_name or f"file{fallback_ext}").name
    base = "".join(ch if ch not in '<>:"/\\|?*\x00' else "_" for ch in base).strip()
    if not base:
        base = f"file{fallback_ext}"
    stem = Path(base).stem or "file"
    suffix = Path(base).suffix or fallback_ext
    candidate = f"{stem}{suffix}"
    idx = 2
    while (out_dir / candidate).exists():
        candidate = f"{stem}_{idx}{suffix}"
        idx += 1
    return candidate


def extract_pdfs_from_zip_bytes(
    zip_bytes: bytes,
    *,
    allowed_exts: Sequence[str] = (".pdf",),
    max_files: int = MAX_BATCH_FILES,
) -> List[Tuple[str, bytes]]:
    """Safely extract matching files (default .pdf) from a ZIP archive in memory.

    Prevents zip-slip path traversal, ignores macOS ``__MACOSX`` metadata entries, and
    caps both entry count and uncompressed size.
    """
    exts = {e.lower() for e in allowed_exts}
    extracted: List[Tuple[str, bytes]] = []
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            parts = Path(info.filename).parts
            if any(p in ("..", "__MACOSX") for p in parts):
                continue
            name = Path(info.filename).name
            if not name or name.startswith("._"):
                continue
            if Path(name).suffix.lower() not in exts:
                continue
            if info.file_size > MAX_ZIP_PDF_BYTES:
                continue
            data = zf.read(info)
            if not data:
                continue
            extracted.append((name, data))
            if len(extracted) >= max_files:
                break
    return extracted


def stage_files_to_job(
    files: Sequence[Tuple[str, bytes]],
    *,
    existing_job_id: Optional[str] = None,
    allowed_exts: Sequence[str] = (".pdf",),
    allow_zip: bool = True,
    max_total_files: int = MAX_BATCH_FILES,
    current_count: int = 0,
) -> Tuple[str, List[Dict[str, Any]], List[str]]:
    """Write incoming (filename, raw_bytes) pairs into a ``tg_batch`` job's outputs/.

    Returns ``(job_id, added_entries, warnings)``.
    Each entry is ``{"filename": stored_name, "orig_name": orig_name, "size_kb": float}``.
    """
    exts = {e.lower() for e in allowed_exts}
    warnings: List[str] = []
    to_write: List[Tuple[str, bytes]] = []

    for orig_name, raw in files:
        safe_orig = Path(orig_name or "file.pdf").name
        ext = Path(safe_orig).suffix.lower()
        if allow_zip and ext == ".zip":
            try:
                remaining = max(0, max_total_files - current_count - len(to_write))
                if remaining <= 0:
                    warnings.append(f"Maksimal {max_total_files} ta fayl limiti to'ldi.")
                    break
                inner = extract_pdfs_from_zip_bytes(raw, allowed_exts=allowed_exts, max_files=remaining)
                if not inner:
                    warnings.append(f"{safe_orig} ichida mos fayl topilmadi.")
                else:
                    to_write.extend(inner)
            except zipfile.BadZipFile:
                warnings.append(f"{safe_orig} buzilgan ZIP arxiv.")
        elif ext in exts:
            if current_count + len(to_write) >= max_total_files:
                warnings.append(f"Maksimal {max_total_files} ta fayl limiti to'ldi.")
                break
            to_write.append((safe_orig, raw))
        else:
            allowed_label = ", ".join(sorted(exts)) + (" yoki .zip" if allow_zip else "")
            warnings.append(f"{safe_orig} o'tkazib yuborildi (faqat {allowed_label}).")

    if not to_write:
        return existing_job_id or "", [], warnings

    if existing_job_id:
        job_id = existing_job_id
        job_dir = get_job_dir(job_id)
    else:
        job_id, job_dir = create_job("tg_batch")
    out_dir = job_dir / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)

    added: List[Dict[str, Any]] = []
    for orig_name, raw in to_write:
        stored_name = _safe_unique_filename(out_dir, orig_name, fallback_ext=Path(orig_name).suffix or ".pdf")
        dst = out_dir / stored_name
        dst.write_bytes(raw)
        added.append({
            "filename": stored_name,
            "orig_name": orig_name,
            "size_kb": round(len(raw) / 1024.0, 1),
        })

    return job_id, added, warnings


def format_batch_status_text(
    tool_title: str,
    staged_files: Sequence[Dict[str, Any]],
    *,
    hint: str = "",
    warnings: Sequence[str] = (),
) -> str:
    """Format the live multi-file upload summary message in Uzbek HTML."""
    count = len(staged_files)
    lines = [f"📎 <b>{html.escape(tool_title)} — yuklangan fayllar ({count} ta):</b>"]
    for idx, item in enumerate(staged_files[:12], start=1):
        fname = html.escape(str(item.get("orig_name") or item.get("filename") or "fayl.pdf"))
        kb = item.get("size_kb", 0)
        lines.append(f"{idx}. <code>{fname}</code> ({kb} KB)")
    if count > 12:
        lines.append(f"<i>... va yana {count - 12} ta fayl</i>")
    if warnings:
        lines.append("")
        for w in warnings[:3]:
            lines.append(f"⚠️ {html.escape(w)}")
    lines.append("")
    if hint:
        lines.append(hint)
    else:
        lines.append("Yana PDF (yoki albom / ZIP) yuboring, yoki <b>Davom etish</b> tugmasini bosing:")
    return "\n".join(lines)


def build_batch_kb(tool_key: str, file_count: int, *, proceed_label: Optional[str] = None) -> Any:
    """Build the inline keyboard for the live multi-file staging prompt."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    rows: List[List[Any]] = []
    if file_count > 0:
        btn_text = proceed_label or f"▶️ Davom etish ({file_count} ta fayl)"
        rows.append([InlineKeyboardButton(text=btn_text, callback_data=f"batch:done:{tool_key}")])
        rows.append([
            InlineKeyboardButton(text="↩️ Oxirgisini o'chirish", callback_data=f"batch:pop:{tool_key}"),
            InlineKeyboardButton(text="🗑 Tozalash", callback_data=f"batch:clear:{tool_key}"),
        ])
    rows.append([InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def collect_document_into_batch(
    message: Any,
    state: Any,
    *,
    tool_key: str,
    tool_title: str,
    allowed_exts: Sequence[str] = (".pdf",),
    allow_zip: bool = True,
    proceed_label_fn: Optional[Callable[[int], str]] = None,
    hint: str = "",
) -> None:
    """Download a Telegram document into the active tool's staged batch with album debounce."""
    doc = message.document
    if doc is None:
        return
    user_id = message.from_user.id if message.from_user else message.chat.id
    orig_name = Path(doc.file_name or "document.pdf").name

    if doc.file_size and doc.file_size > MAX_TG_DOWNLOAD_BYTES:
        mb = round(doc.file_size / (1024 * 1024), 1)
        await message.answer(
            f"⚠️ <code>{html.escape(orig_name)}</code> ({mb} MB) Telegram bot yuklash limitidan (20 MB) katta.\n"
            f"Katta fayllarni <b>Web Ilova</b> orqali yuklang."
        )
        return

    lock = get_user_lock(user_id)
    async with lock:
        cancel_user_timer(user_id)
        data = await state.get_data()
        existing_job_id: Optional[str] = data.get("batch_job_id")
        staged_files: List[Dict[str, Any]] = list(data.get("batch_files") or [])

        buf = io.BytesIO()
        await message.bot.download(doc, destination=buf)
        raw = buf.getvalue()

        new_job_id, added, warnings = await asyncio.to_thread(
            stage_files_to_job,
            [(orig_name, raw)],
            existing_job_id=existing_job_id,
            allowed_exts=allowed_exts,
            allow_zip=allow_zip,
            current_count=len(staged_files),
        )
        if new_job_id:
            existing_job_id = new_job_id
        if added:
            staged_files.extend(added)

        await state.update_data(
            batch_tool=tool_key,
            batch_job_id=existing_job_id,
            batch_files=staged_files,
            batch_warnings=warnings,
        )

        delay = 0.75 if getattr(message, "media_group_id", None) else 0.30

        async def _flush_status() -> None:
            try:
                await asyncio.sleep(delay)
                async with get_user_lock(user_id):
                    cur = await state.get_data()
                    files_now: List[Dict[str, Any]] = list(cur.get("batch_files") or [])
                    warns_now: List[str] = list(cur.get("batch_warnings") or [])
                    status_msg_id: Optional[int] = cur.get("batch_status_msg_id")

                    if not files_now:
                        warn_txt = "\n".join(f"⚠️ {html.escape(w)}" for w in warns_now) or "Mos fayl qabul qilinmadi."
                        await message.answer(warn_txt)
                        return

                    text = format_batch_status_text(
                        tool_title,
                        files_now,
                        hint=hint,
                        warnings=warns_now,
                    )
                    label = proceed_label_fn(len(files_now)) if proceed_label_fn else None
                    kb = build_batch_kb(tool_key, len(files_now), proceed_label=label)

                    if status_msg_id:
                        try:
                            await message.bot.edit_message_text(
                                text=text,
                                chat_id=message.chat.id,
                                message_id=status_msg_id,
                                reply_markup=kb,
                            )
                            return
                        except Exception:
                            pass

                    sent = await message.answer(text, reply_markup=kb)
                    await state.update_data(batch_status_msg_id=sent.message_id)
            except asyncio.CancelledError:
                return

        _USER_TIMERS[user_id] = asyncio.create_task(_flush_status())


async def pop_last_batch_file(
    call: Any,
    state: Any,
    *,
    tool_key: str,
    tool_title: str,
    proceed_label_fn: Optional[Callable[[int], str]] = None,
    hint: str = "",
) -> None:
    """Remove the last added file from the current staging batch."""
    data = await state.get_data()
    staged: List[Dict[str, Any]] = list(data.get("batch_files") or [])
    if not staged:
        await call.answer("Ro'yxat allaqachon bo'sh.")
        return
    removed = staged.pop()
    await state.update_data(batch_files=staged, batch_warnings=[])
    if not staged:
        await state.update_data(batch_job_id=None, batch_status_msg_id=None)
        await call.message.edit_text(
            f"🗑 <code>{html.escape(str(removed.get('orig_name') or removed.get('filename')))}</code> olib tashlandi.\n\n"
            f"📎 <b>{html.escape(tool_title)}</b> uchun yangi PDF fayl(lar) yuboring:",
            reply_markup=build_batch_kb(tool_key, 0),
        )
    else:
        text = format_batch_status_text(tool_title, staged, hint=hint)
        label = proceed_label_fn(len(staged)) if proceed_label_fn else None
        await call.message.edit_text(text, reply_markup=build_batch_kb(tool_key, len(staged), proceed_label=label))
    await call.answer("Oxirgi fayl olib tashlandi")


async def clear_batch_files(call: Any, state: Any, *, tool_key: str, tool_title: str) -> None:
    """Clear all staged files in the current tool session."""
    if call.from_user:
        cancel_user_timer(call.from_user.id)
    await state.update_data(
        batch_job_id=None,
        batch_files=[],
        batch_warnings=[],
        batch_status_msg_id=None,
    )
    await call.message.edit_text(
        f"🗑 Barcha yuklangan fayllar tozalandi.\n\n"
        f"📎 <b>{html.escape(tool_title)}</b> uchun yangi PDF fayl(lar) yuboring (1 ta, albom yoki ZIP):",
        reply_markup=build_batch_kb(tool_key, 0),
    )
    await call.answer("Tozalandi")
