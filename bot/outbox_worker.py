"""Background outbox worker inside the Telegram Bot container.

Polls ``data/tg_bridge/outbox/pending/`` for jobs queued by the Web UI
(both 1-click manual sends and async task completions) and delivers them
using the shared ``bot.delivery`` helpers + 1-click handoff keyboards.
"""

from __future__ import annotations

import asyncio
import html
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from app.corel_converter import build_cdr_bundle_zip
from app.jobs import get_job_dir, get_job_output_file, load_job_meta
from app.telegram_bridge import (
    claim_next_pending_deliveries,
    complete_delivery,
    recover_stale_processing,
    write_bot_heartbeat,
)
from bot.delivery import BotChatTarget, send_job_outputs, send_proof_outputs
from bot.handoff_store import register_handoff

logger = logging.getLogger("printhub.bot.outbox")

POLL_INTERVAL_SEC = 1.0
HEARTBEAT_INTERVAL_SEC = 30.0
RECOVER_INTERVAL_SEC = 120.0

TOOL_META_MAP: Dict[str, tuple[str, str]] = {
    "vcraft": ("ai", "AI Dizayn"),
    "vcraft_editor": ("ai", "VectorCraft Web"),
    "vcraft_term": ("ai", "AI Terminal"),
    "claude_design": ("ai", "AI Dizayn"),
    "label_imp": ("val", "Val Montaji"),
    "print_imp": ("varaq", "Varaq Montaji"),
    "proof": ("proof", "Tasdiqlash Blankasi"),
    "sela": ("sela", "Sela Etiketka"),
    "vdp": ("vdp", "Razmer & Shtrixkod (VDP)"),
    "bleed": ("bleed", "Bleed & Pichoq"),
    "bleed_dieline": ("bleed", "Bleed & Pichoq"),
    "color_studio": ("rang", "Rang Ustasi"),
    "pdf_prep": ("krivoy", "PDF Ustasi"),
    "pdf_prep_fix": ("krivoy", "PDF Ustasi (Krivoy)"),
    "pdf_prep_org": ("krivoy", "PDF Ustasi (Sahifa)"),
    "resizer": ("ramka", "Ramka O'lchami"),
    "folder": ("buklama", "Buklama Etiketka"),
    "extractor": ("extractor", "Dizayn Ajratish"),
}


@dataclass
class JobDeliverySpec:
    bot_tool: str
    label: str
    caption: str
    is_proof: bool = False
    proof_png_files: List[str] = field(default_factory=list)
    proof_pdf_file: Optional[str] = None
    vectorcraft_file: Optional[str] = None
    send_filenames: List[str] = field(default_factory=list)
    handoff_filenames: List[str] = field(default_factory=list)
    dieline_filename: Optional[str] = None
    combined_file: Optional[str] = None
    zip_file: Optional[str] = None
    allow_cdr: bool = True
    extra: Dict[str, Any] = field(default_factory=dict)


def _existing_output_names(job_id: str, candidates: Sequence[Optional[str]]) -> List[str]:
    out: List[str] = []
    for fn in candidates:
        if not fn:
            continue
        safe = Path(str(fn)).name
        if safe in out:
            continue
        try:
            get_job_output_file(job_id, safe)
            out.append(safe)
        except FileNotFoundError:
            continue
    return out


def _scan_output_files(job_id: str) -> tuple[List[str], List[str], Optional[str]]:
    """Fallback directory scan for jobs whose meta.json has minimal fields."""
    out_dir = get_job_dir(job_id) / "outputs"
    pdfs: List[str] = []
    vcrafts: List[str] = []
    zip_name: Optional[str] = None
    if not out_dir.is_dir():
        return pdfs, vcrafts, zip_name
    for p in sorted(out_dir.iterdir()):
        if not p.is_file():
            continue
        low = p.name.lower()
        if low.endswith("_thumb.png") or low.endswith("_preview.png"):
            continue
        if low.endswith(".pdf"):
            pdfs.append(p.name)
        elif low.endswith(".vectorcraft"):
            vcrafts.append(p.name)
        elif low.endswith(".zip") and not zip_name:
            zip_name = p.name
    return pdfs, vcrafts, zip_name


def resolve_job_delivery_spec(
    job_id: str,
    meta: Dict[str, Any],
    *,
    requested_filenames: Optional[Sequence[str]] = None,
    title_override: str = "",
    note: str = "",
    source: str = "web_manual",
) -> JobDeliverySpec:
    """Resolve output files, caption, and handoff metadata for any PrintHub job."""
    raw_tool = str(meta.get("tool") or job_id.split("_")[0]).strip()
    bot_tool, default_label = TOOL_META_MAP.get(raw_tool, ("ai", raw_tool or "PrintGoo"))
    label = (title_override or default_label).strip()

    source_badge = (
        "🔔 <b>Kompyuterdagi topshiriq tayyor!</b>"
        if source == "web_async"
        else "💻 <b>Kompyuterdan yuborildi</b>"
    )
    header_lines = [f"{source_badge} — <b>{html.escape(label)}</b>"]
    if note:
        header_lines.append(f"📝 <i>{html.escape(note)}</i>")

    scanned_pdfs, scanned_vcrafts, scanned_zip = _scan_output_files(job_id)
    zip_candidates = _existing_output_names(job_id, [meta.get("zip_file"), scanned_zip])
    zip_file = zip_candidates[0] if zip_candidates else None

    # Special case: Client Proof Sheet (unless user explicitly requested specific files)
    if raw_tool == "proof" and not requested_filenames:
        pdf_file = meta.get("pdf_file") or (scanned_pdfs[0] if scanned_pdfs else None)
        png_files = _existing_output_names(job_id, meta.get("png_files") or [])
        if pdf_file and _existing_output_names(job_id, [pdf_file]):
            sheet_count = meta.get("sheet_count") or max(1, len(png_files))
            lang = str(meta.get("language") or "uz").upper()
            header_lines.append(
                f"• Varaqlar: <b>{sheet_count} ta A4</b> ({lang})\n"
                f"• Yuqoridagi 200 DPI PNG rasmni mijozga darhol <b>Forward</b> qilishingiz mumkin."
            )
            return JobDeliverySpec(
                bot_tool="proof",
                label=label,
                caption="\n".join(header_lines),
                is_proof=True,
                proof_png_files=png_files,
                proof_pdf_file=Path(str(pdf_file)).name,
                send_filenames=[Path(str(pdf_file)).name],
                handoff_filenames=[Path(str(pdf_file)).name],
                zip_file=zip_file,
                allow_cdr=False,
            )

    # Explicit file selection from Web UI
    if requested_filenames:
        chosen = _existing_output_names(job_id, requested_filenames)
        if not chosen:
            raise FileNotFoundError("Tanlangan chiqish fayllari topilmadi.")
        pdf_chosen = [f for f in chosen if f.lower().endswith(".pdf")]
        return JobDeliverySpec(
            bot_tool=bot_tool,
            label=label,
            caption="\n".join(header_lines + [f"• Fayllar: <b>{len(chosen)} ta</b>"]),
            send_filenames=chosen,
            handoff_filenames=pdf_chosen or chosen,
            zip_file=zip_file if len(chosen) > 1 else None,
            allow_cdr=bool(pdf_chosen),
        )

    # Tool-specific defaults
    send_files: List[str] = []
    handoff_files: List[str] = []
    combined_file: Optional[str] = None
    dieline_file: Optional[str] = None
    vectorcraft_file: Optional[str] = None
    extra: Dict[str, Any] = {}

    if raw_tool in ("vcraft", "vcraft_editor", "vcraft_term", "claude_design"):
        send_files = scanned_pdfs
        handoff_files = list(scanned_pdfs)
        if scanned_vcrafts and len(scanned_pdfs) <= 1:
            vectorcraft_file = scanned_vcrafts[0]
        dur = meta.get("duration_sec")
        if dur:
            header_lines.append(f"• Natija: <b>{len(send_files)} ta PDF</b> ({dur} s)")
        elif send_files:
            header_lines.append(f"• Natija: <b>{len(send_files)} ta PDF</b>")
        reply = str(meta.get("assistant_reply") or "").strip()
        if reply:
            short_reply = reply[:500] + ("..." if len(reply) > 500 else "")
            header_lines.append(f"\n💬 <b>Claude hisoboti:</b>\n{html.escape(short_reply)}")
    elif raw_tool == "label_imp":
        raw_out = [f["filename"] for f in (meta.get("output_files") or []) if isinstance(f, dict) and f.get("filename")]
        send_files = _existing_output_names(job_id, raw_out or scanned_pdfs)
        handoff_files = [f for f in send_files if f.lower().endswith(".pdf")]
        designs = meta.get("designs") or []
        for d in designs[:5]:
            header_lines.append(
                f"• {html.escape(str(d.get('design_name') or 'Stiker'))}: "
                f"<b>{d.get('gear')} val</b> ({d.get('copies')}x)"
            )
        if len(designs) > 5:
            header_lines.append(f"<i>... jami {len(designs)} ta dizayn</i>")
        if meta.get("converted_to_curves"):
            header_lines.append("• Shriftlar: <b>Krivoy</b>")
    elif raw_tool == "print_imp":
        raw_out = [f["filename"] for f in (meta.get("output_files") or []) if isinstance(f, dict) and f.get("filename")]
        send_files = _existing_output_names(job_id, raw_out or scanned_pdfs)
        handoff_files = [f for f in send_files if f.lower().endswith(".pdf")]
        cols, rows = meta.get("cols"), meta.get("rows")
        if cols and rows:
            header_lines.append(
                f"• Qolip: <b>{cols}×{rows} ({meta.get('items_per_sheet', cols * rows)} dona/list)</b>"
            )
        if meta.get("calculated_sheets"):
            header_lines.append(f"• Bosiladigan listlar: <b>{meta['calculated_sheets']} list</b>")
    elif raw_tool in ("bleed", "bleed_dieline"):
        design_names = _existing_output_names(job_id, meta.get("design_files") or [meta.get("primary_file")])
        dieline_names = _existing_output_names(job_id, meta.get("dieline_files") or [])
        send_files = list(design_names) + [f for f in dieline_names if f not in design_names]
        handoff_files = design_names or send_files
        dieline_file = dieline_names[0] if dieline_names else None
        comb = _existing_output_names(job_id, [meta.get("combined_design_file")])
        combined_file = comb[0] if comb else None
        if meta.get("trim_w_mm") and meta.get("trim_h_mm"):
            header_lines.append(f"• Trim: <b>{meta['trim_w_mm']}×{meta['trim_h_mm']} mm</b>")
            extra = {"trim_w_mm": meta["trim_w_mm"], "trim_h_mm": meta["trim_h_mm"]}
        if dieline_names:
            header_lines.append(f"• Alohida pichoq (<code>dieline.pdf</code>): <b>{len(dieline_names)} ta</b>")
    elif raw_tool == "vdp":
        send_files = _existing_output_names(job_id, meta.get("row_files") or [meta.get("primary_file")])
        handoff_files = list(send_files)
        comb = _existing_output_names(job_id, [meta.get("combined_file")])
        combined_file = comb[0] if comb else None
        header_lines.append(
            f"• Variantlar: <b>{meta.get('rows_count', len(send_files))} ta</b> "
            f"({meta.get('total_pages', len(send_files))} bet)"
        )
    elif raw_tool in ("pdf_prep_fix", "pdf_prep_org", "pdf_prep"):
        send_files = _existing_output_names(
            job_id,
            meta.get("fixed_files") or meta.get("split_files") or [meta.get("primary_file")],
        )
        handoff_files = list(send_files)
        comb = _existing_output_names(job_id, [meta.get("combined_file")])
        combined_file = comb[0] if comb else None
        if raw_tool == "pdf_prep_fix" and meta.get("summary_before") and meta.get("summary_after"):
            b, a = meta["summary_before"], meta["summary_after"]
            header_lines.append(
                f"• Shriftlar: {b.get('fonts_count', 0)} → <b>{a.get('fonts_count', 0)}</b> | "
                f"RGB: {b.get('rgb_objects_count', 0)} → <b>{a.get('rgb_objects_count', 0)}</b>"
            )
        elif meta.get("total_output_pages"):
            header_lines.append(f"• Jami sahifalar: <b>{meta['total_output_pages']} bet</b>")
    elif raw_tool == "color_studio":
        plates = _existing_output_names(job_id, meta.get("plate_files") or [])
        remapped = _existing_output_names(job_id, [meta.get("remapped_file"), meta.get("primary_file")])
        send_files = plates if plates else remapped
        handoff_files = remapped or send_files
        comb = _existing_output_names(job_id, [meta.get("combined_plates_file")])
        combined_file = comb[0] if comb else None
        cols = len(meta.get("final_colors") or [])
        header_lines.append(
            f"• Yakuniy ranglar: <b>{cols} ta</b>"
            + (f" | Plyonkalar: <b>{len(plates)} ta</b>" if plates else "")
        )
    elif raw_tool == "extractor":
        design_names = _existing_output_names(job_id, meta.get("design_files") or [])
        dieline_names = _existing_output_names(job_id, meta.get("dieline_files") or [])
        send_files = list(design_names) + [f for f in dieline_names if f not in design_names]
        if not send_files:
            send_files = _existing_output_names(job_id, [meta.get("primary_design_file")])
        handoff_files = design_names or send_files
        dieline_file = dieline_names[0] if dieline_names else None
        comb = _existing_output_names(job_id, [meta.get("combined_designs_file"), meta.get("combined_all_file")])
        combined_file = comb[0] if comb else None
        header_lines.append(f"• Ajratilgan obyektlar: <b>{meta.get('items_count', len(send_files))} ta</b>")
    elif raw_tool == "resizer":
        send_files = _existing_output_names(job_id, meta.get("resized_files") or [meta.get("primary_file")])
        handoff_files = list(send_files)
        comb = _existing_output_names(job_id, [meta.get("combined_file")])
        combined_file = comb[0] if comb else None
        header_lines.append(f"• Etiketkalar: <b>{meta.get('items_count', len(send_files))} ta</b>")
    elif raw_tool == "folder":
        send_files = _existing_output_names(job_id, meta.get("folded_files") or [meta.get("primary_file")])
        handoff_files = list(send_files)
        comb = _existing_output_names(job_id, [meta.get("combined_file")])
        combined_file = comb[0] if comb else None
        header_lines.append(f"• Buklama etiketkalar: <b>{meta.get('items_count', len(send_files))} ta</b>")
    elif raw_tool == "sela":
        send_files = _existing_output_names(job_id, [meta.get("output_file")])
        handoff_files = list(send_files)
        if meta.get("total_labels"):
            header_lines.append(
                f"• Jami stiker: <b>{meta['total_labels']} dona</b> ({meta.get('page_count', 1)} ta A4)"
            )

    if not send_files:
        send_files = scanned_pdfs or scanned_vcrafts
    if not handoff_files:
        handoff_files = [f for f in send_files if f.lower().endswith(".pdf")] or list(send_files)

    return JobDeliverySpec(
        bot_tool=bot_tool,
        label=label,
        caption="\n".join(header_lines),
        vectorcraft_file=vectorcraft_file,
        send_filenames=send_files,
        handoff_filenames=handoff_files,
        dieline_filename=dieline_file,
        combined_file=combined_file,
        zip_file=zip_file,
        allow_cdr=any(f.lower().endswith(".pdf") for f in send_files),
        extra=extra,
    )


async def process_delivery(bot: Any, item: Dict[str, Any]) -> None:
    """Deliver a single claimed outbox item to Telegram and mark it done/failed."""
    from aiogram.types import BufferedInputFile, FSInputFile

    delivery_id = str(item.get("delivery_id") or "")
    chat_id = int(item["chat_id"])
    kind = str(item.get("kind") or "job")
    target = BotChatTarget(bot, chat_id)

    try:
        if kind == "error":
            title = html.escape(str(item.get("title") or "Topshiriq"))
            err_txt = html.escape(str(item.get("error_message") or "Noma'lum xatolik"))
            note = str(item.get("note") or "").strip()
            lines = [f"❌ <b>Kompyuterdagi topshiriq xatolik bilan tugadi</b> — <b>{title}</b>"]
            if note:
                lines.append(f"📝 <i>{html.escape(note)}</i>")
            lines.append(f"\n<code>{err_txt[:900]}</code>")
            await target.answer("\n".join(lines))
            complete_delivery(delivery_id, ok=True)
            return

        job_id = str(item.get("job_id") or "")
        meta = load_job_meta(job_id)
        spec = resolve_job_delivery_spec(
            job_id,
            meta,
            requested_filenames=item.get("filenames"),
            title_override=str(item.get("title") or ""),
            note=str(item.get("note") or ""),
            source=str(item.get("source") or "web_manual"),
        )

        token = register_handoff(
            job_id,
            spec.handoff_filenames,
            dieline_filename=spec.dieline_filename,
            combined_file=spec.combined_file,
            zip_file=spec.zip_file,
            source_tool=spec.bot_tool,
            label=spec.label,
            extra=spec.extra,
        )

        if spec.is_proof and spec.proof_pdf_file:
            await send_proof_outputs(
                target,
                job_id=job_id,
                png_filenames=spec.proof_png_files,
                pdf_filename=spec.proof_pdf_file,
                zip_filename=spec.zip_file,
                caption=spec.caption,
                token=token,
            )
        else:
            if spec.vectorcraft_file:
                vc_path = get_job_output_file(job_id, spec.vectorcraft_file)
                await target.answer_document(
                    FSInputFile(str(vc_path)),
                    caption=f"🎨 <b>VectorCraft fayli:</b> <code>{html.escape(spec.vectorcraft_file)}</code>",
                )

            indiv_paths = [get_job_output_file(job_id, fn) for fn in spec.send_filenames]
            comb_path = get_job_output_file(job_id, spec.combined_file) if spec.combined_file else None
            zip_path = get_job_output_file(job_id, spec.zip_file) if spec.zip_file else None

            if indiv_paths or comb_path or zip_path:
                await send_job_outputs(
                    target,
                    caption=spec.caption,
                    individual_paths=indiv_paths,
                    combined_path=comb_path,
                    zip_path=zip_path,
                    token=token,
                    current_tool=spec.bot_tool,
                    allow_cdr=spec.allow_cdr,
                    has_dieline=bool(spec.dieline_filename),
                )
            else:
                await target.answer(spec.caption + "\n\n⚠️ Yuboriladigan fayl topilmadi.")

        if item.get("include_cdr") and spec.allow_cdr:
            ver = int(item.get("cdr_version") or 18)
            zip_bytes, zip_name = await asyncio.to_thread(
                build_cdr_bundle_zip,
                job_id=job_id,
                target_version=ver,
                ask_version=False,
            )
            await target.answer_document(
                BufferedInputFile(zip_bytes, filename=zip_name),
                caption=f"🟢 <b>CorelDRAW (.cdr v{ver}) Avto-Konverter Paketi</b>",
            )

        complete_delivery(delivery_id, ok=True)
        logger.info("Outbox yetkazildi: %s -> chat %s (job=%s)", delivery_id, chat_id, job_id)
    except Exception as exc:
        logger.warning("Outbox yetkazishda xato (%s): %s", delivery_id, exc)
        complete_delivery(delivery_id, ok=False, error=str(exc))


async def run_outbox_loop(bot: Any, stop_event: asyncio.Event) -> None:
    """Continuously publish bot heartbeat and drain pending Web->Bot outbox items."""
    bot_username = ""
    bot_name = ""
    bot_id: Optional[int] = None
    try:
        me = await bot.get_me()
        bot_username = getattr(me, "username", "") or ""
        bot_name = getattr(me, "full_name", "") or getattr(me, "first_name", "") or ""
        bot_id = getattr(me, "id", None)
    except Exception as exc:
        logger.warning("Bot profilini olishda xatolik: %s", exc)

    write_bot_heartbeat(bot_username, bot_name, bot_id)
    recovered = recover_stale_processing()
    if recovered:
        logger.info("Outbox tiklash: %d ta osilib qolgan topshiriq qayta navbatga qo'yildi.", recovered)

    last_hb = time.monotonic()
    last_recover = time.monotonic()

    while not stop_event.is_set():
        try:
            now_mono = time.monotonic()
            if (now_mono - last_hb) >= HEARTBEAT_INTERVAL_SEC:
                await asyncio.to_thread(write_bot_heartbeat, bot_username, bot_name, bot_id)
                last_hb = now_mono
            if (now_mono - last_recover) >= RECOVER_INTERVAL_SEC:
                await asyncio.to_thread(recover_stale_processing)
                last_recover = now_mono

            items = await asyncio.to_thread(claim_next_pending_deliveries, 5)
            for item in items:
                if stop_event.is_set():
                    break
                await process_delivery(bot, item)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Outbox loop xatosi: %s", exc)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=POLL_INTERVAL_SEC)
        except asyncio.TimeoutError:
            pass
