"""Tests for multi-file handoffs, extractor handoff, and Telegram Bot core modules."""

from __future__ import annotations

import io
import py_compile
import tempfile
import unittest
import zipfile
from pathlib import Path

import pymupdf

from app.jobs import create_job, get_job_output_file
from app.services import extractor_service, label_imp_service
from bot.delivery import MAX_TG_UPLOAD_BYTES, chunk_paths, plan_delivery
from bot.file_collector import (
    extract_pdfs_from_zip_bytes,
    format_batch_status_text,
    stage_files_to_job,
)
from bot.handoff_store import (
    MAX_CALLBACK_BYTES,
    make_callback,
    register_handoff,
    resolve_handoff,
    resolve_handoff_paths,
)
from bot.prepress_parsers import (
    build_sequential_fold_pairs,
    compute_fold_proof_guides,
    parse_excluded_indices,
    parse_fold_sew_text,
    parse_proof_meta_text,
    parse_ramka_text,
)

MM_TO_PT = 72.0 / 25.4


def _make_label_pdf_bytes(w_mm: float = 30.0, h_mm: float = 60.0, text: str = "TEST") -> bytes:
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


def _make_sheet_with_box_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=210 * MM_TO_PT, height=297 * MM_TO_PT)
        r = pymupdf.Rect(30 * MM_TO_PT, 30 * MM_TO_PT, 80 * MM_TO_PT, 120 * MM_TO_PT)
        shape = page.new_shape()
        shape.draw_rect(r)
        shape.finish(color=(0, 0, 0), fill=(0.95, 0.95, 0.95), width=0.8)
        shape.commit()
        page.insert_text((40 * MM_TO_PT, 60 * MM_TO_PT), "HANGTAG 50x90", fontsize=11, color=(0, 0, 0))
        return doc.tobytes()
    finally:
        doc.close()


class TestBackendHandoffs(unittest.TestCase):
    def test_label_imp_multi_file_handoff(self) -> None:
        src_job_id, src_dir = create_job("test_multi_src")
        out_dir = src_dir / "outputs"
        (out_dir / "01_size_S.pdf").write_bytes(_make_label_pdf_bytes(30, 55, "SIZE S"))
        (out_dir / "02_size_M.pdf").write_bytes(_make_label_pdf_bytes(30, 55, "SIZE M"))
        (out_dir / "03_size_L.pdf").write_bytes(_make_label_pdf_bytes(30, 55, "SIZE L"))

        inspect = label_imp_service.inspect_pdf_sources(
            from_job_id=src_job_id,
            from_filenames=["01_size_S.pdf", "02_size_M.pdf", "03_size_L.pdf"],
        )
        self.assertEqual(inspect["design_count"], 3)

        preview_bytes, pages = label_imp_service.preview_label_imposition_pdf(
            from_job_id=src_job_id,
            from_filenames=["01_size_S.pdf", "02_size_M.pdf", "03_size_L.pdf"],
            selected_indices=[0, 2],
        )
        self.assertGreater(len(preview_bytes), 500)
        self.assertGreaterEqual(pages, 1)

        res = label_imp_service.run_label_imposition_job(
            from_job_id=src_job_id,
            from_filenames=["01_size_S.pdf", "02_size_M.pdf", "03_size_L.pdf"],
            selected_indices=[0, 2],
        )
        self.assertEqual(res["designs_count"], 2)
        self.assertTrue(res["output_files"])

    def test_extractor_handoff_from_job(self) -> None:
        src_job_id, src_dir = create_job("test_ext_src")
        (src_dir / "outputs" / "tech_sheet.pdf").write_bytes(_make_sheet_with_box_pdf_bytes())

        res = extractor_service.inspect_pdf_for_extraction(
            from_job_id=src_job_id,
            from_filename="tech_sheet.pdf",
        )
        self.assertEqual(res["filename"], "tech_sheet.pdf")
        self.assertEqual(res["page_count"], 1)
        self.assertGreaterEqual(len(res["candidates"]), 1)

    def test_fastapi_multifile_label_and_extractor_handoffs_smoke(self) -> None:
        import json
        from fastapi.testclient import TestClient
        from app.api import app as fastapi_app

        client = TestClient(fastapi_app)
        src_job_id, src_dir = create_job("test_api_handoff")
        (src_dir / "outputs" / "a.pdf").write_bytes(_make_label_pdf_bytes(30, 55, "A"))
        (src_dir / "outputs" / "b.pdf").write_bytes(_make_label_pdf_bytes(30, 55, "B"))
        (src_dir / "outputs" / "sheet.pdf").write_bytes(_make_sheet_with_box_pdf_bytes())

        r1 = client.post(
            "/api/label-imp/inspect",
            data={
                "from_job_id": src_job_id,
                "from_filenames_json": json.dumps(["a.pdf", "b.pdf"]),
            },
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertEqual(r1.json()["design_count"], 2)

        r2 = client.post(
            "/api/extractor/inspect",
            data={"from_job_id": src_job_id, "from_filename": "sheet.pdf"},
        )
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r2.json()["page_count"], 1)


class TestBotHandoffStore(unittest.TestCase):
    def test_short_token_stays_under_telegram_64_byte_limit(self) -> None:
        job_id, job_dir = create_job("ai_design_very_long_tool")
        long_name = "01_miss_berfin_spring_collection_2026_care_label_30x120mm_v2_final_curved.pdf"
        (job_dir / "outputs" / long_name).write_bytes(_make_label_pdf_bytes())

        token = register_handoff(
            job_id,
            [long_name],
            dieline_filename=long_name,
            source_tool="ai",
            label="AI Dizayn",
            extra={"sew_top_mm": 12.0, "fold_axis": "horizontal"},
        )
        for cb in (
            make_callback("go", "val", token),
            make_callback("go", "varaq", token),
            make_callback("go", "proof", token),
            make_callback("send", "all", token),
            make_callback("cdr_t", token, "18", "1"),
        ):
            self.assertLessEqual(len(cb.encode("utf-8")), MAX_CALLBACK_BYTES)

        resolved = resolve_handoff(token)
        self.assertIsNotNone(resolved)
        assert resolved is not None
        self.assertEqual(resolved["job_id"], job_id)
        self.assertEqual(resolved["filenames"], [long_name])
        self.assertEqual(resolved["extra"]["sew_top_mm"], 12.0)

        paths = resolve_handoff_paths(resolved, pdf_only=True)
        self.assertEqual(len(paths), 1)
        self.assertEqual(paths[0].name, long_name)

        self.assertIsNone(resolve_handoff("../evil"))
        self.assertIsNone(resolve_handoff("deadbeef"))


class TestBotMultiFileCollector(unittest.TestCase):
    def test_zip_extraction_and_zip_slip_blocked(self) -> None:
        buf = io.BytesIO()
        pdf_a = _make_label_pdf_bytes(30, 50, "A")
        pdf_b = _make_label_pdf_bytes(30, 50, "B")
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("folder/label_a.pdf", pdf_a)
            zf.writestr("label_b.pdf", pdf_b)
            zf.writestr("../escape.pdf", pdf_a)
            zf.writestr("__MACOSX/._label_a.pdf", pdf_a)
            zf.writestr("readme.txt", b"ignore me")

        extracted = extract_pdfs_from_zip_bytes(buf.getvalue())
        names = [n for n, _ in extracted]
        self.assertEqual(names, ["label_a.pdf", "label_b.pdf"])

        job_id, added, warnings = stage_files_to_job(
            [("pack.zip", buf.getvalue()), ("extra.pdf", pdf_a), ("photo.jpg", b"123")]
        )
        self.assertTrue(job_id)
        self.assertEqual(len(added), 3)
        self.assertEqual(len(warnings), 1)
        for item in added:
            self.assertTrue(get_job_output_file(job_id, item["filename"]).is_file())

        status_html = format_batch_status_text("PDF Ustasi", added, warnings=warnings)
        self.assertIn("3 ta", status_html)
        self.assertIn("label_a.pdf", status_html)


class TestBotDeliveryPlanner(unittest.TestCase):
    def test_single_album_and_large_batch_plans(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            files = []
            for i in range(15):
                p = root / f"f_{i:02d}.pdf"
                p.write_bytes(b"%PDF-1.4\n" + b"x" * 100)
                files.append(p)
            comb = root / "combined.pdf"
            comb.write_bytes(b"%PDF-1.4\n" + b"x" * 200)
            zpath = root / "all.zip"
            zpath.write_bytes(b"PK\x05\x06" + b"\x00" * 18)

            # 1 file -> single
            p1 = plan_delivery(files[:1])
            self.assertEqual(p1.mode, "single")
            self.assertFalse(p1.show_send_all_button)

            # 5 files -> media_group + zip
            p5 = plan_delivery(files[:5], combined_file=comb, zip_file=zpath)
            self.assertEqual(p5.mode, "media_group")
            self.assertEqual(len(p5.media_chunks), 1)
            self.assertEqual(len(p5.media_chunks[0]), 5)
            self.assertEqual(p5.extra_zip, zpath)
            self.assertFalse(p5.show_send_all_button)

            # 15 files -> combined_and_zip + on-demand send_all button
            p15 = plan_delivery(files, combined_file=comb, zip_file=zpath)
            self.assertEqual(p15.mode, "combined_and_zip")
            self.assertEqual(p15.primary_files, [comb, zpath])
            self.assertTrue(p15.show_send_all_button)
            self.assertEqual(p15.total_individual, 15)
            self.assertEqual([len(c) for c in chunk_paths(files, 10)], [10, 5])
            self.assertGreater(MAX_TG_UPLOAD_BYTES, 45 * 1024 * 1024)


class TestBotParsersAndSyntax(unittest.TestCase):
    def test_parsers(self) -> None:
        self.assertEqual(
            parse_ramka_text("30x135 top"),
            {
                "mode": "exact",
                "target_w_mm": 30.0,
                "target_h_mm": 135.0,
                "delta_w_mm": 0.0,
                "delta_h_mm": 0.0,
                "anchor": "top-center",
            },
        )
        self.assertEqual(parse_ramka_text("+15")["delta_h_mm"], 15.0)
        self.assertEqual(parse_fold_sew_text("12 15"), (12.0, 15.0))
        self.assertEqual(parse_fold_sew_text("10"), (10.0, 10.0))
        self.assertEqual(
            compute_fold_proof_guides("horizontal-book", 10, 12),
            {"sew_top_mm": 0.0, "sew_bottom_mm": 0.0, "sew_left_mm": 10.0, "sew_right_mm": 12.0, "fold_axis": "vertical"},
        )
        self.assertEqual(
            compute_fold_proof_guides("end-fold", 10, 10, "horizontal")["fold_axis"],
            "none",
        )
        pairs = build_sequential_fold_pairs([{"id": "p1"}, {"id": "p2"}, {"id": "p3"}], "vertical-bottom-fold")
        self.assertEqual(len(pairs), 2)
        self.assertEqual(pairs[0]["back_id"], "p2")
        self.assertIsNone(pairs[1]["back_id"])

        meta = parse_proof_meta_text("#245 | Nike | Satin | 5000 dona")
        self.assertEqual(meta["order_number"], "#245")
        self.assertEqual(meta["client_name"], "Nike")
        self.assertEqual(meta["quantity"], "5000 dona")

        self.assertEqual(parse_excluded_indices("-2 -5, 99, 2", 9), [1, 4])

    def test_all_bot_modules_compile_cleanly(self) -> None:
        bot_dir = Path(__file__).resolve().parent.parent / "bot"
        for py_file in sorted(bot_dir.glob("*.py")):
            py_compile.compile(str(py_file), doraise=True)


if __name__ == "__main__":
    unittest.main()
