"""Unit and service tests for PDF Ustasi (1B Organizer & 1C Prepress Fixer)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pymupdf

from engines.design_extractor.extractor_engine import mm_to_pt, pt_to_mm
from engines.pdf_prep.fixer import PrepressFixSpec, audit_pdf_prepress, fix_pdf_prepress
from engines.pdf_prep.gs_runner import get_ghostscript_info
from engines.pdf_prep.organizer import PageTransformItem, build_organized_pdfs, transform_page_to_doc
from app.services import pdf_prep_service


def _create_asymmetric_pdf(path: Path, w_mm: float = 40.0, h_mm: float = 80.0) -> Path:
    w_pt, h_pt = mm_to_pt(w_mm), mm_to_pt(h_mm)
    doc = pymupdf.open()
    page = doc.new_page(width=w_pt, height=h_pt)
    # Red marker in top-left (2..10, 4..12) mm
    s = page.new_shape()
    s.draw_rect(pymupdf.Rect(mm_to_pt(2.0), mm_to_pt(4.0), mm_to_pt(10.0), mm_to_pt(12.0)))
    s.finish(fill=(0.9, 0.1, 0.1), color=None)
    s.commit()
    page.insert_text(pymupdf.Point(mm_to_pt(5.0), mm_to_pt(40.0)), "PRINTGOO", fontsize=9)
    doc.save(str(path))
    doc.close()
    return path


def _create_dirty_prepress_pdf(path: Path) -> Path:
    """PDF with live font, RGB color, Rich Black CMYK, 0.05mm hairline, and fullpage clip."""
    w_pt, h_pt = mm_to_pt(50.0), mm_to_pt(80.0)
    doc = pymupdf.open()
    page = doc.new_page(width=w_pt, height=h_pt)
    page.insert_text(pymupdf.Point(mm_to_pt(6.0), mm_to_pt(20.0)), "SIZE XL", fontsize=12, color=(0, 0, 0))

    # Inject raw stream operators: full-page clip, RGB shape, Rich Black CMYK shape, 0.05mm hairline
    raw_extra = (
        f"\nq\n0 0 {w_pt:.4f} {h_pt:.4f} re W n\n"
        f"0.1 0.5 0.9 rg\n10 10 30 20 re f\n"
        f"0.75 0.68 0.67 0.90 k\n50 10 30 20 re f\n"
        f"0 0 0 1 K\n{mm_to_pt(0.05):.4f} w\n10 50 m 120 50 l S\nQ\n"
    ).encode("latin1")
    page.clean_contents()
    xref = page.get_contents()[0]
    doc.update_stream(xref, page.read_contents() + raw_extra)
    doc.save(str(path))
    doc.close()
    return path


class TestPdfPrepEngines(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_organizer_rotate_90_and_mirror_x_y(self) -> None:
        src = _create_asymmetric_pdf(self.tmp_dir / "src.pdf", 40.0, 80.0)

        # Rotate 90° clockwise -> upright 80x40 mm with rotation metadata == 0
        rot_doc = transform_page_to_doc(src, 0, rotation=90)
        try:
            self.assertEqual(rot_doc[0].rotation, 0)
            self.assertAlmostEqual(pt_to_mm(rot_doc[0].rect.width), 80.0, delta=0.3)
            self.assertAlmostEqual(pt_to_mm(rot_doc[0].rect.height), 40.0, delta=0.3)
        finally:
            rot_doc.close()

        # Mirror X -> marker at x=2..10 on 40mm width moves to x=30..38
        mir_doc = transform_page_to_doc(src, 0, rotation=0, flip_h=True)
        try:
            reds = [
                d["rect"] for d in mir_doc[0].get_drawings()
                if d.get("fill") and d["fill"][0] > 0.7 and d["fill"][2] < 0.3
            ]
            self.assertTrue(reds)
            self.assertAlmostEqual(pt_to_mm(reds[0].x0), 30.0, delta=0.5)
            self.assertAlmostEqual(pt_to_mm(reds[0].x1), 38.0, delta=0.5)
            self.assertAlmostEqual(pt_to_mm(reds[0].y0), 4.0, delta=0.5)
        finally:
            mir_doc.close()

        # Mirror Y -> marker at y=4..12 on 80mm height moves to y=68..76
        mir_y_doc = transform_page_to_doc(src, 0, rotation=0, flip_v=True)
        try:
            reds = [
                d["rect"] for d in mir_y_doc[0].get_drawings()
                if d.get("fill") and d["fill"][0] > 0.7 and d["fill"][2] < 0.3
            ]
            self.assertTrue(reds)
            self.assertAlmostEqual(pt_to_mm(reds[0].y0), 68.0, delta=0.5)
            self.assertAlmostEqual(pt_to_mm(reds[0].y1), 76.0, delta=0.5)
        finally:
            mir_y_doc.close()

    def test_organizer_copies_and_service(self) -> None:
        p1 = _create_asymmetric_pdf(self.tmp_dir / "p1.pdf", 30.0, 50.0)
        p2 = _create_asymmetric_pdf(self.tmp_dir / "p2.pdf", 30.0, 50.0)
        insp = pdf_prep_service.inspect_pdfs_for_prep(
            uploaded_files=[("p1.pdf", p1.read_bytes()), ("p2.pdf", p2.read_bytes())]
        )
        self.assertEqual(insp["total_pages"], 2)

        res = pdf_prep_service.run_organize_job(
            source_job_id=insp["source_job_id"],
            items=[
                {"id": insp["pages"][0]["id"], "rotation": 90, "flip_h": True, "copies": 3},
                {"id": insp["pages"][1]["id"], "rotation": 0, "flip_h": False, "copies": 2},
            ],
            output_mode="both",
        )
        self.assertEqual(res["total_output_pages"], 5)
        self.assertIsNotNone(res["combined_file"])
        self.assertEqual(len(res["split_files"]), 2)
        self.assertIsNotNone(res["zip_file"])

    def test_prepress_audit_and_full_fix_with_curves_cmyk_k100_hairline_clips(self) -> None:
        dirty = _create_dirty_prepress_pdf(self.tmp_dir / "dirty.pdf")
        before = audit_pdf_prepress(dirty, min_line_mm=0.15)

        self.assertGreater(before.fonts_count, 0)
        self.assertGreater(before.rgb_objects_count, 0)
        self.assertGreater(before.rich_black_count, 0)
        self.assertGreater(before.hairline_count, 0)
        self.assertGreater(before.fullpage_clip_count, 0)

        gs_info = get_ghostscript_info()
        out_pdf = self.tmp_dir / "fixed.pdf"
        spec = PrepressFixSpec(
            convert_to_curves=gs_info["available"],
            color_mode="cmyk" if gs_info["available"] else "keep",
            force_pure_black_k100=True,
            black_overprint=True,
            fix_hairlines=True,
            min_line_mm=0.15,
            strip_redundant_clips=True,
        )
        result = fix_pdf_prepress(dirty, out_pdf, spec)
        after = result.after

        if gs_info["available"]:
            self.assertEqual(after.fonts_count, 0, f"Fonts should be outlined: {after.font_names}")
            self.assertEqual(after.rgb_objects_count, 0, "RGB objects should be converted to CMYK")
        self.assertEqual(after.rich_black_count, 0, "Rich Black should be normalized to pure K=100%")
        self.assertEqual(after.hairline_count, 0, "Hairlines < 0.15mm should be widened")
        self.assertEqual(after.fullpage_clip_count, 0, "Full-page clips should be stripped")

        # Verify overprint ExtGState was registered on page
        fdoc = pymupdf.open(str(out_pdf))
        try:
            stream_txt = fdoc[0].read_contents().decode("latin1")
            self.assertIn("/GS_OP1 gs", stream_txt)
        finally:
            fdoc.close()

    def test_prepress_fix_service_smoke(self) -> None:
        dirty = _create_dirty_prepress_pdf(self.tmp_dir / "dirty_srv.pdf")
        insp = pdf_prep_service.inspect_pdfs_for_prep(
            uploaded_files=[("dirty_srv.pdf", dirty.read_bytes())]
        )
        gs_avail = insp["ghostscript"]["available"]
        res = pdf_prep_service.run_fix_job(
            source_job_id=insp["source_job_id"],
            convert_to_curves=gs_avail,
            color_mode="grayscale" if gs_avail else "keep",
            force_pure_black_k100=True,
            fix_hairlines=True,
            strip_redundant_clips=True,
        )
        self.assertEqual(res["files_count"], 1)
        if gs_avail:
            self.assertEqual(res["summary_after"]["fonts_count"], 0)
            self.assertEqual(res["summary_after"]["rgb_objects_count"], 0)
        self.assertEqual(res["summary_after"]["hairline_count"], 0)

    def test_fastapi_pdf_prep_endpoints_smoke(self) -> None:
        from fastapi.testclient import TestClient
        from app.api import app

        client = TestClient(app)
        dirty = _create_dirty_prepress_pdf(self.tmp_dir / "api_dirty.pdf")

        resp = client.post(
            "/api/pdf-prep/inspect",
            files=[("files", ("api_dirty.pdf", dirty.read_bytes(), "application/pdf"))],
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        insp = resp.json()
        self.assertEqual(insp["total_pages"], 1)

        org_resp = client.post(
            "/api/pdf-prep/organize",
            json={
                "source_job_id": insp["source_job_id"],
                "items": [{"id": insp["pages"][0]["id"], "rotation": 90, "flip_h": True, "copies": 2}],
                "output_mode": "merged",
            },
        )
        self.assertEqual(org_resp.status_code, 200, org_resp.text)
        self.assertEqual(org_resp.json()["total_output_pages"], 2)

        gs_avail = insp["ghostscript"]["available"]
        fix_resp = client.post(
            "/api/pdf-prep/fix",
            json={
                "source_job_id": insp["source_job_id"],
                "convert_to_curves": gs_avail,
                "color_mode": "cmyk" if gs_avail else "keep",
                "force_pure_black_k100": True,
                "fix_hairlines": True,
                "strip_redundant_clips": True,
            },
        )
        self.assertEqual(fix_resp.status_code, 200, fix_resp.text)
        self.assertEqual(fix_resp.json()["summary_after"]["hairline_count"], 0)


if __name__ == "__main__":
    unittest.main()
