"""Telegram Bot handlers for the 7 new prepress utilities + universal handoff router.

Utilities implemented here:
1. /proof   — Tasdiqlash Blankasi (Client Proof Sheet: 200 DPI PNG + A4 PDF)
2. /krivoy  — PDF Ustasi (Prepress Audit, Curves, K100, Hairline, Merge/Split)
3. /ramka   — Ramka O'lchami (Sewing allowance / frame resize)
4. /buklama — Buklama Etiketka (Center-Fold / Loop-Fold / Book-Fold / End-Fold)
5. /bleed   — Bleed & Pichoq (Auto-Bleed + CutContour + Separate Dieline)
6. /rang    — Rang Ustasi (Color count audit, K100 merge, 100% Black separation plates)
7. /vdp     — Tezkor VDP ({{TAG}} template PDF + Excel/CSV)

Plus:
- ``batch:done|pop|clear:<tool>`` handlers for the multi-file collector
- ``send:all:<token>`` handler for on-demand multi-file delivery (>10 outputs)
- ``go:<target>:<token>`` universal 1-click tool-to-tool handoff dispatcher
"""

from __future__ import annotations

import asyncio
import html
import io
from pathlib import Path
from typing import Any, Dict, List, Optional

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from app.config import PUBLIC_URL
from app.jobs import bundle_job_outputs_zip, create_job, get_job_output_file
from app.services import (
    bleed_dieline_service,
    color_studio_service,
    folder_service,
    pdf_prep_service,
    proof_service,
    resizer_service,
    vdp_service,
)
from bot.delivery import send_all_individual_by_token, send_job_outputs, send_proof_outputs
from bot.file_collector import (
    cancel_user_timer,
    clear_batch_files,
    collect_document_into_batch,
    pop_last_batch_file,
)
from bot.handoff_store import register_handoff, resolve_handoff
from bot.prepress_parsers import (
    build_sequential_fold_pairs,
    compute_fold_proof_guides,
    parse_fold_sew_text,
    parse_proof_meta_text,
    parse_ramka_text,
)

prepress_router = Router(name="prepress")


# ---------------------------------------------------------------------------
# FSM States
# ---------------------------------------------------------------------------
class ProofStates(StatesGroup):
    waiting_files = State()
    configuring = State()


class KrivoyStates(StatesGroup):
    waiting_files = State()
    choosing_action = State()


class RamkaStates(StatesGroup):
    waiting_files = State()
    configuring = State()


class BuklamaStates(StatesGroup):
    waiting_files = State()
    configuring = State()


class BleedStates(StatesGroup):
    waiting_files = State()
    configuring = State()


class RangStates(StatesGroup):
    waiting_files = State()
    choosing_action = State()


class VdpStates(StatesGroup):
    waiting_template = State()
    waiting_data = State()


def _home_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")]]
    )


async def _reply_or_edit(
    event: Message | CallbackQuery,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> None:
    if isinstance(event, CallbackQuery):
        try:
            await event.message.edit_text(text, reply_markup=reply_markup)
        except Exception:
            await event.message.answer(text, reply_markup=reply_markup)
        await event.answer()
    else:
        await event.answer(text, reply_markup=reply_markup)


def _extract_batch_filenames(data: Dict[str, Any]) -> tuple[Optional[str], List[str]]:
    job_id = data.get("batch_job_id")
    files = [str(f["filename"]) for f in (data.get("batch_files") or []) if f.get("filename")]
    return job_id, files


# ===========================================================================
# 1. /proof — TASDIQLASH BLANKASI (CLIENT PROOF SHEET)
# ===========================================================================
async def start_proof(event: Message | CallbackQuery, state: FSMContext) -> None:
    if event.from_user:
        cancel_user_timer(event.from_user.id)
    await state.clear()
    await state.set_state(ProofStates.waiting_files)
    await _reply_or_edit(
        event,
        "📋 <b>Tasdiqlash Blankasi (Client Proof Sheet)</b>\n\n"
        "📎 1 ta yoki bir nechta dizayn PDF faylini yuboring "
        "(albom, ketma-ket forward yoki ZIP arxiv).\n\n"
        "Tayyor <b>200 DPI PNG</b> (mijozga darhol forward qilish uchun) va <b>A4 PDF</b> yaratiladi.",
        reply_markup=_home_kb(),
    )


def _proof_config_kb(lang: str, orient: str) -> InlineKeyboardMarkup:
    lang_labels = [("uz", "🇺🇿 UZ"), ("ru", "🇷🇺 RU"), ("en", "🇬🇧 EN")]
    lang_row = [
        InlineKeyboardButton(
            text=(f"✅ {lbl}" if code == lang else lbl),
            callback_data=f"proof:lang:{code}",
        )
        for code, lbl in lang_labels
    ]
    orient_row = [
        InlineKeyboardButton(
            text=("✅ 🖼 Albom" if orient == "landscape" else "🖼 Albom"),
            callback_data="proof:ori:landscape",
        ),
        InlineKeyboardButton(
            text=("✅ 📄 Kitob" if orient == "portrait" else "📄 Kitob"),
            callback_data="proof:ori:portrait",
        ),
    ]
    return InlineKeyboardMarkup(
        inline_keyboard=[
            lang_row,
            orient_row,
            [InlineKeyboardButton(text="⚡ Blankani yaratish (Hozir)", callback_data="proof:run")],
            [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
        ]
    )


def _format_proof_config_text(meta: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    pages = meta.get("pages") or []
    colors = meta.get("detected_colors") or []
    first = pages[0] if pages else {}
    size_txt = f"{first.get('width_mm', '?')}×{first.get('height_mm', '?')} mm" if first else "-"
    color_txt = ", ".join(str(c.get("name", "")) for c in colors[:5]) or "aniqlanmadi"
    lines = [
        f"📋 <b>Tasdiqlash Blankasi tayyorlanmoqda</b>",
        f"• Dizaynlar: <b>{meta.get('total_pages', 0)} ta sahifa</b> ({size_txt})",
        f"• Ranglar ({len(colors)} ta): {html.escape(color_txt)}",
        f"• Buyurtma: <code>{html.escape(str(cfg.get('order_number') or '№ 2026-001'))}</code> | "
        f"Material: <code>{html.escape(str(cfg.get('material') or 'Satin / Neylon'))}</code>",
    ]
    if cfg.get("client_name"):
        lines.append(f"• Mijoz: <b>{html.escape(str(cfg['client_name']))}</b>")
    if cfg.get("quantity"):
        lines.append(f"• Tiraj: <b>{html.escape(str(cfg['quantity']))}</b>")
    if any(float(cfg.get(k) or 0) > 0 for k in ("sew_top_mm", "sew_bottom_mm", "sew_left_mm", "sew_right_mm")) or (
        cfg.get("fold_axis") and cfg.get("fold_axis") != "none"
    ):
        lines.append(
            f"• Texnik belgilar: tikish ({cfg.get('sew_top_mm', 0)}/{cfg.get('sew_bottom_mm', 0)}/"
            f"{cfg.get('sew_left_mm', 0)}/{cfg.get('sew_right_mm', 0)} mm), bukish: {cfg.get('fold_axis', 'none')}"
        )
    lines.append(
        "\n✍️ Istasangiz bitta xabarda ma'lumot yozing:\n"
        "<code>#245 | Mijoz nomi | Satin oq | 5000 dona | Buklama</code>\n"
        "yoki tugma bilan darhol yarating:"
    )
    return "\n".join(lines)


async def _enter_proof_configure(
    target_msg: Message,
    state: FSMContext,
    job_id: str,
    filenames: List[str],
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    wait_msg = await target_msg.answer("🔍 Dizaynlar va ranglar tahlil qilinmoqda...")
    try:
        inspect = await asyncio.to_thread(
            proof_service.inspect_pdfs_for_proof,
            from_job_id=job_id,
            from_filenames=filenames,
        )
        ex = extra or {}
        first_label = inspect["pages"][0]["label"] if inspect.get("pages") else ""
        cfg = {
            "language": "uz",
            "orientation": "landscape",
            "order_number": "№ 2026-001",
            "client_name": "",
            "product_name": first_label,
            "material": "Satin / Neylon",
            "quantity": "",
            "finishing": "",
            "notes": "",
            "sew_top_mm": float(ex.get("sew_top_mm") or 0.0),
            "sew_bottom_mm": float(ex.get("sew_bottom_mm") or 0.0),
            "sew_left_mm": float(ex.get("sew_left_mm") or 0.0),
            "sew_right_mm": float(ex.get("sew_right_mm") or 0.0),
            "fold_axis": str(ex.get("fold_axis") or "none"),
        }
        await state.set_state(ProofStates.configuring)
        await state.update_data(proof_inspect=inspect, proof_cfg=cfg)
        await wait_msg.edit_text(
            _format_proof_config_text(inspect, cfg),
            reply_markup=_proof_config_kb(cfg["language"], cfg["orientation"]),
        )
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


async def _execute_proof(target_msg: Message, state: FSMContext) -> None:
    data = await state.get_data()
    inspect = data.get("proof_inspect")
    cfg = data.get("proof_cfg") or {}
    if not inspect:
        await target_msg.answer("⚠️ Avval PDF fayl yuklang.", reply_markup=_home_kb())
        return
    wait_msg = await target_msg.answer("⏳ Tasdiqlash Blankasi (A4 PDF + 200 DPI PNG) yaratilmoqda...")
    try:
        res = await asyncio.to_thread(
            proof_service.run_proof_job,
            source_job_id=inspect["source_job_id"],
            language=cfg.get("language", "uz"),
            orientation=cfg.get("orientation", "landscape"),
            order_number=cfg.get("order_number", "№ 2026-001"),
            client_name=cfg.get("client_name", ""),
            product_name=cfg.get("product_name", ""),
            material=cfg.get("material", "Satin / Neylon"),
            quantity=cfg.get("quantity", ""),
            finishing=cfg.get("finishing", ""),
            notes=cfg.get("notes", ""),
            sew_top_mm=float(cfg.get("sew_top_mm") or 0.0),
            sew_bottom_mm=float(cfg.get("sew_bottom_mm") or 0.0),
            sew_left_mm=float(cfg.get("sew_left_mm") or 0.0),
            sew_right_mm=float(cfg.get("sew_right_mm") or 0.0),
            fold_axis=str(cfg.get("fold_axis") or "none"),
            colors=inspect.get("detected_colors"),
        )
        token = register_handoff(
            res["job_id"],
            [res["pdf_file"]],
            zip_file=res.get("zip_file"),
            source_tool="proof",
            label="Tasdiqlash Blankasi",
        )
        await wait_msg.delete()
        caption = (
            f"✅ <b>Tasdiqlash Blankasi tayyor!</b>\n"
            f"• Varaqlar: <b>{res['sheet_count']} ta A4</b> ({res['language'].upper()})\n"
            f"• Yuqoridagi 200 DPI PNG rasmni mijozga to'g'ridan-to'g'ri <b>Forward</b> qilishingiz mumkin."
        )
        await send_proof_outputs(
            target_msg,
            job_id=res["job_id"],
            png_filenames=res.get("png_files") or [],
            pdf_filename=res["pdf_file"],
            zip_filename=res.get("zip_file"),
            caption=caption,
            token=token,
        )
        await state.clear()
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


@prepress_router.message(Command("proof", "blank"))
async def cmd_proof(message: Message, state: FSMContext) -> None:
    await start_proof(message, state)


@prepress_router.callback_query(F.data == "menu:proof")
async def cb_menu_proof(call: CallbackQuery, state: FSMContext) -> None:
    await start_proof(call, state)


@prepress_router.message(ProofStates.waiting_files, F.document)
async def msg_proof_file(message: Message, state: FSMContext) -> None:
    await collect_document_into_batch(
        message,
        state,
        tool_key="proof",
        tool_title="Tasdiqlash Blankasi",
    )


@prepress_router.callback_query(ProofStates.configuring, F.data.startswith("proof:lang:"))
async def cb_proof_lang(call: CallbackQuery, state: FSMContext) -> None:
    lang = call.data.split(":")[2]
    data = await state.get_data()
    cfg = dict(data.get("proof_cfg") or {})
    cfg["language"] = lang
    await state.update_data(proof_cfg=cfg)
    await call.message.edit_text(
        _format_proof_config_text(data["proof_inspect"], cfg),
        reply_markup=_proof_config_kb(cfg["language"], cfg["orientation"]),
    )
    await call.answer()


@prepress_router.callback_query(ProofStates.configuring, F.data.startswith("proof:ori:"))
async def cb_proof_ori(call: CallbackQuery, state: FSMContext) -> None:
    ori = call.data.split(":")[2]
    data = await state.get_data()
    cfg = dict(data.get("proof_cfg") or {})
    cfg["orientation"] = ori
    await state.update_data(proof_cfg=cfg)
    await call.message.edit_text(
        _format_proof_config_text(data["proof_inspect"], cfg),
        reply_markup=_proof_config_kb(cfg["language"], cfg["orientation"]),
    )
    await call.answer()


@prepress_router.callback_query(ProofStates.configuring, F.data == "proof:run")
async def cb_proof_run(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await _execute_proof(call.message, state)


@prepress_router.message(ProofStates.configuring)
async def msg_proof_meta(message: Message, state: FSMContext) -> None:
    parsed = parse_proof_meta_text(message.text or "")
    if parsed:
        data = await state.get_data()
        cfg = dict(data.get("proof_cfg") or {})
        cfg.update(parsed)
        await state.update_data(proof_cfg=cfg)
    await _execute_proof(message, state)


# ===========================================================================
# 2. /krivoy — PDF USTASI (AUDIT + KRIVOY + K100 + HAIRLINE + MERGE/SPLIT)
# ===========================================================================
async def start_krivoy(event: Message | CallbackQuery, state: FSMContext) -> None:
    if event.from_user:
        cancel_user_timer(event.from_user.id)
    await state.clear()
    await state.set_state(KrivoyStates.waiting_files)
    await _reply_or_edit(
        event,
        "🔧 <b>PDF Ustasi (Krivoy, K100, Audit, Birlashtirish/Ajratish)</b>\n\n"
        "📎 1 ta yoki bir nechta PDF faylni yuboring (albom, forward yoki ZIP).\n"
        "Darhol prepress audit qilib, 1 tugmada krivoyga o'tkazish va tozalash mumkin.",
        reply_markup=_home_kb(),
    )


async def _enter_krivoy_actions(
    target_msg: Message,
    state: FSMContext,
    job_id: str,
    filenames: List[str],
) -> None:
    wait_msg = await target_msg.answer("🔍 PDF prepress auditi o'tkazilmoqda...")
    try:
        inspect = await asyncio.to_thread(
            pdf_prep_service.inspect_pdfs_for_prep,
            from_job_id=job_id,
            from_filenames=filenames,
        )
        audit = inspect["aggregate_audit"]
        gs_ok = bool(inspect.get("ghostscript", {}).get("available"))
        low_dpi_cnt = len(audit.get("low_dpi_images") or [])
        lines = [
            f"🔧 <b>Prepress Audit — {inspect['files_count']} ta fayl ({inspect['total_pages']} bet)</b>",
            f"• Jonli shriftlar (Fonts): <b>{audit['fonts_count']}</b>",
            f"• RGB obyektlar: <b>{audit['rgb_objects_count']}</b> | CMYK: {audit['cmyk_objects_count']}",
            f"• Rich Black: <b>{audit['rich_black_count']}</b> | Hairline (&lt;0.15mm): <b>{audit['hairline_count']}</b>",
            f"• Ortiqcha Clip: <b>{audit['fullpage_clip_count']}</b> | Past DPI rasm: <b>{low_dpi_cnt}</b>",
        ]
        if not gs_ok:
            lines.append("⚠️ <i>Ghostscript topilmadi — krivoy rejimi cheklangan.</i>")

        rows: List[List[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(
                    text="✅ To'liq Tozalash (Krivoy + K100 + Hairline)",
                    callback_data="krivoy:full",
                )
            ],
            [
                InlineKeyboardButton(text="🔤 Faqat Krivoy", callback_data="krivoy:curves"),
                InlineKeyboardButton(text="⚫ CMYK + K100", callback_data="krivoy:cmyk"),
            ],
        ]
        org_row: List[InlineKeyboardButton] = []
        if inspect["files_count"] > 1:
            org_row.append(InlineKeyboardButton(text="📎 1 ta PDF ga birlashtirish", callback_data="krivoy:merge"))
        if inspect["total_pages"] > 1:
            org_row.append(InlineKeyboardButton(text="✂️ Sahifalarga ajratish", callback_data="krivoy:split"))
        if org_row:
            rows.append(org_row)
        rows.append([InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")])

        await state.set_state(KrivoyStates.choosing_action)
        await state.update_data(krivoy_inspect=inspect)
        await wait_msg.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


@prepress_router.message(Command("krivoy", "fix", "pdf"))
async def cmd_krivoy(message: Message, state: FSMContext) -> None:
    await start_krivoy(message, state)


@prepress_router.callback_query(F.data == "menu:krivoy")
async def cb_menu_krivoy(call: CallbackQuery, state: FSMContext) -> None:
    await start_krivoy(call, state)


@prepress_router.message(KrivoyStates.waiting_files, F.document)
async def msg_krivoy_file(message: Message, state: FSMContext) -> None:
    await collect_document_into_batch(
        message,
        state,
        tool_key="krivoy",
        tool_title="PDF Ustasi",
    )


@prepress_router.callback_query(KrivoyStates.choosing_action, F.data.startswith("krivoy:"))
async def cb_krivoy_action(call: CallbackQuery, state: FSMContext) -> None:
    action = call.data.split(":")[1]
    data = await state.get_data()
    inspect = data.get("krivoy_inspect")
    if not inspect:
        await call.answer("Sessiya tugagan.", show_alert=True)
        return
    await call.answer()
    wait_msg = await call.message.edit_text("⏳ PDF qayta ishlanmoqda...")

    try:
        gs_ok = bool(inspect.get("ghostscript", {}).get("available"))
        if action in ("merge", "split"):
            items = [{"id": pg["id"], "rotation": 0, "copies": 1} for pg in inspect["pages"]]
            mode = "merged" if action == "merge" else "split"
            res = await asyncio.to_thread(
                pdf_prep_service.run_organize_job,
                source_job_id=inspect["source_job_id"],
                items=items,
                output_mode=mode,
            )
            out_names = res["split_files"] if res.get("split_files") else [res["primary_file"]]
            caption = (
                f"✅ <b>PDF Sahifalar tayyor!</b>\n"
                f"• Rejim: <b>{'Birlashtirish' if mode == 'merged' else 'Sahifalarga ajratish'}</b>\n"
                f"• Jami sahifalar: <b>{res['total_output_pages']} bet</b>"
            )
        else:
            res = await asyncio.to_thread(
                pdf_prep_service.run_fix_job,
                source_job_id=inspect["source_job_id"],
                convert_to_curves=gs_ok and action in ("full", "curves"),
                color_mode="cmyk" if action == "cmyk" else "keep",
                force_pure_black_k100=action in ("full", "cmyk"),
                fix_hairlines=action == "full",
                strip_redundant_clips=True,
            )
            out_names = res["fixed_files"] or [res["primary_file"]]
            b, a = res["summary_before"], res["summary_after"]
            caption = (
                f"✅ <b>Prepress Tozalash yakunlandi ({res['files_count']} ta fayl)!</b>\n"
                f"• Shriftlar: {b['fonts_count']} → <b>{a['fonts_count']}</b>\n"
                f"• RGB: {b['rgb_objects_count']} → <b>{a['rgb_objects_count']}</b> | "
                f"Rich Black: {b['rich_black_count']} → <b>{a['rich_black_count']}</b>\n"
                f"• Hairline: {b['hairline_count']} → <b>{a['hairline_count']}</b>"
            )

        job_id = res["job_id"]
        indiv_paths = [get_job_output_file(job_id, fn) for fn in out_names]
        comb_path = get_job_output_file(job_id, res["combined_file"]) if res.get("combined_file") else None
        zip_path = get_job_output_file(job_id, res["zip_file"]) if res.get("zip_file") else None
        token = register_handoff(
            job_id,
            out_names,
            combined_file=res.get("combined_file"),
            zip_file=res.get("zip_file"),
            source_tool="krivoy",
            label="PDF Ustasi",
        )
        await wait_msg.delete()
        await send_job_outputs(
            call.message,
            caption=caption,
            individual_paths=indiv_paths,
            combined_path=comb_path,
            zip_path=zip_path,
            token=token,
            current_tool="krivoy",
        )
        await state.clear()
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


# ===========================================================================
# 3. /ramka — RAMKA O'LCHAMI (TIKISH JOYI QO'SHISH)
# ===========================================================================
async def start_ramka(event: Message | CallbackQuery, state: FSMContext) -> None:
    if event.from_user:
        cancel_user_timer(event.from_user.id)
    await state.clear()
    await state.set_state(RamkaStates.waiting_files)
    await _reply_or_edit(
        event,
        "📐 <b>Ramka O'lchami (Tikish Joyi Qo'shish)</b>\n\n"
        "📎 1 ta yoki bir nechta etiketka PDF faylini yuboring (albom, forward yoki ZIP).\n"
        "Ichki dizayn 1:1 saqlanib, faqat ramka va sahifa o'lchami o'zgaradi.",
        reply_markup=_home_kb(),
    )


def _ramka_config_kb(stitch_on: bool) -> InlineKeyboardMarkup:
    stitch_txt = "✅ Tikish chizig'i: Yoqilgan" if stitch_on else "⬜ Tikish chizig'i: O'chirilgan"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="⬆️ +10 mm yuqoriga", callback_data="ramka:p:0:10:bottom-center"),
                InlineKeyboardButton(text="⬆️ +15 mm yuqoriga", callback_data="ramka:p:0:15:bottom-center"),
            ],
            [
                InlineKeyboardButton(text="⬇️ +10 mm pastga", callback_data="ramka:p:0:10:top-center"),
                InlineKeyboardButton(text="↕️ +10/+10 mm ikki tomon", callback_data="ramka:p:0:20:center"),
            ],
            [
                InlineKeyboardButton(text="↔️ +10/+10 mm chap/o'ng", callback_data="ramka:p:20:0:center"),
            ],
            [InlineKeyboardButton(text=stitch_txt, callback_data="ramka:toggle_stitch")],
            [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
        ]
    )


def _format_ramka_text(inspect: Dict[str, Any]) -> str:
    items = inspect.get("items") or []
    lines = [f"📐 <b>Ramka O'lchami — {len(items)} ta sahifa aniqlandi:</b>"]
    for it in items[:6]:
        lines.append(f"• <code>{html.escape(str(it['label']))}</code>: <b>{it['width_mm']}×{it['height_mm']} mm</b>")
    if len(items) > 6:
        lines.append(f"<i>... va yana {len(items) - 6} ta sahifa</i>")
    lines.append(
        "\nTayyor tugmani bosing yoki aniq o'lcham yozing:\n"
        "• <code>30x135</code> (yuqoriga kengaytirish)\n"
        "• <code>30x135 top</code> (pastga kengaytirish)\n"
        "• <code>+0 +15</code> (bo'yiga +15 mm)"
    )
    return "\n".join(lines)


async def _enter_ramka_config(
    target_msg: Message,
    state: FSMContext,
    job_id: str,
    filenames: List[str],
) -> None:
    wait_msg = await target_msg.answer("🔍 Etiketka o'lchamlari o'qilmoqda...")
    try:
        inspect = await asyncio.to_thread(
            resizer_service.inspect_pdfs_for_resize,
            from_job_id=job_id,
            from_filenames=filenames,
        )
        await state.set_state(RamkaStates.configuring)
        await state.update_data(ramka_inspect=inspect, ramka_stitch=False)
        await wait_msg.edit_text(_format_ramka_text(inspect), reply_markup=_ramka_config_kb(False))
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


async def _execute_ramka(
    target_msg: Message,
    state: FSMContext,
    *,
    mode: str,
    target_w_mm: Optional[float],
    target_h_mm: Optional[float],
    delta_w_mm: float,
    delta_h_mm: float,
    anchor: str,
) -> None:
    data = await state.get_data()
    inspect = data.get("ramka_inspect")
    stitch = bool(data.get("ramka_stitch", False))
    if not inspect:
        await target_msg.answer("⚠️ Avval PDF yuklang.", reply_markup=_home_kb())
        return
    wait_msg = await target_msg.answer("⏳ Vektor ramka o'lchami o'zgartirilmoqda...")
    try:
        items_req = [
            {
                "id": it["id"],
                "file_index": it["file_index"],
                "page_index": it["page_index"],
                "filename": it["filename"],
                "stored_filename": it["stored_filename"],
                "label": it["label"],
            }
            for it in inspect["items"]
        ]
        res = await asyncio.to_thread(
            resizer_service.run_resize_job,
            source_job_id=inspect["source_job_id"],
            items=items_req,
            mode=mode,
            target_w_mm=target_w_mm,
            target_h_mm=target_h_mm,
            delta_w_mm=delta_w_mm,
            delta_h_mm=delta_h_mm,
            anchor=anchor,
            stitch_mark_enabled=stitch,
        )
        job_id = res["job_id"]
        out_names = res["resized_files"] or [res["primary_file"]]
        first = res["items"][0] if res.get("items") else {}
        extra_guides = {
            "sew_top_mm": max(0.0, float(first.get("pad_top_mm") or 0.0)),
            "sew_bottom_mm": max(0.0, float(first.get("pad_bottom_mm") or 0.0)),
            "sew_left_mm": max(0.0, float(first.get("pad_left_mm") or 0.0)),
            "sew_right_mm": max(0.0, float(first.get("pad_right_mm") or 0.0)),
            "fold_axis": "none",
        }
        token = register_handoff(
            job_id,
            out_names,
            combined_file=res.get("combined_file"),
            zip_file=res.get("zip_file"),
            source_tool="ramka",
            label="Ramka O'lchami",
            extra=extra_guides,
        )
        caption = (
            f"✅ <b>Ramka O'lchami tayyor ({res['items_count']} ta etiketka)!</b>\n"
            f"• {first.get('orig_width_mm', '?')}×{first.get('orig_height_mm', '?')} mm → "
            f"<b>{first.get('width_mm', '?')}×{first.get('height_mm', '?')} mm</b>"
        )
        await wait_msg.delete()
        await send_job_outputs(
            target_msg,
            caption=caption,
            individual_paths=[get_job_output_file(job_id, fn) for fn in out_names],
            combined_path=get_job_output_file(job_id, res["combined_file"]) if res.get("combined_file") else None,
            zip_path=get_job_output_file(job_id, res["zip_file"]) if res.get("zip_file") else None,
            token=token,
            current_tool="ramka",
        )
        await state.clear()
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


@prepress_router.message(Command("ramka", "resize"))
async def cmd_ramka(message: Message, state: FSMContext) -> None:
    await start_ramka(message, state)


@prepress_router.callback_query(F.data == "menu:ramka")
async def cb_menu_ramka(call: CallbackQuery, state: FSMContext) -> None:
    await start_ramka(call, state)


@prepress_router.message(RamkaStates.waiting_files, F.document)
async def msg_ramka_file(message: Message, state: FSMContext) -> None:
    await collect_document_into_batch(
        message,
        state,
        tool_key="ramka",
        tool_title="Ramka O'lchami",
    )


@prepress_router.callback_query(RamkaStates.configuring, F.data == "ramka:toggle_stitch")
async def cb_ramka_toggle_stitch(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    new_val = not bool(data.get("ramka_stitch", False))
    await state.update_data(ramka_stitch=new_val)
    await call.message.edit_reply_markup(reply_markup=_ramka_config_kb(new_val))
    await call.answer("Tikish chizig'i yangilandi")


@prepress_router.callback_query(RamkaStates.configuring, F.data.startswith("ramka:p:"))
async def cb_ramka_preset(call: CallbackQuery, state: FSMContext) -> None:
    _, _, dw_s, dh_s, anchor = call.data.split(":", 4)
    await call.answer()
    await _execute_ramka(
        call.message,
        state,
        mode="delta",
        target_w_mm=None,
        target_h_mm=None,
        delta_w_mm=float(dw_s),
        delta_h_mm=float(dh_s),
        anchor=anchor,
    )


@prepress_router.message(RamkaStates.configuring)
async def msg_ramka_text(message: Message, state: FSMContext) -> None:
    parsed = parse_ramka_text(message.text or "")
    if not parsed:
        await message.answer(
            "Formatni tushunmadim. Masalan: <code>30x135</code>, <code>30x135 top</code> yoki <code>+0 +15</code> deb yozing."
        )
        return
    await _execute_ramka(message, state, **parsed)


# ===========================================================================
# 4. /buklama — BUKLAMA ETIKETKA (CENTER-FOLD / LOOP-FOLD / BOOK-FOLD)
# ===========================================================================
async def start_buklama(event: Message | CallbackQuery, state: FSMContext) -> None:
    if event.from_user:
        cancel_user_timer(event.from_user.id)
    await state.clear()
    await state.set_state(BuklamaStates.waiting_files)
    await _reply_or_edit(
        event,
        "📖 <b>Buklama Etiketka (Center-Fold / Loop-Fold / Book-Fold)</b>\n\n"
        "📎 Oldi va Orqa PDF fayllarni yuboring (1 ta 2-betli PDF, 2 ta alohida PDF, albom yoki ZIP).\n"
        "Juftlar avtomatik 1+2, 3+4 tartibda birlashtiriladi.",
        reply_markup=_home_kb(),
    )


def _buklama_config_kb(sew_s: float, sew_e: float) -> InlineKeyboardMarkup:
    lbl = f"{sew_s:g}/{sew_e:g} mm"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"↕️ Pastdan buklama (+{lbl})",
                    callback_data="buk:run:vertical-bottom-fold",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"↕️ Yuqoridan buklama (+{lbl})",
                    callback_data="buk:run:vertical-top-fold",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"📖 Yonlama kitobcha (+{lbl})",
                    callback_data="buk:run:horizontal-book",
                ),
                InlineKeyboardButton(
                    text=f"🏷️ End-fold (+{lbl})",
                    callback_data="buk:run:end-fold",
                ),
            ],
            [
                InlineKeyboardButton(text="Tikish: 0 mm", callback_data="buk:sew:0:0"),
                InlineKeyboardButton(text="10 mm", callback_data="buk:sew:10:10"),
                InlineKeyboardButton(text="15 mm", callback_data="buk:sew:15:15"),
            ],
            [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
        ]
    )


def _format_buklama_text(inspect: Dict[str, Any], sew_s: float, sew_e: float) -> str:
    pages = inspect.get("pages") or []
    lines = [
        f"📖 <b>Buklama Etiketka — {len(pages)} ta sahifa aniqlandi</b>",
        f"• Tikish joyi (bosh/oxir): <b>{sew_s:g} mm / {sew_e:g} mm</b>",
    ]
    for pg in pages[:6]:
        lines.append(f"• {html.escape(str(pg['label']))} ({pg['width_mm']}×{pg['height_mm']} mm)")
    if len(pages) > 6:
        lines.append(f"<i>... va yana {len(pages) - 6} ta sahifa</i>")
    lines.append("\nBuklama turini tanlang (yoki tikish mm yozing, masalan <code>12 12</code>):")
    return "\n".join(lines)


async def _enter_buklama_config(
    target_msg: Message,
    state: FSMContext,
    job_id: str,
    filenames: List[str],
) -> None:
    wait_msg = await target_msg.answer("🔍 Buklama uchun sahifalar tekshirilmoqda...")
    try:
        inspect = await asyncio.to_thread(
            folder_service.inspect_pdfs_for_fold,
            from_job_id=job_id,
            from_filenames=filenames,
        )
        await state.set_state(BuklamaStates.configuring)
        await state.update_data(buk_inspect=inspect, buk_sew_s=10.0, buk_sew_e=10.0)
        await wait_msg.edit_text(
            _format_buklama_text(inspect, 10.0, 10.0),
            reply_markup=_buklama_config_kb(10.0, 10.0),
        )
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


@prepress_router.message(Command("buklama", "fold"))
async def cmd_buklama(message: Message, state: FSMContext) -> None:
    await start_buklama(message, state)


@prepress_router.callback_query(F.data == "menu:buklama")
async def cb_menu_buklama(call: CallbackQuery, state: FSMContext) -> None:
    await start_buklama(call, state)


@prepress_router.message(BuklamaStates.waiting_files, F.document)
async def msg_buklama_file(message: Message, state: FSMContext) -> None:
    await collect_document_into_batch(
        message,
        state,
        tool_key="buklama",
        tool_title="Buklama Etiketka",
    )


@prepress_router.callback_query(BuklamaStates.configuring, F.data.startswith("buk:sew:"))
async def cb_buklama_sew(call: CallbackQuery, state: FSMContext) -> None:
    _, _, s_str, e_str = call.data.split(":", 3)
    sew_s, sew_e = float(s_str), float(e_str)
    data = await state.get_data()
    await state.update_data(buk_sew_s=sew_s, buk_sew_e=sew_e)
    await call.message.edit_text(
        _format_buklama_text(data["buk_inspect"], sew_s, sew_e),
        reply_markup=_buklama_config_kb(sew_s, sew_e),
    )
    await call.answer(f"Tikish joyi: {sew_s:g}/{sew_e:g} mm")


@prepress_router.message(BuklamaStates.configuring)
async def msg_buklama_sew_text(message: Message, state: FSMContext) -> None:
    parsed = parse_fold_sew_text(message.text or "")
    if not parsed:
        await message.answer("Tikish joyini mm da yozing (masalan: <code>12 12</code> yoki <code>15 0</code>):")
        return
    sew_s, sew_e = parsed
    data = await state.get_data()
    await state.update_data(buk_sew_s=sew_s, buk_sew_e=sew_e)
    await message.answer(
        _format_buklama_text(data["buk_inspect"], sew_s, sew_e),
        reply_markup=_buklama_config_kb(sew_s, sew_e),
    )


@prepress_router.callback_query(BuklamaStates.configuring, F.data.startswith("buk:run:"))
async def cb_buklama_run(call: CallbackQuery, state: FSMContext) -> None:
    preset = call.data.split(":")[2]
    data = await state.get_data()
    inspect = data.get("buk_inspect")
    sew_s = float(data.get("buk_sew_s", 10.0))
    sew_e = float(data.get("buk_sew_e", 10.0))
    if not inspect:
        await call.answer("Sessiya tugagan.", show_alert=True)
        return
    await call.answer()
    wait_msg = await call.message.edit_text("⏳ Vektor buklama etiketka yig'ilmoqda...")
    try:
        pairs = build_sequential_fold_pairs(inspect["pages"], preset)
        res = await asyncio.to_thread(
            folder_service.run_fold_job,
            source_job_id=inspect["source_job_id"],
            pairs=pairs,
            preset=preset,
            sew_start_mm=sew_s,
            sew_end_mm=sew_e,
        )
        job_id = res["job_id"]
        out_names = res["folded_files"] or [res["primary_file"]]
        first = res["items"][0] if res.get("items") else {}
        guides = compute_fold_proof_guides(preset, sew_s, sew_e, end_fold_axis="horizontal")
        token = register_handoff(
            job_id,
            out_names,
            combined_file=res.get("combined_file"),
            zip_file=res.get("zip_file"),
            source_tool="buklama",
            label="Buklama Etiketka",
            extra=guides,
        )
        caption = (
            f"✅ <b>Buklama Etiketka tayyor ({res['items_count']} ta)!</b>\n"
            f"• O'lcham: <b>{first.get('width_mm', '?')}×{first.get('height_mm', '?')} mm</b>\n"
            f"• Tikish: {sew_s:g}/{sew_e:g} mm | 100% vektor"
        )
        await wait_msg.delete()
        await send_job_outputs(
            call.message,
            caption=caption,
            individual_paths=[get_job_output_file(job_id, fn) for fn in out_names],
            combined_path=get_job_output_file(job_id, res["combined_file"]) if res.get("combined_file") else None,
            zip_path=get_job_output_file(job_id, res["zip_file"]) if res.get("zip_file") else None,
            token=token,
            current_tool="buklama",
        )
        await state.clear()
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


# ===========================================================================
# 5. /bleed — BLEED & PICHOQ (AUTO-BLEED + CUTCONTOUR + DIELINE)
# ===========================================================================
async def start_bleed(event: Message | CallbackQuery, state: FSMContext) -> None:
    if event.from_user:
        cancel_user_timer(event.from_user.id)
    await state.clear()
    await state.set_state(BleedStates.waiting_files)
    await _reply_or_edit(
        event,
        "✂️ <b>Bleed & Pichoq (Avto-Bleed, CutContour, Teshik)</b>\n\n"
        "📎 1 ta yoki bir nechta dizayn PDF faylini yuboring (albom, forward yoki ZIP).\n"
        "Bosmaga tayyor bleed PDF va alohida toza <code>dieline.pdf</code> yaratiladi.",
        reply_markup=_home_kb(),
    )


async def _enter_bleed_config(
    target_msg: Message,
    state: FSMContext,
    job_id: str,
    filenames: List[str],
) -> None:
    wait_msg = await target_msg.answer("🔍 TrimBox va chet ranglari aniqlanmoqda...")
    try:
        inspect = await asyncio.to_thread(
            bleed_dieline_service.inspect_pdfs_for_bleed,
            from_job_id=job_id,
            from_filenames=filenames,
        )
        first = inspect["items"][0]
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="✅ 2 mm Bleed + CutContour + Pichoq", callback_data="bld:2:0:0")],
                [InlineKeyboardButton(text="✅ 3 mm Bleed + CutContour + Pichoq", callback_data="bld:3:0:0")],
                [InlineKeyboardButton(text="🏷️ Birka: 2 mm + 4 mm teshik + Pichoq", callback_data="bld:2:4:0")],
                [InlineKeyboardButton(text="⭕ Dumaloq burchak: 2 mm + R3 mm", callback_data="bld:2:0:3")],
                [InlineKeyboardButton(text="✂️ Faqat CutContour (Bleed 0 mm)", callback_data="bld:0:0:0")],
                [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
            ]
        )
        await state.set_state(BleedStates.configuring)
        await state.update_data(bleed_inspect=inspect)
        await wait_msg.edit_text(
            f"✂️ <b>Bleed & Pichoq — {inspect['total_pages']} ta sahifa</b>\n"
            f"• Trim o'lchami: <b>{first['trim_w_mm']}×{first['trim_h_mm']} mm</b>\n"
            f"• Mavjud bleed: {first['existing_bleed_mm']} mm | Chet rangi: <code>{first['edge_color_hex']}</code>\n\n"
            f"Kerakli rejimni tanlang:",
            reply_markup=kb,
        )
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


@prepress_router.message(Command("bleed", "pichoq"))
async def cmd_bleed(message: Message, state: FSMContext) -> None:
    await start_bleed(message, state)


@prepress_router.callback_query(F.data == "menu:bleed")
async def cb_menu_bleed(call: CallbackQuery, state: FSMContext) -> None:
    await start_bleed(call, state)


@prepress_router.message(BleedStates.waiting_files, F.document)
async def msg_bleed_file(message: Message, state: FSMContext) -> None:
    await collect_document_into_batch(
        message,
        state,
        tool_key="bleed",
        tool_title="Bleed & Pichoq",
    )


@prepress_router.callback_query(BleedStates.configuring, F.data.startswith("bld:"))
async def cb_bleed_run(call: CallbackQuery, state: FSMContext) -> None:
    _, b_str, hole_str, rad_str = call.data.split(":", 3)
    b_mm = float(b_str)
    hole_mm = float(hole_str)
    rad_mm = float(rad_str)
    data = await state.get_data()
    inspect = data.get("bleed_inspect")
    if not inspect:
        await call.answer("Sessiya tugagan.", show_alert=True)
        return
    await call.answer()
    wait_msg = await call.message.edit_text("⏳ Bleed va CutContour pichoq yaratilmoqda...")
    try:
        res = await asyncio.to_thread(
            bleed_dieline_service.run_bleed_dieline_job,
            source_job_id=inspect["source_job_id"],
            bleed_mode="none" if b_mm <= 0 else "edge_clamp",
            bleed_top_mm=b_mm,
            bleed_bottom_mm=b_mm,
            bleed_left_mm=b_mm,
            bleed_right_mm=b_mm,
            cut_enabled=True,
            corner_radius_mm=rad_mm,
            include_cutcontour_on_design=True,
            export_separate_dieline=True,
            hole_enabled=hole_mm > 0,
            hole_diameter_mm=hole_mm if hole_mm > 0 else 4.0,
        )
        job_id = res["job_id"]
        design_names = res["design_files"] or [res["primary_file"]]
        dieline_names = res.get("dieline_files") or []
        # Send both design PDFs and dieline PDF(s) to the user
        all_to_send = list(design_names) + list(dieline_names)
        token = register_handoff(
            job_id,
            design_names,
            dieline_filename=res.get("primary_dieline_file"),
            combined_file=res.get("combined_design_file"),
            zip_file=res.get("zip_file"),
            source_tool="bleed",
            label="Bleed & Pichoq",
            extra={"trim_w_mm": res["trim_w_mm"], "trim_h_mm": res["trim_h_mm"]},
        )
        caption = (
            f"✅ <b>Bleed & Pichoq tayyor ({res['items_count']} ta dizayn)!</b>\n"
            f"• Trim: <b>{res['trim_w_mm']}×{res['trim_h_mm']} mm</b> | Bleed: <b>{b_mm:g} mm</b>\n"
            f"• Alohida pichoq (<code>dieline.pdf</code>): <b>{len(dieline_names)} ta</b>"
        )
        await wait_msg.delete()
        await send_job_outputs(
            call.message,
            caption=caption,
            individual_paths=[get_job_output_file(job_id, fn) for fn in all_to_send],
            combined_path=get_job_output_file(job_id, res["combined_design_file"]) if res.get("combined_design_file") else None,
            zip_path=get_job_output_file(job_id, res["zip_file"]) if res.get("zip_file") else None,
            token=token,
            current_tool="bleed",
            has_dieline=bool(res.get("primary_dieline_file")),
        )
        await state.clear()
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


# ===========================================================================
# 6. /rang — RANG USTASI (TEZKOR RANG AUDITI + K100 + PLYONKALAR)
# ===========================================================================
async def start_rang(event: Message | CallbackQuery, state: FSMContext) -> None:
    if event.from_user:
        cancel_user_timer(event.from_user.id)
    await state.clear()
    await state.set_state(RangStates.waiting_files)
    await _reply_or_edit(
        event,
        "🎨 <b>Rang Ustasi (Ranglar Soni Auditi, K100 va Klişe Plyonka)</b>\n\n"
        "📎 1 ta yoki bir nechta PDF faylni yuboring (albom, forward yoki ZIP).\n"
        "Har bir fayldagi aniq ranglar soni va CMYK/Spot tarkibi ko'rsatiladi.",
        reply_markup=_home_kb(),
    )


async def _enter_rang_actions(
    target_msg: Message,
    state: FSMContext,
    job_id: str,
    filenames: List[str],
) -> None:
    wait_msg = await target_msg.answer("🔍 Vektor ranglar tahlil qilinmoqda...")
    try:
        inspections: List[Dict[str, Any]] = []
        lines = [f"🎨 <b>Rang Auditi ({len(filenames)} ta fayl):</b>"]
        for fn in filenames:
            ins = await asyncio.to_thread(
                color_studio_service.inspect_pdf_for_colors,
                from_job_id=job_id,
                from_filename=fn,
            )
            inspections.append(ins)
            cols = ins["colors"]
            col_summary = ", ".join(
                f"{c['name'].split(' (')[0]} ({c['hex']})" for c in cols[:5]
            ) or "rang topilmadi"
            if len(cols) > 5:
                col_summary += f" +{len(cols) - 5}"
            lines.append(
                f"\n📄 <code>{html.escape(ins['filename'])}</code> — <b>{len(cols)} ta rang</b> "
                f"({ins['width_mm']}×{ins['height_mm']} mm)\n   {html.escape(col_summary)}"
            )

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⚫ Barcha qoralarni 1 ta K100 qilish", callback_data="rang:k100")],
                [InlineKeyboardButton(text="🎞️ Har rangni 100% Qora Plyonkaga ajratish", callback_data="rang:plates")],
                [InlineKeyboardButton(text="🪞 Plyonka (Oyna/Mirror X + Krestlar)", callback_data="rang:mirror")],
                [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
            ]
        )
        await state.set_state(RangStates.choosing_action)
        await state.update_data(rang_inspections=inspections)
        await wait_msg.edit_text("\n".join(lines)[:4000], reply_markup=kb)
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


@prepress_router.message(Command("rang", "color"))
async def cmd_rang(message: Message, state: FSMContext) -> None:
    await start_rang(message, state)


@prepress_router.callback_query(F.data == "menu:rang")
async def cb_menu_rang(call: CallbackQuery, state: FSMContext) -> None:
    await start_rang(call, state)


@prepress_router.message(RangStates.waiting_files, F.document)
async def msg_rang_file(message: Message, state: FSMContext) -> None:
    await collect_document_into_batch(
        message,
        state,
        tool_key="rang",
        tool_title="Rang Ustasi",
    )


@prepress_router.callback_query(RangStates.choosing_action, F.data.startswith("rang:"))
async def cb_rang_run(call: CallbackQuery, state: FSMContext) -> None:
    mode = call.data.split(":")[1]
    data = await state.get_data()
    inspections: List[Dict[str, Any]] = data.get("rang_inspections") or []
    if not inspections:
        await call.answer("Sessiya tugagan.", show_alert=True)
        return
    await call.answer()
    wait_msg = await call.message.edit_text("⏳ Ranglar qayta ishlanmoqda...")

    try:
        # Collect results across 1 or multiple PDFs into a unified output job when >1 file
        if len(inspections) == 1:
            ins = inspections[0]
            actions = [
                {
                    "id": c["id"],
                    "rgb": c["rgb"],
                    "spot_name": c.get("spot_name"),
                    "action": "replace" if (mode == "k100" and c.get("is_black_like")) else "keep",
                    "target_pure_k100": bool(mode == "k100" and c.get("is_black_like")),
                }
                for c in ins["colors"]
            ]
            res = await asyncio.to_thread(
                color_studio_service.run_color_studio_job,
                source_job_id=ins["source_job_id"],
                actions=actions,
                export_plates=mode in ("plates", "mirror"),
                mirror_x=mode == "mirror",
                registration_marks=mode == "mirror",
            )
            out_job_id = res["job_id"]
            if mode == "k100":
                out_names = [res["remapped_file"]]
            else:
                out_names = res["plate_files"] or [res["remapped_file"]]
            comb_name = res.get("combined_plates_file") if mode != "k100" else None
            zip_name = res.get("zip_file")
            handoff_names = [res["remapped_file"]]
            caption = (
                f"✅ <b>Rang Ustasi tayyor!</b>\n"
                f"• Yakuniy ranglar: <b>{len(res['final_colors'])} ta</b>"
                + (f" | Plyonkalar: <b>{res['plates_count']} ta</b>" if res["plates_count"] else "")
            )
        else:
            out_job_id, out_job_dir = create_job("tg_rang_batch")
            out_dir = out_job_dir / "outputs"
            out_names = []
            handoff_names = []
            for idx, ins in enumerate(inspections, start=1):
                actions = [
                    {
                        "id": c["id"],
                        "rgb": c["rgb"],
                        "spot_name": c.get("spot_name"),
                        "action": "replace" if (mode == "k100" and c.get("is_black_like")) else "keep",
                        "target_pure_k100": bool(mode == "k100" and c.get("is_black_like")),
                    }
                    for c in ins["colors"]
                ]
                res = await asyncio.to_thread(
                    color_studio_service.run_color_studio_job,
                    source_job_id=ins["source_job_id"],
                    actions=actions,
                    export_plates=mode in ("plates", "mirror"),
                    mirror_x=mode == "mirror",
                    registration_marks=mode == "mirror",
                )
                rem_src = get_job_output_file(res["job_id"], res["remapped_file"])
                rem_dst_name = f"{idx:02d}_{rem_src.name}"
                (out_dir / rem_dst_name).write_bytes(rem_src.read_bytes())
                handoff_names.append(rem_dst_name)
                if mode == "k100":
                    out_names.append(rem_dst_name)
                else:
                    for pf in (res["plate_files"] or [res["remapped_file"]]):
                        psrc = get_job_output_file(res["job_id"], pf)
                        pdst_name = f"{idx:02d}_{psrc.name}"
                        (out_dir / pdst_name).write_bytes(psrc.read_bytes())
                        out_names.append(pdst_name)
            comb_name = None
            zip_name = bundle_job_outputs_zip(out_job_id, out_names).name if len(out_names) > 1 else None
            caption = f"✅ <b>Rang Ustasi ({len(inspections)} ta fayl) tayyor!</b>\n• Chiqish fayllari: <b>{len(out_names)} ta</b>"

        token = register_handoff(
            out_job_id,
            handoff_names,
            zip_file=zip_name,
            source_tool="rang",
            label="Rang Ustasi",
        )
        await wait_msg.delete()
        await send_job_outputs(
            call.message,
            caption=caption,
            individual_paths=[get_job_output_file(out_job_id, fn) for fn in out_names],
            combined_path=get_job_output_file(out_job_id, comb_name) if comb_name else None,
            zip_path=get_job_output_file(out_job_id, zip_name) if zip_name else None,
            token=token,
            current_tool="rang",
        )
        await state.clear()
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


# ===========================================================================
# 7. /vdp — TEZKOR RAZMER & SHTRIXKOD ({{TAG}} SHABLON + EXCEL/CSV)
# ===========================================================================
async def start_vdp(event: Message | CallbackQuery, state: FSMContext) -> None:
    if event.from_user:
        cancel_user_timer(event.from_user.id)
    await state.clear()
    await state.set_state(VdpStates.waiting_template)
    await _reply_or_edit(
        event,
        "📊 <b>Razmer & Shtrixkod (Tezkor VDP)</b>\n\n"
        "1/2 — Ichida <code>{{SIZE}}</code>, <code>{{ART}}</code>, <code>{{EAN13}}</code> kabi teglar bo'lgan "
        "<b>shablon PDF</b> faylini yuboring.\n"
        "<i>(Tegsiz PDF da zona chizish uchun Web Ilovadan foydalaning.)</i>",
        reply_markup=_home_kb(),
    )


async def _inspect_vdp_template_and_prompt(
    target_msg: Message,
    state: FSMContext,
    *,
    uploaded_file: Optional[tuple[str, bytes]] = None,
    from_job_id: Optional[str] = None,
    from_filename: Optional[str] = None,
) -> None:
    wait_msg = await target_msg.answer("🔍 Shablon PDF da {{TAG}} maydonlari qidirilmoqda...")
    try:
        inspect = await asyncio.to_thread(
            vdp_service.inspect_template_for_vdp,
            uploaded_file=uploaded_file,
            from_job_id=from_job_id,
            from_filename=from_filename,
        )
        fields = inspect.get("detected_fields") or []
        if not fields:
            rows: List[List[InlineKeyboardButton]] = []
            if PUBLIC_URL.startswith("https://"):
                rows.append([InlineKeyboardButton(text="🌐 Web Ilovada Zona Chizish", web_app=WebAppInfo(url=PUBLIC_URL))])
            rows.append([InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")])
            await wait_msg.edit_text(
                f"ℹ️ <code>{html.escape(inspect['filename'])}</code> ({inspect['width_mm']}×{inspect['height_mm']} mm) "
                f"ichida <code>{{{{TAG}}}}</code> ko'rinishidagi o'zgaruvchi teglar topilmadi.\n\n"
                f"Tayyor PDF ustida sichqoncha bilan zona chizish uchun <b>Web Ilova → Razmer & Shtrixkod</b> bo'limidan foydalaning "
                f"yoki <code>{{{{SIZE}}}}</code> tegli shablon yuboring.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
            return

        cols = [str(f.get("column") or f.get("name")) for f in fields]
        await state.set_state(VdpStates.waiting_data)
        await state.update_data(vdp_inspect=inspect, vdp_columns=cols)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📥 Namuna Excel (.xlsx) yuklab olish", callback_data="vdp:sample")],
                [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="menu:home")],
            ]
        )
        tags_str = ", ".join(f"<code>{{{{{c}}}}}</code>" for c in cols)
        await wait_msg.edit_text(
            f"✅ <b>Shablon tayyor:</b> <code>{html.escape(inspect['filename'])}</code> "
            f"({inspect['width_mm']}×{inspect['height_mm']} mm)\n"
            f"• Topilgan maydonlar ({len(fields)} ta): {tags_str}\n\n"
            f"2/2 — Endi <b>.xlsx</b> yoki <b>.csv</b> ma'lumotlar faylini yuboring:",
            reply_markup=kb,
        )
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


@prepress_router.message(Command("vdp", "razmer"))
async def cmd_vdp(message: Message, state: FSMContext) -> None:
    await start_vdp(message, state)


@prepress_router.callback_query(F.data == "menu:vdp")
async def cb_menu_vdp(call: CallbackQuery, state: FSMContext) -> None:
    await start_vdp(call, state)


@prepress_router.message(VdpStates.waiting_template, F.document)
async def msg_vdp_template(message: Message, state: FSMContext) -> None:
    doc = message.document
    if not (doc.file_name or "").lower().endswith(".pdf"):
        await message.answer("Iltimos, shablon sifatida .pdf fayl yuboring.")
        return
    buf = io.BytesIO()
    await message.bot.download(doc, destination=buf)
    await _inspect_vdp_template_and_prompt(
        message,
        state,
        uploaded_file=(doc.file_name, buf.getvalue()),
    )


@prepress_router.callback_query(VdpStates.waiting_data, F.data == "vdp:sample")
async def cb_vdp_sample(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    cols = list(dict.fromkeys((data.get("vdp_columns") or ["SIZE", "ART", "EAN13"]) + ["QTY"]))
    await call.answer("Namuna Excel tayyorlanmoqda...")
    xlsx_bytes = await asyncio.to_thread(vdp_service.export_vdp_sample_xlsx, cols)
    await call.message.answer_document(
        BufferedInputFile(xlsx_bytes, filename="printgoo_vdp_shablon.xlsx"),
        caption="📥 Shu Excel faylni to'ldirib botga qayta yuboring.",
    )


@prepress_router.message(VdpStates.waiting_data, F.document)
async def msg_vdp_data(message: Message, state: FSMContext) -> None:
    doc = message.document
    fname = (doc.file_name or "").lower()
    if not (fname.endswith(".xlsx") or fname.endswith(".csv") or fname.endswith(".tsv")):
        await message.answer("Iltimos, .xlsx yoki .csv fayl yuboring.")
        return
    data = await state.get_data()
    inspect = data.get("vdp_inspect")
    if not inspect:
        await message.answer("⚠️ Avval shablon PDF yuboring.", reply_markup=_home_kb())
        return
    wait_msg = await message.answer("⏳ Excel/CSV o'qilib, vektor etiketkalar yaratilmoqda...")
    try:
        buf = io.BytesIO()
        await message.bot.download(doc, destination=buf)
        parsed = await asyncio.to_thread(vdp_service.parse_vdp_data_upload, doc.file_name, buf.getvalue())
        res = await asyncio.to_thread(
            vdp_service.run_vdp_job,
            source_job_id=inspect["source_job_id"],
            fields=inspect["detected_fields"],
            rows=parsed["rows"],
            output_mode="unique",
        )
        job_id = res["job_id"]
        out_names = res["row_files"] or [res["primary_file"]]
        token = register_handoff(
            job_id,
            out_names,
            combined_file=res.get("combined_file"),
            zip_file=res.get("zip_file"),
            source_tool="vdp",
            label=f"VDP ({res['rows_count']} variant)",
        )
        caption = (
            f"✅ <b>VDP tayyor — {res['rows_count']} ta variant ({res['total_pages']} bet)!</b>\n"
            f"• 100% vektor PDF + shtrix-kodlar"
        )
        await wait_msg.delete()
        await send_job_outputs(
            message,
            caption=caption,
            individual_paths=[get_job_output_file(job_id, fn) for fn in out_names],
            combined_path=get_job_output_file(job_id, res["combined_file"]) if res.get("combined_file") else None,
            zip_path=get_job_output_file(job_id, res["zip_file"]) if res.get("zip_file") else None,
            token=token,
            current_tool="vdp",
        )
        await state.clear()
    except Exception as exc:
        await wait_msg.edit_text(f"❌ Xatolik: {html.escape(str(exc))}", reply_markup=_home_kb())


# ===========================================================================
# SHARED MULTI-FILE BATCH CONTROLS (batch:done|pop|clear:<tool>)
# ===========================================================================
_TOOL_TITLES: Dict[str, str] = {
    "proof": "Tasdiqlash Blankasi",
    "krivoy": "PDF Ustasi",
    "ramka": "Ramka O'lchami",
    "buklama": "Buklama Etiketka",
    "bleed": "Bleed & Pichoq",
    "rang": "Rang Ustasi",
    "val": "Stiker Val Montaji",
    "varaq": "Varaq Montaji",
}


@prepress_router.callback_query(F.data.startswith("batch:pop:"))
async def cb_batch_pop(call: CallbackQuery, state: FSMContext) -> None:
    tool_key = call.data.split(":")[2]
    await pop_last_batch_file(
        call,
        state,
        tool_key=tool_key,
        tool_title=_TOOL_TITLES.get(tool_key, "PDF"),
    )


@prepress_router.callback_query(F.data.startswith("batch:clear:"))
async def cb_batch_clear(call: CallbackQuery, state: FSMContext) -> None:
    tool_key = call.data.split(":")[2]
    await clear_batch_files(
        call,
        state,
        tool_key=tool_key,
        tool_title=_TOOL_TITLES.get(tool_key, "PDF"),
    )


@prepress_router.callback_query(F.data.startswith("batch:done:"))
async def cb_batch_done(call: CallbackQuery, state: FSMContext) -> None:
    tool_key = call.data.split(":")[2]
    if call.from_user:
        cancel_user_timer(call.from_user.id)
    data = await state.get_data()
    job_id, filenames = _extract_batch_filenames(data)
    if not job_id or not filenames:
        await call.answer("Avval kamida 1 ta PDF yuboring.", show_alert=True)
        return
    await call.answer()

    if tool_key == "proof":
        await _enter_proof_configure(call.message, state, job_id, filenames)
    elif tool_key == "krivoy":
        await _enter_krivoy_actions(call.message, state, job_id, filenames)
    elif tool_key == "ramka":
        await _enter_ramka_config(call.message, state, job_id, filenames)
    elif tool_key == "buklama":
        await _enter_buklama_config(call.message, state, job_id, filenames)
    elif tool_key == "bleed":
        await _enter_bleed_config(call.message, state, job_id, filenames)
    elif tool_key == "rang":
        await _enter_rang_actions(call.message, state, job_id, filenames)
    elif tool_key == "val":
        from bot.handlers import enter_label_imp_from_files

        await enter_label_imp_from_files(call.message, state, job_id, filenames)
    elif tool_key == "varaq":
        from bot.handlers import enter_print_imp_from_files

        await enter_print_imp_from_files(call.message, state, job_id, filenames)


# ===========================================================================
# ON-DEMAND ALL-FILES SENDER (send:all:<token>)
# ===========================================================================
@prepress_router.callback_query(F.data.startswith("send:all:"))
async def cb_send_all(call: CallbackQuery) -> None:
    token = call.data.split(":", 2)[2]
    await send_all_individual_by_token(call, token)


# ===========================================================================
# UNIVERSAL 1-CLICK TOOL-TO-TOOL HANDOFF DISPATCHER (go:<target>:<token>)
# ===========================================================================
@prepress_router.callback_query(F.data.startswith("go:"))
async def cb_universal_handoff(call: CallbackQuery, state: FSMContext) -> None:
    parts = call.data.split(":", 2)
    if len(parts) != 3:
        await call.answer("Noto'g'ri buyruq.", show_alert=True)
        return
    _, target, token = parts
    payload = resolve_handoff(token)
    if not payload:
        await call.answer("Fayllar muddati tugagan (TTL). Qaytadan yuklang.", show_alert=True)
        return

    job_id = str(payload["job_id"])
    filenames = list(payload.get("filenames") or [])
    if not filenames and payload.get("combined_file"):
        filenames = [str(payload["combined_file"])]
    if not filenames:
        await call.answer("O'tkazish uchun PDF topilmadi.", show_alert=True)
        return

    await call.answer("Keyingi utilitga o'tkazilmoqda...")
    await state.clear()
    extra = payload.get("extra") or {}

    if target == "proof":
        await _enter_proof_configure(call.message, state, job_id, filenames, extra=extra)
    elif target == "krivoy":
        await _enter_krivoy_actions(call.message, state, job_id, filenames)
    elif target == "ramka":
        await _enter_ramka_config(call.message, state, job_id, filenames)
    elif target == "buklama":
        await _enter_buklama_config(call.message, state, job_id, filenames)
    elif target == "bleed":
        await _enter_bleed_config(call.message, state, job_id, filenames)
    elif target == "rang":
        await _enter_rang_actions(call.message, state, job_id, filenames)
    elif target == "vdp":
        await _inspect_vdp_template_and_prompt(
            call.message,
            state,
            from_job_id=job_id,
            from_filename=filenames[0],
        )
    elif target == "val":
        from bot.handlers import enter_label_imp_from_files

        # Prefer combined multi-page PDF if present, else pass all individual PDFs
        val_files = [str(payload["combined_file"])] if payload.get("combined_file") else filenames
        await enter_label_imp_from_files(call.message, state, job_id, val_files)
    elif target == "varaq":
        from bot.handlers import enter_print_imp_from_files

        await enter_print_imp_from_files(
            call.message,
            state,
            job_id,
            filenames,
            dieline_filename=payload.get("dieline_filename"),
        )
    else:
        await call.message.answer(f"⚠️ Noma'lum utilit: {html.escape(target)}", reply_markup=_home_kb())
