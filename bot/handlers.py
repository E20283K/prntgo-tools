"""User-friendly Uzbek Telegram Bot handlers for all 3 PrintHub tools."""

from __future__ import annotations

import asyncio
import html
import io
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Awaitable, Dict

from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    TelegramObject,
    WebAppInfo,
)

from app.config import PUBLIC_URL, get_allowed_telegram_ids
from app.corel_converter import build_cdr_bundle_zip
from app.jobs import get_job_output_file
from app.services import claude_design_service, label_imp_service, print_imp_service, sela_service
from app.telegram_bridge import consume_link_token, remove_recipient, upsert_recipient
from bot.delivery import build_next_steps_kb, send_job_outputs
from bot.file_collector import cancel_user_timer, collect_document_into_batch
from bot.handoff_store import register_handoff, resolve_handoff
from bot.handlers_prepress import (
    start_bleed,
    start_buklama,
    start_krivoy,
    start_proof,
    start_ramka,
    start_rang,
    start_vdp,
)
from bot.prepress_parsers import parse_excluded_indices

router = Router()


# ---------------------------------------------------------------------------
# Access Control Middleware (ALLOWED_TELEGRAM_IDS)
# ---------------------------------------------------------------------------
def _user_display_name(user: Any) -> str:
    if not user:
        return "Foydalanuvchi"
    full = getattr(user, "full_name", None)
    if full:
        return str(full).strip()
    parts = [getattr(user, "first_name", "") or "", getattr(user, "last_name", "") or ""]
    joined = " ".join(p.strip() for p in parts if p and p.strip())
    return joined or getattr(user, "username", None) or f"ID {getattr(user, 'id', '')}"


def _record_private_recipient(event: TelegramObject, user: Any) -> None:
    chat = None
    if isinstance(event, Message):
        chat = event.chat
    elif isinstance(event, CallbackQuery) and event.message:
        chat = event.message.chat
    if not chat or getattr(chat, "type", "") != "private":
        return
    try:
        upsert_recipient(
            chat.id,
            name=_user_display_name(user),
            username=getattr(user, "username", "") or "",
            chat_type="private",
        )
    except Exception:
        pass


class WhitelistMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        allowed = get_allowed_telegram_ids()
        user = data.get("event_from_user")
        if not allowed or (user and user.id in allowed):
            if user:
                _record_private_recipient(event, user)
            return await handler(event, data)

        uid = user.id if user else "noma'lum"
        msg_text = (
            f"⛔ Sizda ushbu botdan foydalanish ruxsati yo'q.\n"
            f"Admin ruxsat berishi uchun ID raqamingiz: <code>{uid}</code>"
        )
        if isinstance(event, Message):
            await event.answer(msg_text)
        elif isinstance(event, CallbackQuery):
            await event.answer("Ruxsat yo'q", show_alert=True)
        return None


# ---------------------------------------------------------------------------
# FSM States
# ---------------------------------------------------------------------------
class SelaStates(StatesGroup):
    waiting_mode = State()
    waiting_artikul = State()
    waiting_colour = State()
    waiting_size = State()
    waiting_barcode = State()
    waiting_qty = State()
    waiting_csv = State()


class LabelImpStates(StatesGroup):
    waiting_pdf = State()
    confirm_run = State()
    waiting_custom_gear = State()
    waiting_exclude = State()


class PrintImpStates(StatesGroup):
    waiting_front_pdf = State()
    waiting_dieline_pdf = State()
    waiting_preset = State()
    waiting_qty = State()


class AiDesignStates(StatesGroup):
    waiting_size = State()
    waiting_prompt = State()
    running = State()


# Per-user coordination for multi-message / forwarded-photo AI design inputs
_AI_USER_LOCKS: Dict[int, asyncio.Lock] = {}
_AI_PENDING_TIMERS: Dict[int, asyncio.Task[Any]] = {}
_AI_STAGING_ROOT = Path(tempfile.gettempdir()) / "printhub_tg_ai"

_ATTACHMENT_HINT_RE = re.compile(
    r"\b("
    r"rasm\w*|surat\w*|foto\w*|skrinshot\w*|screenshot\w*|"
    r"fayl\w*|file\w*|namuna\w*|shablon\w*|template\w*|"
    r"image\w*|photo\w*|picture\w*|pic\w*|"
    r"shu\s+etiketka\w*|bu\s+etiketka\w*|ushbu\s+etiketka\w*|"
    r"shu\s+dizayn\w*|bu\s+dizayn\w*|ushbu\s+dizayn\w*|"
    r"vektor\s+qilib\s+chiz\w*|vektorlashtir\w*|qayta\s+chiz\w*"
    r")\b",
    re.IGNORECASE,
)


def _get_ai_lock(user_id: int) -> asyncio.Lock:
    lock = _AI_USER_LOCKS.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _AI_USER_LOCKS[user_id] = lock
    return lock


def _cancel_ai_timer(user_id: int) -> None:
    task = _AI_PENDING_TIMERS.pop(user_id, None)
    if task and not task.done():
        task.cancel()


def _cleanup_ai_staging(user_id: int) -> None:
    _cancel_ai_timer(user_id)
    user_dir = _AI_STAGING_ROOT / str(user_id)
    if user_dir.exists():
        shutil.rmtree(user_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Keyboards
# ---------------------------------------------------------------------------
def main_menu_kb() -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="📋 Tasdiqlash Blankasi", callback_data="menu:proof"),
            InlineKeyboardButton(text="🔧 PDF Krivoy & Audit", callback_data="menu:krivoy"),
        ],
        [
            InlineKeyboardButton(text="📐 Ramka (+Tikish)", callback_data="menu:ramka"),
            InlineKeyboardButton(text="📖 Buklama Etiketka", callback_data="menu:buklama"),
        ],
        [
            InlineKeyboardButton(text="✂️ Bleed & Pichoq", callback_data="menu:bleed"),
            InlineKeyboardButton(text="🎨 Rang Auditi", callback_data="menu:rang"),
        ],
        [
            InlineKeyboardButton(text="📊 Razmer (VDP)", callback_data="menu:vdp"),
            InlineKeyboardButton(text="🏷️ Sela Etiketka", callback_data="menu:sela"),
        ],
        [
            InlineKeyboardButton(text="⚙️ Val Montaji", callback_data="menu:label_imp"),
            InlineKeyboardButton(text="📄 Varaq Montaji", callback_data="menu:print_imp"),
        ],
        [InlineKeyboardButton(text="✨ AI Dizayn (Claude + VectorCraft)", callback_data="menu:ai_design")],
    ]
    if PUBLIC_URL.startswith("https://"):
        rows.append([InlineKeyboardButton(text="🌐 Web Ilovani Ochish", web_app=WebAppInfo(url=PUBLIC_URL))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")]]
    )


def cdr_result_kb(job_id: str) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text="🟢 CorelDRAW (.cdr v18 / X8) Paket",
                callback_data=f"cdr:{job_id}:18:0",
            )
        ],
        [
            InlineKeyboardButton(text="CDR v17 (X7)", callback_data=f"cdr:{job_id}:17:0"),
            InlineKeyboardButton(text="CDR v15 (X5)", callback_data=f"cdr:{job_id}:15:0"),
            InlineKeyboardButton(text="CDR (So'rash)", callback_data=f"cdr:{job_id}:18:1"),
        ],
        [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ---------------------------------------------------------------------------
# Start, Home & Slash Commands (registered BEFORE FSM state handlers so
# typing any /command immediately switches tools from any state)
# ---------------------------------------------------------------------------
async def _reply_or_edit(
    event: Message | CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    if isinstance(event, CallbackQuery):
        await event.message.edit_text(text, reply_markup=reply_markup)
        await event.answer()
    else:
        await event.answer(text, reply_markup=reply_markup)


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
        cancel_user_timer(message.from_user.id)
    await state.clear()

    # Handle 1-click Web -> Bot deep-link: /start link_<token>
    raw_text = (message.text or "").strip()
    parts = raw_text.split(maxsplit=1)
    start_arg = parts[1].strip() if len(parts) > 1 else ""
    if start_arg.startswith("link_"):
        token = start_arg[len("link_") :].strip()
        rec = consume_link_token(
            token,
            chat_id=message.chat.id,
            name=(
                message.chat.title
                if message.chat.type in ("group", "supergroup") and message.chat.title
                else _user_display_name(message.from_user)
            ),
            username=(
                getattr(message.chat, "username", "")
                if message.chat.type in ("group", "supergroup")
                else getattr(message.from_user, "username", "")
            )
            or "",
            chat_type=message.chat.type,
            linked_by=message.from_user.id if message.from_user else None,
        )
        if rec:
            await message.answer(
                f"✅ <b>Telegram hisobingiz PrintGoo Web ilovasiga ulandi!</b>\n"
                f"👤 Profil: <b>{html.escape(str(rec['name']))}</b>\n\n"
                f"Endi kompyuterda berilgan topshiriqlar natijasi to'g'ridan-to'g'ri shu botga keladi.",
                reply_markup=main_menu_kb(),
            )
            return
        await message.answer(
            "ℹ️ Ulash kodi muddati tugagan, lekin profilingiz avtomatik ro'yxatga olindi. "
            "Web ilovada sahifani yangilab o'z ismingizni tanlashingiz mumkin.",
            reply_markup=main_menu_kb(),
        )
        return

    await message.answer(
        "👋 <b>PrintGoo Poligrafiya Botiga xush kelibsiz!</b>\n\n"
        "📎 Barcha bo'limlar <b>bir nechta PDF (albom, ketma-ket forward yoki ZIP)</b> yuklashni qo'llab-quvvatlaydi.\n\n"
        "Kerakli bo'limni tanlang yoki <code>/</code> buyrug'ini yuboring:\n"
        "• /proof — <b>Tasdiqlash Blankasi</b> (200 DPI PNG + A4 PDF)\n"
        "• /krivoy — <b>PDF Ustasi</b> (Krivoy, K100, Audit, Birlashtirish/Ajratish)\n"
        "• /ramka — <b>Ramka O'lchami</b> (tikish joyi qo'shish)\n"
        "• /buklama — <b>Buklama Etiketka</b> (Center-Fold / Loop-Fold)\n"
        "• /bleed — <b>Bleed & Pichoq</b> (Avto-Bleed, CutContour, Dieline)\n"
        "• /rang — <b>Rang Ustasi</b> (ranglar soni auditi va plyonkalar)\n"
        "• /vdp — <b>Razmer & Shtrixkod</b> (<code>{{TAG}}</code> + Excel/CSV)\n"
        "• /sela — <b>Sela Etiketka</b> | /val — <b>Val Montaji</b> | /varaq — <b>Varaq Montaji</b>\n"
        "• /ai — <b>AI Dizayn</b> (Claude + VectorCraft)\n"
        "• /cancel — joriy amalni bekor qilish",
        reply_markup=main_menu_kb(),
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
        cancel_user_timer(message.from_user.id)
    await state.clear()
    await message.answer(
        "❌ Joriy amal bekor qilindi. Kerakli bo'limni tanlang:",
        reply_markup=main_menu_kb(),
    )


@router.message(Command("link_group"))
async def cmd_link_group(message: Message) -> None:
    if message.chat.type not in ("group", "supergroup"):
        await message.answer(
            "👥 Ishchi guruhni ulash uchun botni o'sha Telegram guruhga qo'shing va guruh ichida "
            "<code>/link_group</code> buyrug'ini yuboring."
        )
        return
    title = (message.chat.title or f"Guruh {message.chat.id}").strip()
    upsert_recipient(
        message.chat.id,
        name=title,
        username=getattr(message.chat, "username", "") or "",
        chat_type=message.chat.type,
        linked_by=message.from_user.id if message.from_user else None,
        force=True,
    )
    await message.answer(
        f"✅ <b>{html.escape(title)}</b> guruhi PrintGoo Web qabul qiluvchilar ro'yxatiga qo'shildi!\n"
        f"Endi kompyuterdan tayyor natijalarni to'g'ridan-to'g'ri shu guruhga yuborish mumkin.\n"
        f"<i>(Uzish uchun: /unlink_group)</i>"
    )


@router.message(Command("unlink_group"))
async def cmd_unlink_group(message: Message) -> None:
    if message.chat.type not in ("group", "supergroup"):
        await message.answer("Bu buyruq faqat guruh ichida ishlaydi.")
        return
    removed = remove_recipient(message.chat.id)
    if removed:
        await message.answer("✅ Ushbu guruh Web qabul qiluvchilar ro'yxatidan olib tashlandi.")
    else:
        await message.answer("ℹ️ Ushbu guruh ro'yxatda topilmadi.")


@router.message(Command("proof", "blank"))
async def cmd_nav_proof(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
    await start_proof(message, state)


@router.message(Command("krivoy", "fix", "pdf"))
async def cmd_nav_krivoy(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
    await start_krivoy(message, state)


@router.message(Command("ramka", "resize"))
async def cmd_nav_ramka(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
    await start_ramka(message, state)


@router.message(Command("buklama", "fold"))
async def cmd_nav_buklama(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
    await start_buklama(message, state)


@router.message(Command("bleed", "pichoq"))
async def cmd_nav_bleed(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
    await start_bleed(message, state)


@router.message(Command("rang", "color"))
async def cmd_nav_rang(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
    await start_rang(message, state)


@router.message(Command("vdp", "razmer"))
async def cmd_nav_vdp(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
    await start_vdp(message, state)


@router.message(Command("sela"))
async def cmd_sela(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
    await _start_sela(message, state)


@router.message(Command("val", "label"))
async def cmd_label_imp(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
    await _start_label_imp(message, state)


@router.message(Command("varaq", "print"))
async def cmd_print_imp(message: Message, state: FSMContext) -> None:
    if message.from_user:
        _cleanup_ai_staging(message.from_user.id)
    await _start_print_imp(message, state)


@router.message(Command("ai"))
async def cmd_ai_design(message: Message, state: FSMContext) -> None:
    await _start_ai_design(message, state)


@router.callback_query(F.data == "menu:home")
async def cb_home(call: CallbackQuery, state: FSMContext) -> None:
    if call.from_user:
        _cleanup_ai_staging(call.from_user.id)
        cancel_user_timer(call.from_user.id)
    await state.clear()
    try:
        await call.message.edit_text(
            "🏠 <b>Bosh menyu</b> — kerakli asbobni tanlang:",
            reply_markup=main_menu_kb(),
        )
    except Exception:
        await call.message.answer(
            "🏠 <b>Bosh menyu</b> — kerakli asbobni tanlang:",
            reply_markup=main_menu_kb(),
        )
    await call.answer()


# ---------------------------------------------------------------------------
# 1. SELA GENERATOR FLOW
# ---------------------------------------------------------------------------
async def _start_sela(event: Message | CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    templates = sela_service.list_templates()
    if not templates:
        await _reply_or_edit(
            event,
            "⚠️ Serverda hali Sela shabloni (.pdf/.svg) yuklanmagan.\n"
            "Iltimos, avval Web sayt orqali Sela shablonini bir marta yuklab qo'ying.",
            reply_markup=cancel_kb(),
        )
        return

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✍️ Qo'lda kiritish (1 ta etiketka)", callback_data="sela:manual")],
            [InlineKeyboardButton(text="📊 CSV fayl yuborish", callback_data="sela:csv")],
            [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
        ]
    )
    await state.set_state(SelaStates.waiting_mode)
    await _reply_or_edit(
        event,
        f"🏷️ <b>Sela Etiketka Generatori</b>\n"
        f"Faol shablon: <code>{templates[0]['name']}</code>\n\n"
        f"Ma'lumotni qanday kiritasiz?",
        reply_markup=kb,
    )


@router.callback_query(F.data == "menu:sela")
async def cb_sela_start(call: CallbackQuery, state: FSMContext) -> None:
    await _start_sela(call, state)


@router.callback_query(F.data == "sela:manual")
async def cb_sela_manual(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(SelaStates.waiting_artikul)
    await call.message.edit_text(
        "1/5 — <b>Artikul</b>ni kiriting (masalan: <code>SI7804050205</code>):",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@router.message(SelaStates.waiting_artikul)
async def sela_got_artikul(message: Message, state: FSMContext) -> None:
    await state.update_data(artikul=message.text.strip())
    await state.set_state(SelaStates.waiting_colour)
    await message.answer("2/5 — <b>Rang (Colour)</b> kodini kiriting (masalan: <code>33</code>):", reply_markup=cancel_kb())


@router.message(SelaStates.waiting_colour)
async def sela_got_colour(message: Message, state: FSMContext) -> None:
    await state.update_data(colour=message.text.strip())
    await state.set_state(SelaStates.waiting_size)
    await message.answer("3/5 — <b>O'lcham (Size)</b>ni kiriting (masalan: <code>104/ 4-5 YEARS</code>):", reply_markup=cancel_kb())


@router.message(SelaStates.waiting_size)
async def sela_got_size(message: Message, state: FSMContext) -> None:
    await state.update_data(size=message.text.strip())
    await state.set_state(SelaStates.waiting_barcode)
    await message.answer("4/5 — <b>EAN-13 barkod</b>ni kiriting (12 yoki 13 raqam):", reply_markup=cancel_kb())


@router.message(SelaStates.waiting_barcode)
async def sela_got_barcode(message: Message, state: FSMContext) -> None:
    await state.update_data(barcode=message.text.strip())
    await state.set_state(SelaStates.waiting_qty)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="26 dona (1 ta A4)", callback_data="sela_qty:26"),
                InlineKeyboardButton(text="52 dona (2 ta A4)", callback_data="sela_qty:52"),
            ],
            [InlineKeyboardButton(text="🏠 Bekor qilish", callback_data="menu:home")],
        ]
    )
    await message.answer("5/5 — <b>Nechta dona</b> kerak? (Raqam yozing yoki tugmani bosing):", reply_markup=kb)


async def _finish_sela_manual(target_msg: Message, state: FSMContext, qty: int) -> None:
    data = await state.get_data()
    wait_msg = await target_msg.answer("⏳ A4 PDF yaratilmoqda...")
    try:
        res = await asyncio.to_thread(
            sela_service.generate_sela_job,
            items_payload=[
                {
                    "artikul": data["artikul"],
                    "colour": data["colour"],
                    "size": data["size"],
                    "barcode": data["barcode"],
                    "qty": qty,
                }
            ],
        )
        pdf_path = get_job_output_file(res["job_id"], res["output_file"])
        token = register_handoff(
            res["job_id"],
            [res["output_file"]],
            source_tool="sela",
            label="Sela Etiketka",
        )
        kb = build_next_steps_kb(token, "sela")
        await wait_msg.delete()
        await target_msg.answer_document(
            FSInputFile(str(pdf_path)),
            caption=(
                f"✅ <b>Sela A4 PDF tayyor!</b>\n"
                f"• Jami stiker: {res['total_labels']} dona\n"
                f"• Sahifalar: {res['page_count']} ta A4\n\n"
                f"👇 1 tugma bilan <b>Val Montaji</b> yoki <b>Tasdiqlash Blankasi</b>ga o'tkazishingiz mumkin:"
            ),
            reply_markup=kb,
        )
        await state.clear()
    except Exception as e:
        await wait_msg.edit_text(f"❌ Xatolik: {e}", reply_markup=cancel_kb())


@router.callback_query(F.data.startswith("sela_qty:"))
async def cb_sela_qty(call: CallbackQuery, state: FSMContext) -> None:
    qty = int(call.data.split(":")[1])
    await call.answer()
    await _finish_sela_manual(call.message, state, qty)


@router.message(SelaStates.waiting_qty)
async def sela_got_qty(message: Message, state: FSMContext) -> None:
    if not message.text.strip().isdigit():
        await message.answer("Iltimos, musbat son kiriting (masalan: 26):")
        return
    await _finish_sela_manual(message, state, int(message.text.strip()))


@router.callback_query(F.data == "sela:csv")
async def cb_sela_csv(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(SelaStates.waiting_csv)
    await call.message.edit_text(
        "📊 <b>CSV faylni yuboring</b>\n"
        "Ustunlar: <code>artikul,colour,size,barcode,qty</code>",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@router.message(SelaStates.waiting_csv, F.document)
async def sela_got_csv(message: Message, state: FSMContext) -> None:
    doc = message.document
    if not (doc.file_name or "").lower().endswith(".csv"):
        await message.answer("Iltimos, .csv formatidagi fayl yuboring.")
        return
    wait_msg = await message.answer("⏳ CSV o'qilmoqda va A4 PDF yaratilmoqda...")
    try:
        buf = io.BytesIO()
        await message.bot.download(doc, destination=buf)
        res = await asyncio.to_thread(
            sela_service.generate_sela_job,
            csv_bytes=buf.getvalue(),
            csv_filename=doc.file_name,
        )
        pdf_path = get_job_output_file(res["job_id"], res["output_file"])
        token = register_handoff(
            res["job_id"],
            [res["output_file"]],
            source_tool="sela",
            label="Sela CSV",
        )
        kb = build_next_steps_kb(token, "sela")
        await wait_msg.delete()
        await message.answer_document(
            FSInputFile(str(pdf_path)),
            caption=f"✅ <b>CSV asosida A4 PDF tayyor!</b>\nJami: {res['total_labels']} ta stiker ({res['page_count']} sahifa).",
            reply_markup=kb,
        )
        await state.clear()
    except Exception as e:
        await wait_msg.edit_text(f"❌ Xatolik: {e}", reply_markup=cancel_kb())


# ---------------------------------------------------------------------------
# SELA -> LABEL IMPOSITION HANDOFF
# ---------------------------------------------------------------------------
@router.callback_query(F.data.startswith("handoff:"))
async def cb_handoff_to_label_imp(call: CallbackQuery, state: FSMContext) -> None:
    _, job_id, filename = call.data.split(":", 2)
    await call.answer("Valga joylashtirish boshlandi...")
    wait_msg = await call.message.answer("⏳ Stikerlar ajratilib, avtomatik valga joylashtirilmoqda...")
    try:
        res = await asyncio.to_thread(
            label_imp_service.run_label_imposition_job,
            from_job_id=job_id,
            from_filename=filename,
            combine_same_gear=True,
        )
        await _send_label_imp_result(call.message, wait_msg, res)
    except Exception as e:
        await wait_msg.edit_text(f"❌ Xatolik: {e}", reply_markup=cancel_kb())


# ---------------------------------------------------------------------------
# 2. LABEL IMPOSITION FLOW (MULTI-FILE + STICKER EXCLUSION)
# ---------------------------------------------------------------------------
async def _start_label_imp(event: Message | CallbackQuery, state: FSMContext) -> None:
    if event.from_user:
        cancel_user_timer(event.from_user.id)
    await state.clear()
    await state.set_state(LabelImpStates.waiting_pdf)
    await _reply_or_edit(
        event,
        "⚙️ <b>Stiker Val Montaji (Flexo / Gear)</b>\n\n"
        "📎 1 ta yoki bir nechta stiker PDF faylini yuboring "
        "(albom, ketma-ket forward, ko'p betli PDF, Sela A4 yoki ZIP arxiv).",
        reply_markup=cancel_kb(),
    )


def _format_label_imp_confirm(
    title: str,
    designs: list[Dict[str, Any]],
    excluded_indices: list[int],
) -> tuple[str, InlineKeyboardMarkup]:
    excl_set = set(excluded_indices)
    active_count = len(designs) - len(excl_set)
    lines = [
        f"⚙️ <b>{html.escape(title)}</b> — {active_count} / {len(designs)} ta stiker tanlangan:"
    ]
    for idx, d in enumerate(designs[:12]):
        num = idx + 1
        mark = "❌" if idx in excl_set else "✅"
        name = html.escape(str(d.get("display_name") or f"#{num}"))
        lines.append(
            f"{mark} <b>{num}.</b> {name} — {d['width_mm']}×{d['length_mm']} mm → "
            f"<b>{d['recommended_gear']} val</b> ({d['recommended_copies']}x)"
        )
    if len(designs) > 12:
        lines.append(f"<i>... va yana {len(designs) - 12} ta stiker</i>")
    if excl_set:
        removed_nums = ", ".join(str(i + 1) for i in sorted(excl_set))
        lines.append(f"\n🗑 Olib tashlanganlar: <code>{removed_nums}</code>")

    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"✅ Avtomatik joylashtirish ({active_count} ta)",
                callback_data="limp:auto",
            )
        ],
        [InlineKeyboardButton(text="🔧 Val raqamini qo'lda kiritish", callback_data="limp:custom")],
    ]
    if len(designs) > 1:
        excl_row = [InlineKeyboardButton(text="🗑 Stiker olib tashlash", callback_data="limp:exclude")]
        if excl_set:
            excl_row.append(InlineKeyboardButton(text="♻️ Tiklash", callback_data="limp:restore"))
        rows.append(excl_row)
    rows.append([InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


async def enter_label_imp_from_files(
    target_msg: Message,
    state: FSMContext,
    job_id: str,
    filenames: list[str],
) -> None:
    wait_msg = await target_msg.answer("🔍 PDF stikerlar tahlil qilinmoqda...")
    try:
        info = await asyncio.to_thread(
            label_imp_service.inspect_pdf_sources,
            from_job_id=job_id,
            from_filenames=filenames,
        )
        designs = info["designs"]
        title = f"{len(filenames)} ta PDF" if len(filenames) > 1 else filenames[0]
        await state.update_data(
            src_job_id=job_id,
            src_filenames=filenames,
            src_title=title,
            limp_designs=designs,
            limp_excluded=[],
        )
        await state.set_state(LabelImpStates.confirm_run)
        text, kb = _format_label_imp_confirm(title, designs, [])
        await wait_msg.edit_text(text, reply_markup=kb)
    except Exception as e:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(e))}", reply_markup=cancel_kb())


@router.callback_query(F.data == "menu:label_imp")
async def cb_label_imp_start(call: CallbackQuery, state: FSMContext) -> None:
    await _start_label_imp(call, state)


@router.message(LabelImpStates.waiting_pdf, F.document)
async def label_imp_got_pdf(message: Message, state: FSMContext) -> None:
    await collect_document_into_batch(
        message,
        state,
        tool_key="val",
        tool_title="Stiker Val Montaji",
    )


async def _send_label_imp_result(target_msg: Message, wait_msg: Message, res: Dict[str, Any]) -> None:
    lines = ["✅ <b>Val Montaji tayyor!</b>"]
    for d in res["designs"][:6]:
        lines.append(
            f"• {html.escape(str(d['design_name']))}: <b>{d['gear']} val</b> ({d['copies']}x) | "
            f"Film: {d['film_length_mm']} mm | Ranglar: {', '.join(d['colors'])}"
        )
    if len(res["designs"]) > 6:
        lines.append(f"... jami {len(res['designs'])} ta dizayn")

    job_id = res["job_id"]
    out_names = [f["filename"] for f in res["output_files"]]
    indiv_paths = [get_job_output_file(job_id, fn) for fn in out_names]
    zip_path = get_job_output_file(job_id, res["zip_file"]) if res.get("zip_file") else None
    token = register_handoff(
        job_id,
        out_names,
        zip_file=res.get("zip_file"),
        source_tool="val",
        label="Val Montaji",
    )

    await wait_msg.delete()
    await send_job_outputs(
        target_msg,
        caption="\n".join(lines),
        individual_paths=indiv_paths,
        zip_path=zip_path,
        token=token,
        current_tool="val",
        allow_cdr=True,
    )


def _active_selected_indices(data: Dict[str, Any]) -> list[int] | None:
    designs = data.get("limp_designs") or []
    excluded = set(data.get("limp_excluded") or [])
    if not excluded:
        return None
    kept = [i for i in range(len(designs)) if i not in excluded]
    if not kept:
        raise ValueError("Montaj uchun kamida bitta stiker qoldiring.")
    return kept


@router.callback_query(LabelImpStates.confirm_run, F.data == "limp:exclude")
async def cb_limp_exclude(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(LabelImpStates.waiting_exclude)
    await call.message.answer(
        "🗑 Olib tashlamoqchi bo'lgan stikerlar tartib raqamlarini yozing (masalan: <code>2 5</code> yoki <code>-3 -7</code>):",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@router.message(LabelImpStates.waiting_exclude)
async def limp_got_exclude(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    designs = data.get("limp_designs") or []
    new_excl = parse_excluded_indices(message.text or "", len(designs))
    if not new_excl:
        await message.answer(f"Iltimos, 1 dan {len(designs)} gacha tartib raqam(lar) yozing (masalan: <code>2 4</code>):")
        return
    merged = sorted(set(data.get("limp_excluded") or []) | set(new_excl))
    if len(merged) >= len(designs):
        await message.answer("⚠️ Barcha stikerlarni olib tashlab bo'lmaydi — kamida 1 tasi qolishi kerak.")
        return
    await state.update_data(limp_excluded=merged)
    await state.set_state(LabelImpStates.confirm_run)
    text, kb = _format_label_imp_confirm(data.get("src_title", "PDF"), designs, merged)
    await message.answer(text, reply_markup=kb)


@router.callback_query(LabelImpStates.confirm_run, F.data == "limp:restore")
async def cb_limp_restore(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    designs = data.get("limp_designs") or []
    await state.update_data(limp_excluded=[])
    text, kb = _format_label_imp_confirm(data.get("src_title", "PDF"), designs, [])
    await call.message.edit_text(text, reply_markup=kb)
    await call.answer("Barcha stikerlar tiklandi")


@router.callback_query(LabelImpStates.confirm_run, F.data == "limp:auto")
async def cb_limp_auto(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    await call.answer()
    wait_msg = await call.message.edit_text("⏳ Valga joylashtirilmoqda...")
    try:
        sel = _active_selected_indices(data)
        res = await asyncio.to_thread(
            label_imp_service.run_label_imposition_job,
            from_job_id=data["src_job_id"],
            from_filenames=data.get("src_filenames"),
            from_filename=data.get("src_filename"),
            combine_same_gear=True,
            selected_indices=sel,
        )
        await _send_label_imp_result(call.message, wait_msg, res)
        await state.clear()
    except Exception as e:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(e))}", reply_markup=cancel_kb())


@router.callback_query(LabelImpStates.confirm_run, F.data == "limp:custom")
async def cb_limp_custom(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(LabelImpStates.waiting_custom_gear)
    await call.message.edit_text(
        "🔧 Val raqamini kiriting (masalan: <code>59</code> yoki <code>59 2</code> — val va nusxa soni):",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@router.message(LabelImpStates.waiting_custom_gear)
async def limp_got_custom_gear(message: Message, state: FSMContext) -> None:
    parts = (message.text or "").strip().split()
    if not parts or not parts[0].isdigit():
        await message.answer("Iltimos, val raqamini kiriting (masalan: 59):")
        return
    gear = int(parts[0])
    copies = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
    data = await state.get_data()
    wait_msg = await message.answer(f"⏳ {gear}-valga joylashtirilmoqda...")
    try:
        sel = _active_selected_indices(data)
        res = await asyncio.to_thread(
            label_imp_service.run_label_imposition_job,
            from_job_id=data["src_job_id"],
            from_filenames=data.get("src_filenames"),
            from_filename=data.get("src_filename"),
            custom_gear=gear,
            custom_copies=copies,
            combine_same_gear=True,
            selected_indices=sel,
        )
        await _send_label_imp_result(message, wait_msg, res)
        await state.clear()
    except Exception as e:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(e))}", reply_markup=cancel_kb())


# ---------------------------------------------------------------------------
# 3. PRINT IMPOSITION (SHEET) FLOW (MULTI-FILE + OPTIONAL DIELINE)
# ---------------------------------------------------------------------------
async def _start_print_imp(event: Message | CallbackQuery, state: FSMContext) -> None:
    if event.from_user:
        cancel_user_timer(event.from_user.id)
    await state.clear()
    await state.set_state(PrintImpStates.waiting_front_pdf)
    await _reply_or_edit(
        event,
        "📄 <b>Varaq Montaji (Ofset / Raqamli)</b>\n\n"
        "📎 1 ta yoki bir nechta Oldi (Front) dizayn PDF faylini yuboring "
        "(albom, ketma-ket forward yoki ZIP — avtomatik Preflight + o'lcham aniqlanadi).",
        reply_markup=cancel_kb(),
    )


async def enter_print_imp_from_files(
    target_msg: Message,
    state: FSMContext,
    job_id: str,
    filenames: list[str],
    dieline_filename: str | None = None,
) -> None:
    wait_msg = await target_msg.answer("🔍 Preflight tahlil qilinmoqda...")
    try:
        fronts = []
        for fn in filenames:
            p = get_job_output_file(job_id, fn)
            fronts.append((p.name, p.read_bytes()))
        dieline_tuple = None
        if dieline_filename:
            dp = get_job_output_file(job_id, dieline_filename)
            dieline_tuple = (dp.name, dp.read_bytes())

        preflight = await asyncio.to_thread(
            print_imp_service.run_preflight_analysis,
            fronts,
            dieline_tuple,
        )

        await state.update_data(
            src_job_id=job_id,
            src_filenames=filenames,
            dieline_job_id=job_id if dieline_filename else None,
            dieline_filename=dieline_filename,
        )
        await state.set_state(PrintImpStates.waiting_preset)

        rows = []
        for k, p in print_imp_service.PRESETS.items():
            star = "⭐ " if (dieline_filename and k == "packaging_50x35") else ""
            rows.append([InlineKeyboardButton(text=f"{star}{p['name']}", callback_data=f"ppreset:{k}")])
        if not dieline_filename:
            rows.append([InlineKeyboardButton(text="✂️ Pichoq (Dieline) PDF qo'shish (ixtiyoriy)", callback_data="pp:add_dieline")])
        rows.append([InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")])

        colors_str = ", ".join(c["name"] for c in preflight["colors"]) or "-"
        dl_line = f"\n• Pichoq (Dieline): <code>{html.escape(dieline_filename)}</code>" if dieline_filename else ""
        await wait_msg.edit_text(
            f"🔍 <b>Preflight natijasi ({len(filenames)} ta fayl):</b>\n"
            f"• O'lcham: <b>{preflight['trim_box_mm'][0]}×{preflight['trim_box_mm'][1]} mm</b>\n"
            f"• Bleed: {preflight['detected_bleed_mm']} mm | Ranglar: {html.escape(colors_str)}"
            f"{dl_line}\n"
            f"• Ogohlantirishlar: {preflight['warning_count']} | Xatolar: {preflight['error_count']}\n\n"
            f"Qog'oz shablonini tanlang:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
    except Exception as e:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(e))}", reply_markup=cancel_kb())


@router.callback_query(F.data == "menu:print_imp")
async def cb_print_imp_start(call: CallbackQuery, state: FSMContext) -> None:
    await _start_print_imp(call, state)


@router.message(PrintImpStates.waiting_front_pdf, F.document)
async def print_imp_got_pdf(message: Message, state: FSMContext) -> None:
    await collect_document_into_batch(
        message,
        state,
        tool_key="varaq",
        tool_title="Varaq Montaji",
    )


@router.callback_query(PrintImpStates.waiting_preset, F.data == "pp:add_dieline")
async def cb_print_add_dieline(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(PrintImpStates.waiting_dieline_pdf)
    await call.message.edit_text(
        "✂️ Endi <b>Pichoq (Dieline) PDF</b> faylini yuboring:",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@router.message(PrintImpStates.waiting_dieline_pdf, F.document)
async def print_imp_got_dieline(message: Message, state: FSMContext) -> None:
    doc = message.document
    if not (doc.file_name or "").lower().endswith(".pdf"):
        await message.answer("Iltimos, pichoq uchun .pdf fayl yuboring.")
        return
    data = await state.get_data()
    buf = io.BytesIO()
    await message.bot.download(doc, destination=buf)
    dl_name = Path(doc.file_name).name

    # Save dieline into src job outputs so single job_id resolves cleanly
    src_job_id = data["src_job_id"]
    src_out_dir = get_job_output_file(src_job_id, data["src_filenames"][0]).parent
    dl_local = f"dieline_{dl_name}"
    (src_out_dir / dl_local).write_bytes(buf.getvalue())
    await enter_print_imp_from_files(
        message,
        state,
        src_job_id,
        list(data["src_filenames"]),
        dieline_filename=dl_local,
    )


@router.callback_query(PrintImpStates.waiting_preset, F.data.startswith("ppreset:"))
async def cb_print_preset(call: CallbackQuery, state: FSMContext) -> None:
    preset_key = call.data.split(":")[1]
    await state.update_data(preset_key=preset_key)
    await state.set_state(PrintImpStates.waiting_qty)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="1 000 dona", callback_data="pqty:1000"),
                InlineKeyboardButton(text="5 000 dona", callback_data="pqty:5000"),
                InlineKeyboardButton(text="10 000 dona", callback_data="pqty:10000"),
            ],
            [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
        ]
    )
    await call.message.edit_text("Buyurtma sonini (tirajni) tanlang yoki raqam yozing:", reply_markup=kb)
    await call.answer()


async def _finish_print_imp(target_msg: Message, state: FSMContext, qty: int) -> None:
    data = await state.get_data()
    preset = print_imp_service.PRESETS[data["preset_key"]]
    wait_msg = await target_msg.answer("⏳ Varaq montaji bajarilmoqda...")
    try:
        src_job_id = data["src_job_id"]
        filenames = data.get("src_filenames") or ([data["src_filename"]] if data.get("src_filename") else [])
        fronts = []
        for fn in filenames:
            p = get_job_output_file(src_job_id, fn)
            fronts.append((p.name, p.read_bytes()))
        dieline_tuple = None
        if data.get("dieline_filename"):
            dp = get_job_output_file(data.get("dieline_job_id") or src_job_id, data["dieline_filename"])
            dieline_tuple = (dp.name, dp.read_bytes())

        res = await asyncio.to_thread(
            print_imp_service.run_print_imposition_job,
            front_files=fronts,
            dieline_file=dieline_tuple,
            sheet_w_mm=preset["sheet_w"],
            sheet_h_mm=preset["sheet_h"],
            gripper_mm=preset["gripper"],
            inner_bleed_mm=preset["inner_bleed"],
            outer_bleed_mm=preset["outer_bleed"],
            gutter_mm=preset["gutter"],
            style=preset["style"],
            category=preset["category"],
            cut_style=preset["cut_style"],
            order_quantity=qty,
        )
        caption = (
            f"✅ <b>Varaq montaji tayyor!</b>\n"
            f"• Qolip: <b>{res['cols']}×{res['rows']} ({res['items_per_sheet']} dona/list)</b>\n"
            f"• Aylantirish: {res['rotation']}°\n"
            f"• Bosiladigan listlar: <b>{res['calculated_sheets']} list</b>"
        )
        out_job_id = res["job_id"]
        out_names = [f["filename"] for f in res["output_files"]]
        indiv_paths = [get_job_output_file(out_job_id, fn) for fn in out_names]
        zip_path = get_job_output_file(out_job_id, res["zip_file"]) if res.get("zip_file") else None
        token = register_handoff(
            out_job_id,
            out_names,
            zip_file=res.get("zip_file"),
            source_tool="varaq",
            label="Varaq Montaji",
        )
        await wait_msg.delete()
        await send_job_outputs(
            target_msg,
            caption=caption,
            individual_paths=indiv_paths,
            zip_path=zip_path,
            token=token,
            current_tool="varaq",
            allow_cdr=True,
        )
        await state.clear()
    except Exception as e:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(e))}", reply_markup=cancel_kb())


async def _send_cdr_bundle_for_job(call: CallbackQuery, job_id: str, version: int, ask_flag: bool) -> None:
    await call.answer(f"CDR (v{version}) paket tayyorlanmoqda...")
    zip_bytes, zip_name = await asyncio.to_thread(
        build_cdr_bundle_zip,
        job_id=job_id,
        target_version=version,
        ask_version=ask_flag,
    )
    mode_note = f"versiyani so'raydi (standart: v{version})" if ask_flag else f"Version {version}"
    await call.message.answer_document(
        BufferedInputFile(zip_bytes, filename=zip_name),
        caption=(
            f"🟢 <b>CorelDRAW (.cdr) Avto-Konverter Paketi ({mode_note})</b>\n\n"
            f"1️⃣ ZIP arxivni kompyuterda papkaga chiqaring.\n"
            f"2️⃣ Ichidagi <code>1_Bosishda_CDR_v{version}_Qilish.vbs</code> faylini 2 marta bosing — "
            f"CorelDRAW avtomatik ochilib, <b>.cdr (v{version})</b> faylni saqlab beradi!"
        ),
        reply_markup=main_menu_kb(),
    )


@router.callback_query(F.data.startswith("cdr_t:"))
async def cb_send_cdr_bundle_by_token(call: CallbackQuery) -> None:
    try:
        _, token, ver_str, ask_str = call.data.split(":", 3)
        payload = resolve_handoff(token)
        if not payload:
            await call.answer("Fayllar muddati tugagan (TTL).", show_alert=True)
            return
        await _send_cdr_bundle_for_job(call, str(payload["job_id"]), int(ver_str), ask_str == "1")
    except Exception as e:
        await call.message.answer(f"❌ CDR paket yaratishda xatolik: {html.escape(str(e))}")


@router.callback_query(F.data.startswith("cdr:"))
async def cb_send_cdr_bundle(call: CallbackQuery) -> None:
    try:
        _, job_id, ver_str, ask_str = call.data.split(":", 3)
        await _send_cdr_bundle_for_job(call, job_id, int(ver_str), ask_str == "1")
    except Exception as e:
        await call.message.answer(f"❌ CDR paket yaratishda xatolik: {html.escape(str(e))}")


@router.callback_query(PrintImpStates.waiting_qty, F.data.startswith("pqty:"))
async def cb_print_qty(call: CallbackQuery, state: FSMContext) -> None:
    qty = int(call.data.split(":")[1])
    await call.answer()
    await _finish_print_imp(call.message, state, qty)


@router.message(PrintImpStates.waiting_qty)
async def print_got_qty(message: Message, state: FSMContext) -> None:
    if not message.text.strip().isdigit():
        await message.answer("Iltimos, musbat son kiriting (masalan: 2000):")
        return
    await _finish_print_imp(message, state, int(message.text.strip()))


# ---------------------------------------------------------------------------
# 4. AI DESIGN (CLAUDE CODE + VECTORCRAFT MCP) FLOW
# ---------------------------------------------------------------------------
async def _start_ai_design(event: Message | CallbackQuery, state: FSMContext) -> None:
    if event.from_user:
        _cleanup_ai_staging(event.from_user.id)
    await state.clear()
    skills = claude_design_service.list_skills()
    assets = claude_design_service.list_assets()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="60×40 mm (Etiketka)", callback_data="ai_size:60:40"),
                InlineKeyboardButton(text="50×90 mm (Birka)", callback_data="ai_size:50:90"),
            ],
            [
                InlineKeyboardButton(text="80×50 mm (Stiker)", callback_data="ai_size:80:50"),
                InlineKeyboardButton(text="50×50 mm (Kvadrat)", callback_data="ai_size:50:50"),
            ],
            [InlineKeyboardButton(text="📐 Erkin o'lcham (Matnda yozaman)", callback_data="ai_size:0:0")],
            [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
        ]
    )
    text = (
        f"✨ <b>AI Dizayn Studio (Claude Code + VectorCraft MCP)</b>\n"
        f"• Faol skillar: <b>{len(skills)} ta</b>\n"
        f"• Serverdagi fayllar (Assets): <b>{len(assets)} ta</b>\n\n"
        f"1/2 — Dizayn o'lchamini tanlang (yoki <code>60x40</code> shaklida yozib yuboring):"
    )
    await state.set_state(AiDesignStates.waiting_size)
    await _reply_or_edit(event, text, reply_markup=kb)


@router.callback_query(F.data == "menu:ai_design")
async def cb_ai_design_start(call: CallbackQuery, state: FSMContext) -> None:
    await _start_ai_design(call, state)


@router.callback_query(AiDesignStates.waiting_size, F.data.startswith("ai_size:"))
async def cb_ai_got_size(call: CallbackQuery, state: FSMContext) -> None:
    _, w_str, h_str = call.data.split(":", 2)
    w_mm = float(w_str) if float(w_str) > 0 else None
    h_mm = float(h_str) if float(h_str) > 0 else None
    await state.update_data(width_mm=w_mm, height_mm=h_mm, pending_files=[], pending_prompt="")
    await state.set_state(AiDesignStates.waiting_prompt)
    size_label = f"{w_mm:g}×{h_mm:g} mm" if (w_mm and h_mm) else "Erkin o'lcham"
    await call.message.edit_text(
        f"✨ Tanlangan o'lcham: <b>{size_label}</b>\n\n"
        f"2/2 — <b>Dizayn topshirig'ini (TZ) yozib yuboring</b>\n"
        f"(Rasm, skrinshot yoki faylni izoh bilan yoki alohida forward qilib yuborishingiz ham mumkin):",
        reply_markup=cancel_kb(),
    )
    await call.answer()


@router.message(AiDesignStates.waiting_size)
async def msg_ai_got_custom_size(message: Message, state: FSMContext) -> None:
    if not message.photo and not message.document:
        raw = (message.text or "").lower().replace("mm", "").replace("×", "x").replace("*", "x").strip()
        if "x" in raw:
            parts = raw.split("x", 1)
            try:
                w_mm = float(parts[0].strip())
                h_mm = float(parts[1].strip())
                await state.update_data(width_mm=w_mm, height_mm=h_mm, pending_files=[], pending_prompt="")
                await state.set_state(AiDesignStates.waiting_prompt)
                await message.answer(
                    f"✨ O'lcham: <b>{w_mm:g}×{h_mm:g} mm</b>\n\n"
                    f"2/2 — <b>Dizayn topshirig'ini (TZ) yozib yuboring</b>\n"
                    f"(Rasm/faylni izoh bilan yoki alohida forward qilib yuborishingiz ham mumkin):",
                    reply_markup=cancel_kb(),
                )
                return
            except ValueError:
                pass
    # User directly sent a prompt or photo/file instead of size -> handle in waiting_prompt
    await state.update_data(width_mm=None, height_mm=None)
    await state.set_state(AiDesignStates.waiting_prompt)
    await _handle_ai_design_input(message, state)


@router.message(AiDesignStates.waiting_prompt)
async def msg_ai_got_prompt(message: Message, state: FSMContext) -> None:
    await _handle_ai_design_input(message, state)


@router.message(AiDesignStates.running)
async def msg_ai_while_running(message: Message) -> None:
    await message.answer(
        "⏳ <b>AI dizayn hozir tayyorlanmoqda.</b> Iltimos, tugashini kuting (yoki /cancel bosing)."
    )


@router.callback_query(AiDesignStates.waiting_prompt, F.data == "ai_run:now")
async def cb_ai_run_now(call: CallbackQuery, state: FSMContext) -> None:
    user_id = call.from_user.id
    _cancel_ai_timer(user_id)
    data = await state.get_data()
    if not (data.get("pending_prompt") or "").strip():
        await call.answer("Avval dizayn topshirig'ini yozing.", show_alert=True)
        return
    await call.answer("Dizayn yaratish boshlandi!")
    await _execute_bot_ai_design(call.message, state, user_id)


@router.callback_query(AiDesignStates.waiting_prompt, F.data == "ai_run:vectorize")
async def cb_ai_run_vectorize(call: CallbackQuery, state: FSMContext) -> None:
    user_id = call.from_user.id
    _cancel_ai_timer(user_id)
    data = await state.get_data()
    pending_files = data.get("pending_files") or []
    if not pending_files:
        await call.answer("Biriktirilgan fayl topilmadi.", show_alert=True)
        return
    pdf_count = sum(1 for f in pending_files if str(f.get("name") or "").lower().endswith(".pdf"))
    if pdf_count > 1:
        await state.update_data(
            width_mm=None,
            height_mm=None,
            pending_prompt=(
                f"Biriktirilgan {pdf_count} ta PDF faylning har birini alohida-alohida tahlil qilib, "
                "barcha rastr elementlarni (g'amxo'rlik belgilari, shtrix-kodlar, logotip) 100% CMYK K100 "
                "vektorga o'tkaz. Barcha fayllar bo'ylab umumiy dizayn konsistensiyasini (bir xil logotip, "
                "bir xil ginetex belgilar, bir xil shtrix-kod uslubi) saqla, har bir PDF ning o'z asl sahifa "
                "soni va o'lchamini buzma (`pdf-vector-rebuilder` skilli bo'yicha)."
            ),
        )
        await call.answer(f"{pdf_count} ta PDF ni 100% vektorga o'tkazish boshlandi!")
    elif pdf_count == 1:
        await state.update_data(
            width_mm=None,
            height_mm=None,
            pending_prompt=(
                "Biriktirilgan PDF faylni to'liq tahlil qilib, barcha rastr elementlarni "
                "(g'amxo'rlik belgilari, shtrix-kodlar, logotip) 100% CMYK K100 vektorga o'tkaz. "
                "Asl sahifalar soni, aniq sahifa o'lchami va barcha elementlarning joylashuvi "
                "100% saqlanib qolsin (`pdf-vector-rebuilder` skilli bo'yicha)."
            ),
        )
        await call.answer("PDF ni 100% vektorga o'tkazish boshlandi!")
    else:
        await state.update_data(
            pending_prompt=(
                "Ushbu rasmdagi etiketka/dizaynni barcha matnlari, ranglari, shakllari "
                "va joylashuvi bilan aniq vektor formatida qayta chizib ber."
            )
        )
        await call.answer("Rasmni vektorlashtirish boshlandi!")
    await _execute_bot_ai_design(call.message, state, user_id)


async def _stage_message_file(message: Message, user_id: int, index: int) -> Dict[str, str] | None:
    """Download a photo or document from a Telegram message into the user's temp staging dir."""
    user_dir = _AI_STAGING_ROOT / str(user_id)
    user_dir.mkdir(parents=True, exist_ok=True)

    if message.document:
        doc = message.document
        orig_name = Path(doc.file_name or f"input_{index}.bin").name
        buf = io.BytesIO()
        await message.bot.download(doc, destination=buf)
        saved_path = user_dir / f"{index:02d}_{orig_name}"
        saved_path.write_bytes(buf.getvalue())
        return {"name": orig_name, "path": str(saved_path)}

    if message.photo:
        photo = message.photo[-1]
        orig_name = f"photo_{photo.file_unique_id}.jpg"
        buf = io.BytesIO()
        await message.bot.download(photo, destination=buf)
        saved_path = user_dir / f"{index:02d}_{orig_name}"
        saved_path.write_bytes(buf.getvalue())
        return {"name": orig_name, "path": str(saved_path)}

    return None


async def _handle_ai_design_input(message: Message, state: FSMContext) -> None:
    """
    Collect text prompts and attachments across one OR multiple messages
    (e.g. text followed by a forwarded photo, forwarded photo followed by text,
    photo with caption, or multi-photo album) before launching Claude Code.
    """
    user_id = message.from_user.id if message.from_user else message.chat.id
    lock = _get_ai_lock(user_id)

    async with lock:
        current_state = await state.get_state()
        if current_state == AiDesignStates.running.state:
            await message.answer(
                "⏳ <b>AI dizayn hozir tayyorlanmoqda.</b> Iltimos, tugashini kuting (yoki /cancel bosing)."
            )
            return

        _cancel_ai_timer(user_id)

        data = await state.get_data()
        pending_files: list[Dict[str, str]] = list(data.get("pending_files") or [])
        pending_prompt: str = (data.get("pending_prompt") or "").strip()

        staged = await _stage_message_file(message, user_id, len(pending_files) + 1)
        if staged:
            pending_files.append(staged)

        incoming_text = (message.text or message.caption or "").strip()
        if incoming_text:
            pending_prompt = f"{pending_prompt}\n{incoming_text}" if pending_prompt else incoming_text

        await state.update_data(pending_files=pending_files, pending_prompt=pending_prompt)

        if not staged and not incoming_text:
            await message.answer(
                "Iltimos, dizayn topshirig'ini matn sifatida yozing yoki rasm/fayl yuboring:",
                reply_markup=cancel_kb(),
            )
            return

        # Case 1: Both prompt AND at least one file are ready -> short debounce (for albums/extra forwards) then run
        if pending_prompt and pending_files:
            delay = 0.9

            async def _delayed_run() -> None:
                try:
                    await asyncio.sleep(delay)
                    await _execute_bot_ai_design(message, state, user_id)
                except asyncio.CancelledError:
                    return

            _AI_PENDING_TIMERS[user_id] = asyncio.create_task(_delayed_run())
            return

        # Case 2: File(s) received without prompt text (e.g. forwarded photo) -> stage and wait for prompt
        if pending_files and not pending_prompt:
            delay = 0.8 if message.media_group_id else 0.2

            async def _delayed_file_ack() -> None:
                try:
                    await asyncio.sleep(delay)
                    cur_data = await state.get_data()
                    cur_files = cur_data.get("pending_files") or []
                    cur_prompt = (cur_data.get("pending_prompt") or "").strip()
                    if cur_prompt or not cur_files:
                        return
                    pdf_count = sum(1 for f in cur_files if str(f.get("name") or "").lower().endswith(".pdf"))
                    if pdf_count > 1:
                        btn_label = f"✨ {pdf_count} ta PDF ni alohida 100% vektorga o'tkazish"
                    elif pdf_count == 1:
                        btn_label = "✨ PDF ni 100% vektorga o'tkazish (asl o'lchamda)"
                    else:
                        btn_label = "✨ Shu rasmni vektorlashtirish"
                    kb = InlineKeyboardMarkup(
                        inline_keyboard=[
                            [
                                InlineKeyboardButton(
                                    text=btn_label,
                                    callback_data="ai_run:vectorize",
                                )
                            ],
                            [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
                        ]
                    )
                    await message.answer(
                        f"📎 <b>{len(cur_files)} ta rasm/fayl qabul qilindi.</b>\n"
                        f"Endi dizayn topshirig'ini matn sifatida yozing (yoki yana fayl yuboring):",
                        reply_markup=kb,
                    )
                except asyncio.CancelledError:
                    return

            _AI_PENDING_TIMERS[user_id] = asyncio.create_task(_delayed_file_ack())
            return

        # Case 3: Text prompt only, no files yet
        if _ATTACHMENT_HINT_RE.search(pending_prompt):
            # User mentioned an image/file (e.g. "Shu rasmdagi etiketkani...") -> wait briefly in case
            # the forwarded photo is already in flight, otherwise ask them to attach/forward it.
            async def _delayed_ask_file() -> None:
                try:
                    await asyncio.sleep(0.7)
                    cur_data = await state.get_data()
                    if cur_data.get("pending_files"):
                        return
                    kb = InlineKeyboardMarkup(
                        inline_keyboard=[
                            [InlineKeyboardButton(text="🚀 Rasmsiz boshlash", callback_data="ai_run:now")],
                            [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
                        ]
                    )
                    await message.answer(
                        "📝 <b>Topshiriq qabul qilindi!</b>\n"
                        "Rasm yoki faylni hozir yuboring (yoki <b>forward</b> qiling) — "
                        "avtomatik birlashtirib dizaynni boshlayman.\n\n"
                        "Agar rasm kerak bo'lmasa, quyidagi tugmani bosing:",
                        reply_markup=kb,
                    )
                except asyncio.CancelledError:
                    return

            _AI_PENDING_TIMERS[user_id] = asyncio.create_task(_delayed_ask_file())
        else:
            # Normal text-only prompt -> brief 1.5s grace window in case a photo arrives right after
            async def _delayed_text_run() -> None:
                try:
                    await asyncio.sleep(1.5)
                    await _execute_bot_ai_design(message, state, user_id)
                except asyncio.CancelledError:
                    return

            _AI_PENDING_TIMERS[user_id] = asyncio.create_task(_delayed_text_run())


async def _execute_bot_ai_design(target_msg: Message, state: FSMContext, user_id: int) -> None:
    lock = _get_ai_lock(user_id)
    async with lock:
        current_state = await state.get_state()
        if current_state == AiDesignStates.running.state:
            return
        _AI_PENDING_TIMERS.pop(user_id, None)

        data = await state.get_data()
        prompt_text = (data.get("pending_prompt") or "").strip()
        if not prompt_text:
            await target_msg.answer("Iltimos, dizayn topshirig'ini matn sifatida yozing:", reply_markup=cancel_kb())
            return

        w_mm = data.get("width_mm")
        h_mm = data.get("height_mm")
        pending_files: list[Dict[str, str]] = list(data.get("pending_files") or [])

        uploaded_files: list[tuple[str, bytes]] = []
        for item in pending_files:
            p = Path(item["path"])
            if p.is_file():
                uploaded_files.append((item["name"], p.read_bytes()))

        await state.set_state(AiDesignStates.running)

    assets = [a["name"] for a in claude_design_service.list_assets()]

    files_note = f"\n📎 Biriktirilgan fayllar: <b>{len(uploaded_files)} ta</b>" if uploaded_files else ""
    wait_msg = await target_msg.answer(
        "⏳ <b>Claude Code + VectorCraft MCP ishlamoqda...</b>"
        f"{files_note}\n"
        "Maxsus skillar va vizual QA tekshiruvi asosida <code>.vectorcraft</code> hamda <code>.pdf</code> tayyorlanmoqda (30-120 soniya olishi mumkin)."
    )

    try:
        res = await asyncio.to_thread(
            claude_design_service.run_ai_design_job,
            prompt=prompt_text,
            skill_slugs=None,
            asset_names=assets,
            width_mm=w_mm,
            height_mm=h_mm,
            output_basename="ai_design",
            uploaded_files=uploaded_files,
            auto_route_skills=True,
        )
        await wait_msg.delete()

        job_id = res["job_id"]
        vc_file = res.get("vectorcraft_file")
        pdf_file = res.get("pdf_file")
        pdf_files = list(res.get("pdf_files") or [])
        if not pdf_files and pdf_file:
            pdf_files = [pdf_file]
        zip_file = res.get("zip_file")
        reply_summary = (res.get("assistant_reply") or "").strip()
        if len(reply_summary) > 650:
            reply_summary = reply_summary[:650] + "..."
        safe_summary = html.escape(reply_summary)

        # 1. Send .vectorcraft file if present (single-design mode)
        if vc_file and len(pdf_files) <= 1:
            vc_path = get_job_output_file(job_id, vc_file)
            await target_msg.answer_document(
                FSInputFile(str(vc_path)),
                caption=f"🎨 <b>VectorCraft standart fayli:</b> <code>{html.escape(vc_file)}</code>",
            )

        # 2. Send all generated .pdf files via multi-file delivery + safe short-token handoffs
        if pdf_files:
            pdf_paths = [get_job_output_file(job_id, pf) for pf in pdf_files]
            zip_path = get_job_output_file(job_id, zip_file) if zip_file else None
            token = register_handoff(
                job_id,
                pdf_files,
                zip_file=zip_file,
                source_tool="ai",
                label=f"AI Dizayn ({len(pdf_files)} ta PDF)",
            )
            cap = (
                f"✅ <b>AI Dizayn tayyor ({len(pdf_files)} ta PDF, {res.get('duration_sec', 0)} s)!</b>"
                + (f"\n\n💬 <b>Claude hisoboti:</b>\n{safe_summary}" if safe_summary else "")
            )
            await send_job_outputs(
                target_msg,
                caption=cap,
                individual_paths=pdf_paths,
                zip_path=zip_path if (zip_path and zip_path.is_file()) else None,
                token=token,
                current_tool="ai",
                allow_cdr=True,
            )
        else:
            await target_msg.answer(
                f"ℹ️ <b>Claude javobi:</b>\n{safe_summary or 'Fayl yaratilmadi.'}",
                reply_markup=main_menu_kb(),
            )

        await state.clear()
    except Exception as e:
        await state.clear()
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(e))}", reply_markup=cancel_kb())
    finally:
        _cleanup_ai_staging(user_id)

