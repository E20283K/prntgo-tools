"""Tests for Recent Jobs history API, Val Montaji column repeats/reordering, and PrintImp Curves."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pymupdf

from app.jobs import get_job_output_file, list_recent_jobs
from app.services import label_imp_service, print_imp_service
from engines.design_extractor.extractor_engine import mm_to_pt, pt_to_mm
from engines.pdf_prep.fixer import audit_pdf_prepress
from engines.pdf_prep.gs_runner import get_ghostscript_info


def _make_multipage_stickers(path: Path, count: int = 3) -> Path:
    w_pt, h_pt = mm_to_pt(20.0), mm_to_pt(55.0)
    doc = pymupdf.open()
    for i in range(1, count + 1):
        p = doc.new_page(width=w_pt, height=h_pt)
        s = p.new_shape()
        s.draw_rect(pymupdf.Rect(0, 0, w_pt, h_pt))
        s.finish(color=(0, 0, 0), width=0.5)
        s.commit()
        p.insert_text(pymupdf.Point(mm_to_pt(4), mm_to_pt(25)), f"ITEM {i}", fontsize=8, color=(0, 0, 0))
    doc.save(str(path))
    doc.close()
    return path


def _make_card_pdf(path: Path, w_mm: float = 90.0, h_mm: float = 50.0) -> Path:
    w_pt, h_pt = mm_to_pt(w_mm), mm_to_pt(h_mm)
    doc = pymupdf.open()
    p = doc.new_page(width=w_pt, height=h_pt)
    p.insert_text(pymupdf.Point(mm_to_pt(10), mm_to_pt(25)), "PRINTGOO CARD", fontsize=12, color=(0, 0, 0))
    # Add rich black + 0.05mm hairline in customer design
    raw_extra = (
        f"\nq\n0.75 0.68 0.67 0.90 k\n10 10 25 15 re f\n"
        f"0 0 0 1 K\n{mm_to_pt(0.05):.4f} w\n10 35 m 80 35 l S\nQ\n"
    ).encode("latin1")
    p.clean_contents()
    xref = p.get_contents()[0]
    doc.update_stream(xref, p.read_contents() + raw_extra)
    doc.save(str(path))
    doc.close()
    return path


class TestWorkflowEnhancements(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_label_imp_column_repeats_and_custom_order(self) -> None:
        pdf = _make_multipage_stickers(self.tmp_dir / "repeat_stickers.pdf", count=3)
        raw = pdf.read_bytes()

        # Repeat sticker 0 twice + sticker 2 once (total 3 columns of 20mm + 2*5mm gaps = 70mm)
        res = label_imp_service.run_label_imposition_job(
            uploaded_files=[(pdf.name, raw)],
            combine_same_gear=True,
            column_gap_mm=5.0,
            selected_indices=[2, 0, 0],
        )
        pdf_name = next(f["filename"] for f in res["output_files"] if f["filename"].endswith(".pdf"))
        out_path = get_job_output_file(res["job_id"], pdf_name)
        doc = pymupdf.open(str(out_path))
        try:
            width_mm = pt_to_mm(doc[0].rect.width)
            self.assertAlmostEqual(width_mm, 70.0, delta=0.5)
        finally:
            doc.close()

        # Verify order of designs summary starts with #03/3 then #01/3
        names = [d["design_name"] for d in res["designs"]]
        self.assertIn("#03/3", names[0])
        self.assertIn("#01/3", names[1])

    def test_print_imp_optional_curves_and_prepress_clean(self) -> None:
        card = _make_card_pdf(self.tmp_dir / "card.pdf")
        gs_avail = get_ghostscript_info()["available"]

        res = print_imp_service.run_print_imposition_job(
            front_files=[(card.name, card.read_bytes())],
            sheet_w_mm=450.0,
            sheet_h_mm=320.0,
            trim_w_mm=90.0,
            trim_h_mm=50.0,
            style="offset_standard",
            convert_to_curves=gs_avail,
            force_pure_black_k100=True,
            fix_hairlines=True,
            min_line_mm=0.15,
            strip_redundant_clips=True,
        )
        self.assertTrue(res["prepress_cleaned"])
        self.assertEqual(res["converted_to_curves"], gs_avail)

        pdf_name = next(f["filename"] for f in res["output_files"] if f["filename"].endswith(".pdf"))
        out_path = get_job_output_file(res["job_id"], pdf_name)
        if gs_avail:
            self.assertEqual(res["output_fonts_count"], 0)
            after = audit_pdf_prepress(out_path)
            self.assertEqual(after.fonts_count, 0)

    def test_recent_jobs_api_and_delete(self) -> None:
        from fastapi.testclient import TestClient
        from app.api import app

        pdf = _make_multipage_stickers(self.tmp_dir / "hist_sticker.pdf", count=1)
        res = label_imp_service.run_label_imposition_job(
            uploaded_files=[(pdf.name, pdf.read_bytes())],
            combine_same_gear=True,
        )
        job_id = res["job_id"]

        recent = list_recent_jobs(limit=30)
        self.assertTrue(any(j["job_id"] == job_id for j in recent))

        client = TestClient(app)
        resp = client.get("/api/jobs/recent?limit=20")
        self.assertEqual(resp.status_code, 200, resp.text)
        jobs = resp.json()["jobs"]
        self.assertTrue(any(j["job_id"] == job_id for j in jobs))

        del_resp = client.delete(f"/api/jobs/{job_id}")
        self.assertEqual(del_resp.status_code, 200, del_resp.text)
        self.assertFalse(any(j["job_id"] == job_id for j in list_recent_jobs(limit=30)))


if __name__ == "__main__":
    unittest.main()
