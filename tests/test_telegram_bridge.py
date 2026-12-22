"""Tests for the Web -> Telegram Bot bridge, outbox worker, and FastAPI endpoints."""

from __future__ import annotations

import asyncio
import os
import py_compile
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

import pymupdf
from fastapi.testclient import TestClient

import app.config as app_config
from app import telegram_bridge
from app.api import app as fastapi_app
from app.jobs import create_job, save_job_meta
from app.services import label_imp_service
from bot.outbox_worker import process_delivery, resolve_job_delivery_spec

MM_TO_PT = 72.0 / 25.4


def _make_pdf_bytes(text: str = "TEST", w_mm: float = 40.0, h_mm: float = 60.0) -> bytes:
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=w_mm * MM_TO_PT, height=h_mm * MM_TO_PT)
        shape = page.new_shape()
        shape.draw_rect(pymupdf.Rect(1, 1, w_mm * MM_TO_PT - 1, h_mm * MM_TO_PT - 1))
        shape.finish(color=(0, 0, 0), width=0.5)
        shape.commit()
        page.insert_text((8, 25), text, fontsize=10, color=(0, 0, 0))
        return doc.tobytes()
    finally:
        doc.close()


def _make_png_bytes() -> bytes:
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=100, height=100)
        page.insert_text((10, 40), "PROOF", fontsize=12)
        return page.get_pixmap(dpi=72).tobytes("png")
    finally:
        doc.close()


class _FakeBot:
    def __init__(self) -> None:
        self.messages: List[Dict[str, Any]] = []
        self.documents: List[Dict[str, Any]] = []
        self.photos: List[Dict[str, Any]] = []
        self.media_groups: List[Dict[str, Any]] = []

    async def send_message(self, chat_id: int, text: str, **kwargs: Any) -> None:
        self.messages.append({"chat_id": chat_id, "text": text, **kwargs})

    async def send_document(self, chat_id: int, document: Any, **kwargs: Any) -> None:
        self.documents.append({"chat_id": chat_id, "document": document, **kwargs})

    async def send_photo(self, chat_id: int, photo: Any, **kwargs: Any) -> None:
        self.photos.append({"chat_id": chat_id, "photo": photo, **kwargs})

    async def send_media_group(self, chat_id: int, media: Any, **kwargs: Any) -> None:
        self.media_groups.append({"chat_id": chat_id, "media": media, **kwargs})


def _make_stub_aiogram_modules() -> Dict[str, Any]:
    """Provide lightweight stub ``aiogram.types`` when running tests without aiogram installed."""
    aiogram_mod = types.ModuleType("aiogram")
    types_mod = types.ModuleType("aiogram.types")

    class _FSInputFile:
        def __init__(self, path: str) -> None:
            self.path = path

    class _BufferedInputFile:
        def __init__(self, data: bytes, filename: str) -> None:
            self.data = data
            self.filename = filename

    class _InputMedia:
        def __init__(self, media: Any, caption: str | None = None) -> None:
            self.media = media
            self.caption = caption

    class _InlineKeyboardButton:
        def __init__(self, text: str, callback_data: str | None = None, **kwargs: Any) -> None:
            self.text = text
            self.callback_data = callback_data
            if callback_data is not None:
                assert len(callback_data.encode("utf-8")) <= 64, f"Callback too long: {callback_data}"

    class _InlineKeyboardMarkup:
        def __init__(self, inline_keyboard: List[List[Any]]) -> None:
            self.inline_keyboard = inline_keyboard

    types_mod.FSInputFile = _FSInputFile  # type: ignore[attr-defined]
    types_mod.BufferedInputFile = _BufferedInputFile  # type: ignore[attr-defined]
    types_mod.InputMediaDocument = _InputMedia  # type: ignore[attr-defined]
    types_mod.InputMediaPhoto = _InputMedia  # type: ignore[attr-defined]
    types_mod.InlineKeyboardButton = _InlineKeyboardButton  # type: ignore[attr-defined]
    types_mod.InlineKeyboardMarkup = _InlineKeyboardMarkup  # type: ignore[attr-defined]
    aiogram_mod.types = types_mod  # type: ignore[attr-defined]
    return {"aiogram": aiogram_mod, "aiogram.types": types_mod}


class TestTelegramBridge(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_bridge_dir = app_config.TG_BRIDGE_DIR
        app_config.TG_BRIDGE_DIR = Path(self._tmp.name) / "tg_bridge"
        telegram_bridge._RECIPIENT_TOUCH_CACHE.clear()

    def tearDown(self) -> None:
        app_config.TG_BRIDGE_DIR = self._orig_bridge_dir
        telegram_bridge._RECIPIENT_TOUCH_CACHE.clear()
        self._tmp.cleanup()

    def test_heartbeat_and_recipient_whitelist(self) -> None:
        st0 = telegram_bridge.get_bot_status()
        self.assertFalse(st0["bot_online"])

        telegram_bridge.write_bot_heartbeat("printgoo_test_bot", "PrintGoo Bot", 999)
        st1 = telegram_bridge.get_bot_status()
        self.assertTrue(st1["bot_online"])
        self.assertEqual(st1["bot_username"], "printgoo_test_bot")

        telegram_bridge.upsert_recipient(101, name="Azizbek", username="aziz", chat_type="private", force=True)
        telegram_bridge.upsert_recipient(202, name="Begona", username="stranger", chat_type="private", force=True)
        telegram_bridge.upsert_recipient(
            -100555,
            name="Ofset Sex",
            chat_type="supergroup",
            linked_by=101,
            force=True,
        )

        with patch.dict(os.environ, {"ALLOWED_TELEGRAM_IDS": "101"}):
            recs = telegram_bridge.list_recipients()
            ids = {r["chat_id"] for r in recs}
            self.assertEqual(ids, {101, -100555})
            self.assertTrue(telegram_bridge.is_valid_recipient(101))
            self.assertTrue(telegram_bridge.is_valid_recipient(-100555))
            self.assertFalse(telegram_bridge.is_valid_recipient(202))

    def test_deep_link_token_single_use(self) -> None:
        telegram_bridge.write_bot_heartbeat("printgoo_bot", "PrintGoo")
        tok = telegram_bridge.create_link_token()
        self.assertIn("https://t.me/printgoo_bot?start=link_", tok["deep_link_url"])
        self.assertFalse(telegram_bridge.check_link_token(tok["token"])["linked"])

        rec = telegram_bridge.consume_link_token(
            tok["token"],
            chat_id=777,
            name="Dilshod",
            username="dilshod_print",
        )
        self.assertIsNotNone(rec)
        self.assertTrue(telegram_bridge.check_link_token(tok["token"])["linked"])
        # Re-consuming the same token must fail
        self.assertIsNone(
            telegram_bridge.consume_link_token(tok["token"], chat_id=888, name="Other")
        )

    def test_outbox_atomic_claim_and_recovery(self) -> None:
        telegram_bridge.upsert_recipient(505, name="Operator", force=True)
        job_id, job_dir = create_job("test_tg_outbox")
        (job_dir / "outputs" / "demo.pdf").write_bytes(_make_pdf_bytes("OUTBOX"))

        with self.assertRaises(ValueError):
            telegram_bridge.enqueue_job_delivery(job_id, 999999)

        queued = telegram_bridge.enqueue_job_delivery(job_id, 505, note="Shoshilinch")
        did = queued["delivery_id"]
        self.assertEqual(telegram_bridge.get_delivery_status(did)["status"], "pending")

        claimed1 = telegram_bridge.claim_next_pending_deliveries(5)
        self.assertEqual(len(claimed1), 1)
        self.assertEqual(claimed1[0]["delivery_id"], did)
        # Second claim sees nothing (no duplicate delivery)
        self.assertEqual(telegram_bridge.claim_next_pending_deliveries(5), [])
        self.assertEqual(telegram_bridge.get_delivery_status(did)["status"], "processing")

        # Simulate stale crash recovery
        recovered = telegram_bridge.recover_stale_processing(stale_after_sec=0.0)
        self.assertEqual(recovered, 1)
        self.assertEqual(telegram_bridge.get_delivery_status(did)["status"], "pending")

        claimed2 = telegram_bridge.claim_next_pending_deliveries(5)
        self.assertEqual(len(claimed2), 1)
        telegram_bridge.complete_delivery(did, ok=True)
        self.assertEqual(telegram_bridge.get_delivery_status(did)["status"], "done")

    def test_outbox_worker_delivers_proof_ai_extractor_and_error(self) -> None:
        telegram_bridge.upsert_recipient(303, name="Dizayner", force=True)
        bot = _FakeBot()

        with patch.dict(sys.modules, _make_stub_aiogram_modules()):
            # 1. Proof sheet delivery -> sends photo + PDF
            proof_id, proof_dir = create_job("test_tg_proof")
            (proof_dir / "outputs" / "Tasdiqlash_1_UZ.pdf").write_bytes(_make_pdf_bytes("PROOF"))
            (proof_dir / "outputs" / "Tasdiqlash_1_p1.png").write_bytes(_make_png_bytes())
            save_job_meta(
                proof_id,
                {
                    "job_id": proof_id,
                    "tool": "proof",
                    "sheet_count": 1,
                    "language": "uz",
                    "pdf_file": "Tasdiqlash_1_UZ.pdf",
                    "png_files": ["Tasdiqlash_1_p1.png"],
                    "outputs": ["Tasdiqlash_1_UZ.pdf", "Tasdiqlash_1_p1.png"],
                },
            )
            q_proof = telegram_bridge.enqueue_job_delivery(proof_id, 303, note="Mijozga")
            item_proof = telegram_bridge.claim_next_pending_deliveries(1)[0]
            asyncio.run(process_delivery(bot, item_proof))
            self.assertEqual(telegram_bridge.get_delivery_status(q_proof["delivery_id"])["status"], "done")
            self.assertEqual(len(bot.photos), 1)
            self.assertGreaterEqual(len(bot.documents), 1)

            # 2. AI Design delivery -> sends .vectorcraft + .pdf + Claude report + CDR ZIP
            ai_id, ai_dir = create_job("test_tg_ai")
            (ai_dir / "outputs" / "label.vectorcraft").write_bytes(b'{"vc":1}')
            (ai_dir / "outputs" / "label.pdf").write_bytes(_make_pdf_bytes("AI"))
            save_job_meta(
                ai_id,
                {
                    "job_id": ai_id,
                    "tool": "vcraft",
                    "duration_sec": 42,
                    "assistant_reply": "Dizayn CMYK K100 standartida tayyorlandi.",
                    "outputs": ["label.vectorcraft", "label.pdf"],
                },
            )
            q_ai = telegram_bridge.enqueue_job_delivery(ai_id, 303, source="web_async", include_cdr=True)
            item_ai = telegram_bridge.claim_next_pending_deliveries(1)[0]
            docs_before = len(bot.documents)
            asyncio.run(process_delivery(bot, item_ai))
            self.assertEqual(telegram_bridge.get_delivery_status(q_ai["delivery_id"])["status"], "done")
            # .vectorcraft + .pdf + .cdr bundle ZIP = 3 documents
            self.assertEqual(len(bot.documents) - docs_before, 3)

            # 3. Extractor delivery -> sends design + dieline with extractor next-steps keyboard
            ext_id, ext_dir = create_job("test_tg_ext")
            (ext_dir / "outputs" / "design_1.pdf").write_bytes(_make_pdf_bytes("EXT"))
            (ext_dir / "outputs" / "dieline_1.pdf").write_bytes(_make_pdf_bytes("CUT"))
            meta_ext = {
                "job_id": ext_id,
                "tool": "extractor",
                "items_count": 2,
                "design_files": ["design_1.pdf"],
                "dieline_files": ["dieline_1.pdf"],
                "outputs": ["design_1.pdf", "dieline_1.pdf"],
            }
            save_job_meta(ext_id, meta_ext)
            spec = resolve_job_delivery_spec(ext_id, meta_ext)
            self.assertEqual(spec.bot_tool, "extractor")
            self.assertEqual(spec.dieline_filename, "dieline_1.pdf")
            q_ext = telegram_bridge.enqueue_job_delivery(ext_id, 303)
            item_ext = telegram_bridge.claim_next_pending_deliveries(1)[0]
            asyncio.run(process_delivery(bot, item_ext))
            self.assertEqual(telegram_bridge.get_delivery_status(q_ext["delivery_id"])["status"], "done")
            self.assertEqual(len(bot.media_groups), 1)

            # 4. Error notice delivery
            q_err = telegram_bridge.enqueue_error_notice(303, title="AI Dizayn", error="Timeout xatosi")
            self.assertIsNotNone(q_err)
            item_err = telegram_bridge.claim_next_pending_deliveries(1)[0]
            asyncio.run(process_delivery(bot, item_err))
            self.assertEqual(telegram_bridge.get_delivery_status(q_err["delivery_id"])["status"], "done")
            self.assertTrue(any("Timeout xatosi" in m["text"] for m in bot.messages))

    def test_new_modules_compile_cleanly(self) -> None:
        for rel in (
            "app/telegram_bridge.py",
            "bot/outbox_worker.py",
            "bot/delivery.py",
            "bot/handlers.py",
            "bot/main.py",
            "app/api.py",
        ):
            py_compile.compile(rel, doraise=True)

    def test_fastapi_endpoints_and_async_label_imp_notify(self) -> None:
        telegram_bridge.write_bot_heartbeat("printgoo_api_bot", "PrintGoo")
        telegram_bridge.upsert_recipient(404, name="Menejer", username="mgr", force=True)

        client = TestClient(fastapi_app)
        st = client.get("/api/telegram/status")
        self.assertEqual(st.status_code, 200)
        body = st.json()
        self.assertTrue(body["bot_online"])
        self.assertEqual(len(body["recipients"]), 1)

        tok_res = client.post("/api/telegram/link-token")
        self.assertEqual(tok_res.status_code, 200)
        token = tok_res.json()["token"]
        chk_res = client.get(f"/api/telegram/link-token/{token}")
        self.assertEqual(chk_res.status_code, 200)
        self.assertFalse(chk_res.json()["linked"])

        # Queue a job manually via API
        job_id, job_dir = create_job("test_tg_api")
        (job_dir / "outputs" / "sheet.pdf").write_bytes(_make_pdf_bytes("API"))
        send_res = client.post(
            "/api/telegram/send-job",
            json={"job_id": job_id, "chat_id": 404, "note": "Test"},
        )
        self.assertEqual(send_res.status_code, 200)
        did = send_res.json()["delivery_id"]
        d_res = client.get(f"/api/telegram/deliveries/{did}")
        self.assertEqual(d_res.status_code, 200)
        self.assertEqual(d_res.json()["status"], "pending")

        # Async Val Montaji with notify_telegram_chat_id auto-enqueues on completion
        src_id, src_dir = create_job("test_tg_limp_src")
        (src_dir / "outputs" / "stiker.pdf").write_bytes(_make_pdf_bytes("STICKER", 30.0, 55.0))
        started = label_imp_service.start_label_imposition_run(
            from_job_id=src_id,
            from_filename="stiker.pdf",
            notify_telegram_chat_id=404,
            notify_note="Val tayyor",
        )
        run_id = started["run_id"]
        deadline = time.time() + 30.0
        final_run: Dict[str, Any] = {}
        while time.time() < deadline:
            final_run = label_imp_service.get_label_imposition_run(run_id)
            if final_run["status"] in ("done", "error"):
                break
            time.sleep(0.1)

        self.assertEqual(final_run["status"], "done", msg=final_run.get("error"))
        self.assertIsNotNone(final_run.get("telegram_delivery_id"))
        auto_status = telegram_bridge.get_delivery_status(final_run["telegram_delivery_id"])
        self.assertIsNotNone(auto_status)
        self.assertEqual(auto_status["status"], "pending")
        self.assertEqual(auto_status["chat_id"], 404)


if __name__ == "__main__":
    unittest.main()
