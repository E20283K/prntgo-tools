"""Smart multi-file output delivery and 1-click next-step keyboards for Telegram Bot.

Delivery strategy:
- 1 file          -> single ``answer_document`` with caption & inline next-steps keyboard.
- 2..10 files     -> Telegram ``answer_media_group`` album (+ optional ZIP) followed by
                     a clean summary message carrying the next-steps + CDR keyboard.
- >10 files       -> immediate combined multi-page PDF + ZIP archive so chat is never
                     flooded, plus an on-demand ``send:all:<token>`` button that streams
                     all individual files in safe 10-item media-group batches.
- Proof PNGs      -> sent as ``InputMediaPhoto`` album ready to forward directly to the
                     client, followed by the vector A4 PDF + ZIP.
"""

from __future__ import annotations

import asyncio
import html
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from app.config import PUBLIC_URL
from app.jobs import get_job_output_file
from bot.handoff_store import make_callback, resolve_handoff, resolve_handoff_paths

MAX_TG_UPLOAD_BYTES = int(49.5 * 1024 * 1024)  # Safe margin under Telegram's 50 MB limit
MAX_MEDIA_GROUP = 10


class BotChatTarget:
    """Adapter exposing aiogram Message-style ``answer_*`` methods for a ``(bot, chat_id)`` pair."""

    def __init__(self, bot: Any, chat_id: int) -> None:
        self.bot = bot
        self.chat_id = int(chat_id)

    async def answer(self, text: str, **kwargs: Any) -> Any:
        return await self.bot.send_message(chat_id=self.chat_id, text=text, **kwargs)

    async def answer_document(self, document: Any, **kwargs: Any) -> Any:
        return await self.bot.send_document(chat_id=self.chat_id, document=document, **kwargs)

    async def answer_photo(self, photo: Any, **kwargs: Any) -> Any:
        return await self.bot.send_photo(chat_id=self.chat_id, photo=photo, **kwargs)

    async def answer_media_group(self, media: Any, **kwargs: Any) -> Any:
        return await self.bot.send_media_group(chat_id=self.chat_id, media=media, **kwargs)


@dataclass
class DeliveryPlan:
    mode: str  # "single" | "media_group" | "combined_and_zip" | "oversized_only"
    primary_files: List[Path] = field(default_factory=list)
    media_chunks: List[List[Path]] = field(default_factory=list)
    extra_zip: Optional[Path] = None
    show_send_all_button: bool = False
    total_individual: int = 0
    oversized_files: List[Path] = field(default_factory=list)


def chunk_paths(paths: Sequence[Path], size: int = MAX_MEDIA_GROUP) -> List[List[Path]]:
    step = max(1, int(size))
    items = list(paths)
    return [items[i : i + step] for i in range(0, len(items), step)]


def _is_sendable(p: Optional[Path]) -> bool:
    return bool(p is not None and p.is_file() and p.stat().st_size <= MAX_TG_UPLOAD_BYTES)


def plan_delivery(
    individual_files: Sequence[Path],
    *,
    combined_file: Optional[Path] = None,
    zip_file: Optional[Path] = None,
    max_album: int = MAX_MEDIA_GROUP,
) -> DeliveryPlan:
    """Compute the cleanest Telegram delivery plan for 1..N output files."""
    existing = [p for p in individual_files if p is not None and p.is_file()]
    sendable = [p for p in existing if p.stat().st_size <= MAX_TG_UPLOAD_BYTES]
    oversized = [p for p in existing if p.stat().st_size > MAX_TG_UPLOAD_BYTES]

    if not sendable:
        fallback: List[Path] = []
        if _is_sendable(combined_file) and combined_file is not None:
            fallback.append(combined_file)
        if _is_sendable(zip_file) and zip_file is not None and zip_file not in fallback:
            fallback.append(zip_file)
        if fallback:
            return DeliveryPlan(
                mode="single" if len(fallback) == 1 else "combined_and_zip",
                primary_files=fallback,
                total_individual=len(existing),
                oversized_files=oversized,
            )
        return DeliveryPlan(
            mode="oversized_only",
            total_individual=len(existing),
            oversized_files=oversized,
        )

    if len(sendable) == 1:
        return DeliveryPlan(
            mode="single",
            primary_files=[sendable[0]],
            total_individual=1,
            oversized_files=oversized,
        )

    if len(sendable) <= max_album:
        extra_zip = zip_file if _is_sendable(zip_file) else None
        return DeliveryPlan(
            mode="media_group",
            media_chunks=[sendable],
            extra_zip=extra_zip,
            show_send_all_button=False,
            total_individual=len(sendable),
            oversized_files=oversized,
        )

    # > max_album files: send combined PDF + ZIP immediately and offer on-demand individual dump
    primaries: List[Path] = []
    if _is_sendable(combined_file) and combined_file is not None:
        primaries.append(combined_file)
    if _is_sendable(zip_file) and zip_file is not None and zip_file not in primaries:
        primaries.append(zip_file)
    if not primaries:
        primaries = sendable[:1]

    return DeliveryPlan(
        mode="combined_and_zip",
        primary_files=primaries,
        media_chunks=chunk_paths(sendable, max_album),
        show_send_all_button=True,
        total_individual=len(sendable),
        oversized_files=oversized,
    )


def build_next_steps_kb(
    token: str,
    current_tool: str,
    *,
    show_send_all: bool = False,
    total_individual: int = 0,
    allow_cdr: bool = True,
    has_dieline: bool = False,
) -> Any:
    """Build compact 1-click next-step + CorelDRAW inline keyboard using short token callbacks."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    rows: List[List[Any]] = []

    if show_send_all and total_individual > 1:
        rows.append([
            InlineKeyboardButton(
                text=f"📤 Barcha alohida fayllarni yuborish ({total_individual} ta)",
                callback_data=make_callback("send", "all", token),
            )
        ])

    # Context-aware primary handoff buttons (never link a tool to itself)
    if current_tool == "bleed":
        varaq_lbl = "📄 Varaq Montaji (Dizayn + Pichoq) →" if has_dieline else "📄 Varaq Montaji →"
        rows.append([InlineKeyboardButton(text=varaq_lbl, callback_data=make_callback("go", "varaq", token))])
        rows.append([
            InlineKeyboardButton(text="📋 Tasdiqlash →", callback_data=make_callback("go", "proof", token)),
            InlineKeyboardButton(text="🔧 Krivoy →", callback_data=make_callback("go", "krivoy", token)),
        ])
    elif current_tool in ("ramka", "buklama", "sela", "vdp", "krivoy", "rang", "ai", "extractor"):
        # First row: Imposition targets
        rows.append([
            InlineKeyboardButton(text="⚙️ Val Montaji →", callback_data=make_callback("go", "val", token)),
            InlineKeyboardButton(text="📄 Varaq Montaji →", callback_data=make_callback("go", "varaq", token)),
        ])
        # Second row: Prepress / Client Proof siblings
        siblings: List[Any] = []
        if current_tool != "proof":
            siblings.append(
                InlineKeyboardButton(text="📋 Tasdiqlash →", callback_data=make_callback("go", "proof", token))
            )
        if current_tool != "krivoy":
            siblings.append(
                InlineKeyboardButton(text="🔧 Krivoy →", callback_data=make_callback("go", "krivoy", token))
            )
        if siblings:
            rows.append(siblings)

        more: List[Any] = []
        if current_tool in ("ramka", "krivoy", "vdp", "ai", "extractor"):
            more.append(InlineKeyboardButton(text="📖 Buklama →", callback_data=make_callback("go", "buklama", token)))
        if current_tool in ("krivoy", "vdp", "ai", "extractor"):
            more.append(InlineKeyboardButton(text="📐 Ramka →", callback_data=make_callback("go", "ramka", token)))
        if current_tool in ("ramka", "krivoy", "rang", "vdp", "ai", "extractor"):
            more.append(InlineKeyboardButton(text="✂️ Bleed →", callback_data=make_callback("go", "bleed", token)))
        if current_tool in ("ramka", "buklama", "krivoy", "vdp", "ai", "extractor"):
            more.append(InlineKeyboardButton(text="🎨 Rang →", callback_data=make_callback("go", "rang", token)))
        for i in range(0, len(more), 2):
            rows.append(more[i : i + 2])
    elif current_tool in ("val", "varaq"):
        # Final imposition outputs — offer Tasdiqlash if helpful
        rows.append([
            InlineKeyboardButton(text="📋 Tasdiqlash Blankasi →", callback_data=make_callback("go", "proof", token))
        ])

    if allow_cdr:
        rows.append([
            InlineKeyboardButton(text="🟢 CorelDRAW (.cdr v18)", callback_data=make_callback("cdr_t", token, "18", "0")),
            InlineKeyboardButton(text="CDR (So'rash)", callback_data=make_callback("cdr_t", token, "18", "1")),
        ])

    rows.append([InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_job_outputs(
    target_msg: Any,
    *,
    caption: str,
    individual_paths: Sequence[Path],
    token: str,
    current_tool: str,
    combined_path: Optional[Path] = None,
    zip_path: Optional[Path] = None,
    allow_cdr: bool = True,
    has_dieline: bool = False,
) -> None:
    """Deliver 1..N output files cleanly using Telegram single/album/ZIP rules + next-steps kb."""
    from aiogram.types import FSInputFile, InputMediaDocument

    plan = plan_delivery(
        individual_paths,
        combined_file=combined_path,
        zip_file=zip_path,
    )
    kb = build_next_steps_kb(
        token,
        current_tool,
        show_send_all=plan.show_send_all_button,
        total_individual=plan.total_individual,
        allow_cdr=allow_cdr,
        has_dieline=has_dieline,
    )

    oversized_note = ""
    if plan.oversized_files:
        names = ", ".join(p.name for p in plan.oversized_files[:3])
        web_hint = f"\n🌐 Web orqali yuklab oling: {PUBLIC_URL}" if PUBLIC_URL else ""
        oversized_note = (
            f"\n\n⚠️ {len(plan.oversized_files)} ta fayl Telegram 50 MB limitidan katta: "
            f"<code>{html.escape(names)}</code>{web_hint}"
        )

    full_caption = (caption + oversized_note)[:1020]

    if plan.mode == "oversized_only":
        await target_msg.answer(full_caption, reply_markup=kb)
        return

    if plan.mode == "single":
        fp = plan.primary_files[0]
        await target_msg.answer_document(
            FSInputFile(str(fp)),
            caption=full_caption,
            reply_markup=kb,
        )
        return

    if plan.mode == "media_group":
        for chunk in plan.media_chunks:
            media = [InputMediaDocument(media=FSInputFile(str(p))) for p in chunk]
            await target_msg.answer_media_group(media=media)
        if plan.extra_zip:
            await target_msg.answer_document(
                FSInputFile(str(plan.extra_zip)),
                caption=full_caption,
                reply_markup=kb,
            )
        else:
            await target_msg.answer(full_caption, reply_markup=kb)
        return

    # combined_and_zip (>10 files)
    if len(plan.primary_files) == 1:
        await target_msg.answer_document(
            FSInputFile(str(plan.primary_files[0])),
            caption=full_caption,
            reply_markup=kb,
        )
    else:
        media = [InputMediaDocument(media=FSInputFile(str(p))) for p in plan.primary_files]
        await target_msg.answer_media_group(media=media)
        await target_msg.answer(full_caption, reply_markup=kb)


async def send_all_individual_by_token(call: Any, token: str) -> None:
    """Handle ``send:all:<token>`` — stream all individual files in safe <=10 media groups."""
    from aiogram.types import FSInputFile, InputMediaDocument

    payload = resolve_handoff(token)
    if not payload:
        await call.answer("Fayllar muddati tugagan (TTL).", show_alert=True)
        return

    paths = [p for p in resolve_handoff_paths(payload) if _is_sendable(p)]
    if not paths:
        await call.answer("Yuborish uchun mos fayl topilmadi.", show_alert=True)
        return

    await call.answer(f"{len(paths)} ta fayl yuborilmoqda...")
    chunks = chunk_paths(paths, MAX_MEDIA_GROUP)
    for idx, chunk in enumerate(chunks):
        if len(chunk) == 1:
            await call.message.answer_document(FSInputFile(str(chunk[0])))
        else:
            media = [InputMediaDocument(media=FSInputFile(str(p))) for p in chunk]
            await call.message.answer_media_group(media=media)
        if idx + 1 < len(chunks):
            await asyncio.sleep(0.5)


async def send_proof_outputs(
    target_msg: Any,
    *,
    job_id: str,
    png_filenames: Sequence[str],
    pdf_filename: str,
    zip_filename: Optional[str],
    caption: str,
    token: str,
) -> None:
    """Send Client Proof PNGs as forward-ready photo album + vector A4 PDF + optional ZIP."""
    from aiogram.types import FSInputFile, InputMediaPhoto

    png_paths: List[Path] = []
    for fn in png_filenames:
        try:
            p = get_job_output_file(job_id, fn)
            if p.is_file() and p.stat().st_size <= 9.5 * 1024 * 1024:  # Telegram photo limit 10 MB
                png_paths.append(p)
        except FileNotFoundError:
            pass

    if len(png_paths) == 1:
        await target_msg.answer_photo(
            FSInputFile(str(png_paths[0])),
            caption="📋 <b>Mijozga yuborish (Forward) uchun tayyor Tasdiqlash Blankasi (200 DPI)</b>",
        )
    elif len(png_paths) > 1:
        for chunk in chunk_paths(png_paths, MAX_MEDIA_GROUP):
            media = [
                InputMediaPhoto(
                    media=FSInputFile(str(p)),
                    caption=(
                        "📋 <b>Mijozga yuborish (Forward) uchun Tasdiqlash Blankalari (200 DPI)</b>"
                        if i == 0
                        else None
                    ),
                )
                for i, p in enumerate(chunk)
            ]
            await target_msg.answer_media_group(media=media)

    pdf_path = get_job_output_file(job_id, pdf_filename)
    zip_path = get_job_output_file(job_id, zip_filename) if zip_filename else None
    kb = build_next_steps_kb(token, "proof", allow_cdr=False)

    if zip_path and _is_sendable(zip_path):
        await target_msg.answer_document(FSInputFile(str(pdf_path)))
        await target_msg.answer_document(
            FSInputFile(str(zip_path)),
            caption=caption[:1020],
            reply_markup=kb,
        )
    else:
        await target_msg.answer_document(
            FSInputFile(str(pdf_path)),
            caption=caption[:1020],
            reply_markup=kb,
        )
