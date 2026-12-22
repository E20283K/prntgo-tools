"""Unit and FastAPI tests for Val Montaji (label_imp) sticker exclusion / selection filter."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pymupdf

from app.services import label_imp_service
from engines.design_extractor.extractor_engine import mm_to_pt
from engines.pdf_prep.fixer import audit_pdf_prepress
from engines.pdf_prep.gs_runner import get_ghostscript_info


def _create_multipage_stickers_pdf(path: Path, count: int = 4) -> Path:
    w_pt, h_pt = mm_to_pt(20.0), mm_to_pt(55.0)
    doc = pymupdf.open()
    for i in range(1, count + 1):
        p = doc.new_page(width=w_pt, height=h_pt)
        s = p.new_shape()
        s.draw_rect(pymupdf.Rect(0, 0, w_pt, h_pt))
        s.finish(color=(0, 0, 0), width=0.5)
        s.commit()
        p.insert_text(pymupdf.Point(mm_to_pt(4), mm_to_pt(25)), f"SIZE {90 + i * 2}", fontsize=8, color=(0, 0, 0))
    doc.save(str(path))
    doc.close()
    return path


class TestLabelImpSelectionFilter(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_selected_indices_combined_and_separate_modes(self) -> None:
        pdf = _create_multipage_stickers_pdf(self.tmp_dir / "stickers.pdf", count=4)
        raw = pdf.read_bytes()

        insp = label_imp_service.inspect_pdf_sources(uploaded_files=[("stickers.pdf", raw)])
        self.assertEqual(insp["design_count"], 4)

        # Combine same gear with only indices [0, 2]
        res_comb = label_imp_service.run_label_imposition_job(
            uploaded_files=[("stickers.pdf", raw)],
            combine_same_gear=True,
            selected_indices=[0, 2],
        )
        self.assertEqual(res_comb["designs_count"], 2)
        names_comb = [d["design_name"] for d in res_comb["designs"]]
        self.assertTrue(any("#01/4" in n for n in names_comb))
        self.assertTrue(any("#03/4" in n for n in names_comb))
        self.assertFalse(any("#02/4" in n for n in names_comb))

        # Separate mode with only indices [1, 3]
        res_sep = label_imp_service.run_label_imposition_job(
            uploaded_files=[("stickers.pdf", raw)],
            combine_same_gear=False,
            selected_indices=[1, 3],
        )
        self.assertEqual(res_sep["designs_count"], 2)
        names_sep = [d["design_name"] for d in res_sep["designs"]]
        self.assertTrue(any("#02/4" in n for n in names_sep))
        self.assertTrue(any("#04/4" in n for n in names_sep))

        # Empty selection must raise ValueError
        with self.assertRaises(ValueError):
            label_imp_service.run_label_imposition_job(
                uploaded_files=[("stickers.pdf", raw)],
                combine_same_gear=True,
                selected_indices=[],
            )

    def test_fastapi_label_imp_run_with_selected_indices_json(self) -> None:
        from fastapi.testclient import TestClient
        from app.api import app

        client = TestClient(app)
        pdf = _create_multipage_stickers_pdf(self.tmp_dir / "api_stickers.pdf", count=4)

        resp = client.post(
            "/api/label-imp/run",
            files=[("files", ("api_stickers.pdf", pdf.read_bytes(), "application/pdf"))],
            data={
                "combine_same_gear": "true",
                "selected_indices_json": "[0, 2]",
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["designs_count"], 2)

    def test_label_imp_optional_prepress_clean_and_curves(self) -> None:
        from app.jobs import get_job_output_file

        w_pt, h_pt = mm_to_pt(25.0), mm_to_pt(60.0)
        pdf = self.tmp_dir / "sticker_with_font_and_hairline.pdf"
        doc = pymupdf.open()
        p = doc.new_page(width=w_pt, height=h_pt)
        # Outer border + thin 0.05mm hairline + live text
        s = p.new_shape()
        s.draw_rect(pymupdf.Rect(0, 0, w_pt, h_pt))
        s.finish(color=(0, 0, 0), width=0.5)
        s.draw_line(
            pymupdf.Point(mm_to_pt(3), mm_to_pt(10)),
            pymupdf.Point(mm_to_pt(22), mm_to_pt(10)),
        )
        s.finish(color=(0, 0, 0), width=mm_to_pt(0.05))
        s.commit()
        p.insert_text(pymupdf.Point(mm_to_pt(4), mm_to_pt(30)), "100% COTTON", fontsize=8, color=(0, 0, 0))
        doc.save(str(pdf))
        doc.close()

        raw = pdf.read_bytes()
        insp = label_imp_service.inspect_pdf_sources(uploaded_files=[(pdf.name, raw)])
        self.assertIn("ghostscript", insp)
        self.assertGreaterEqual(insp["fonts_count"], 1)

        # Default (curves OFF): fonts remain live
        res_default = label_imp_service.run_label_imposition_job(
            uploaded_files=[(pdf.name, raw)],
            combine_same_gear=True,
        )
        self.assertFalse(res_default["converted_to_curves"])
        self.assertGreaterEqual(res_default["output_fonts_count"], 1)

        # Prepress clean + curves ON
        gs_avail = get_ghostscript_info()["available"]
        res_clean = label_imp_service.run_label_imposition_job(
            uploaded_files=[(pdf.name, raw)],
            combine_same_gear=True,
            convert_to_curves=gs_avail,
            fix_hairlines=True,
            min_line_mm=0.15,
            strip_redundant_clips=True,
            export_eps=True,
        )
        self.assertTrue(res_clean["prepress_cleaned"])
        self.assertEqual(res_clean["converted_to_curves"], gs_avail)
        self.assertTrue(res_clean["designs"][0]["grayscale_passed"])

        pdf_out_name = next(
            f["filename"] for f in res_clean["output_files"] if f["filename"].endswith(".pdf")
        )
        out_path = get_job_output_file(res_clean["job_id"], pdf_out_name)
        after = audit_pdf_prepress(out_path, min_line_mm=0.14)
        self.assertEqual(after.hairline_count, 0)
        if gs_avail:
            self.assertEqual(res_clean["output_fonts_count"], 0)
            self.assertEqual(after.fonts_count, 0)
            self.assertEqual(after.rgb_objects_count, 0)
            self.assertEqual(after.cmyk_objects_count, 0)

        # FastAPI preview + run smoke with curves enabled
        from fastapi.testclient import TestClient
        from app.api import app

        client = TestClient(app)
        prev_resp = client.post(
            "/api/label-imp/preview",
            files=[("files", (pdf.name, raw, "application/pdf"))],
            data={
                "convert_to_curves": "true" if gs_avail else "false",
                "fix_hairlines": "true",
                "min_line_mm": "0.15",
                "strip_redundant_clips": "true",
            },
        )
        self.assertEqual(prev_resp.status_code, 200, prev_resp.text)
        self.assertGreater(len(prev_resp.content), 500)

        run_resp = client.post(
            "/api/label-imp/run",
            files=[("files", (pdf.name, raw, "application/pdf"))],
            data={
                "convert_to_curves": "true" if gs_avail else "false",
                "fix_hairlines": "true",
                "min_line_mm": "0.15",
                "strip_redundant_clips": "true",
            },
        )
        self.assertEqual(run_resp.status_code, 200, run_resp.text)
        run_data = run_resp.json()
        if gs_avail:
            self.assertTrue(run_data["converted_to_curves"])
            self.assertEqual(run_data["output_fonts_count"], 0)


if __name__ == "__main__":
    unittest.main()
