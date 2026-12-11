"""Unit, PrintImp compatibility, and service tests for Bleed & Pichoq (2B)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

from engines.bleed_dieline.bleed_engine import (
    BleedDielineSpec,
    build_bleed_and_dieline_docs,
    inspect_page_for_bleed,
)
from engines.design_extractor.extractor_engine import mm_to_pt, pt_to_mm
from app.services import bleed_dieline_service


def _create_hangtag_pdf(path: Path, w_mm: float = 50.0, h_mm: float = 90.0) -> Path:
    w_pt, h_pt = mm_to_pt(w_mm), mm_to_pt(h_mm)
    doc = pymupdf.open()
    page = doc.new_page(width=w_pt, height=h_pt)
    s = page.new_shape()
    s.draw_rect(pymupdf.Rect(0, 0, w_pt, h_pt))
    s.finish(fill=(0.12, 0.35, 0.55), color=None)
    s.commit()
    page.insert_text(pymupdf.Point(mm_to_pt(10), mm_to_pt(45)), "HANGTAG 50x90", fontsize=11, color=(1, 1, 1))
    doc.save(str(path))
    doc.close()
    return path


class TestBleedDieline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_auto_bleed_modes_trimbox_spot_cutcontour_and_print_imp_compat(self) -> None:
        src = _create_hangtag_pdf(self.tmp_dir / "tag.pdf", 50.0, 90.0)

        for mode in ("edge_clamp", "mirror", "solid"):
            spec = BleedDielineSpec(
                bleed_mode=mode,
                bleed_top_mm=2.0,
                bleed_bottom_mm=2.0,
                bleed_left_mm=2.0,
                bleed_right_mm=2.0,
                cut_enabled=True,
                cut_spot_name="CutContour",
                cut_shape="rect",
                corner_radius_mm=4.0,
                include_cutcontour_on_design=True,
                export_separate_dieline=True,
                hole_enabled=True,
                hole_diameter_mm=4.0,
                hole_position="top-center",
                hole_offset_mm=7.0,
                crease_enabled=True,
                crease_axis="horizontal",
            )
            d_doc, dl_doc, geom = build_bleed_and_dieline_docs(src, 0, spec)
            try:
                self.assertAlmostEqual(geom["trim_w_mm"], 50.0, places=1)
                self.assertAlmostEqual(geom["trim_h_mm"], 90.0, places=1)
                self.assertAlmostEqual(geom["full_w_mm"], 54.0, places=1)
                self.assertAlmostEqual(geom["full_h_mm"], 94.0, places=1)

                # Verify MediaBox & TrimBox on design doc
                dp = d_doc[0]
                self.assertAlmostEqual(pt_to_mm(dp.mediabox.width), 54.0, delta=0.3)
                self.assertAlmostEqual(pt_to_mm(dp.mediabox.height), 94.0, delta=0.3)
                self.assertAlmostEqual(pt_to_mm(dp.trimbox.width), 50.0, delta=0.3)
                self.assertAlmostEqual(pt_to_mm(dp.trimbox.height), 90.0, delta=0.3)

                # Center vector text must remain untouched vector text
                self.assertIn("HANGTAG", dp.get_text())

                # Verify genuine PDF /Separation /CutContour and /Separation /Crease
                all_objs = "\n".join(d_doc.xref_object(x) for x in range(1, d_doc.xref_length()))
                self.assertIn("/Separation /CutContour", all_objs)
                self.assertIn("/Separation /Crease", all_objs)
                self.assertIn("/OP true", all_objs)

                # Bleed outer pixel must match blue fill (not white!)
                pix = dp.get_pixmap(dpi=72)
                corner_px = pix.pixel(2, 2)
                self.assertGreater(corner_px[2], corner_px[0] + 40, f"Mode {mode} outer corner should be blue")

                # Verify separate dieline doc
                self.assertIsNotNone(dl_doc)
                assert dl_doc is not None
                dl_objs = "\n".join(dl_doc.xref_object(x) for x in range(1, dl_doc.xref_length()))
                self.assertIn("/Separation /CutContour", dl_objs)
                self.assertEqual(len(dl_doc[0].get_images()), 0)

                # Verify Varaq Montaji (print_imp) Preflight & Dieline detector compatibility!
                if mode == "edge_clamp":
                    d_out = self.tmp_dir / "tag_bleed.pdf"
                    dl_out = self.tmp_dir / "tag_dieline.pdf"
                    d_doc.save(str(d_out))
                    dl_doc.save(str(dl_out))

                    print_imp_root = str(Path(__file__).resolve().parent.parent / "engines" / "print_imp")
                    if print_imp_root not in sys.path:
                        sys.path.insert(0, print_imp_root)
                    from imposition.preflight import PreflightChecker
                    from imposition.engine import ImpositionEngine

                    pf = PreflightChecker().check_pdf(str(d_out))
                    self.assertAlmostEqual(pf.trim_box_mm[0], 50.0, delta=0.4)
                    self.assertAlmostEqual(pf.trim_box_mm[1], 90.0, delta=0.4)
                    self.assertAlmostEqual(pf.detected_bleed_mm, 2.0, delta=0.2)

                    tw, th, pw, ph = ImpositionEngine.detect_dieline_trim_mm(str(dl_out))
                    self.assertAlmostEqual(tw, 50.0, delta=0.6)
                    self.assertAlmostEqual(th, 90.0, delta=0.6)
                    self.assertAlmostEqual(pw, 54.0, delta=0.4)
                    self.assertAlmostEqual(ph, 94.0, delta=0.4)
            finally:
                d_doc.close()
                if dl_doc is not None:
                    dl_doc.close()

    def test_circle_and_pill_shapes_and_service(self) -> None:
        src = _create_hangtag_pdf(self.tmp_dir / "sticker.pdf", 60.0, 60.0)
        insp = bleed_dieline_service.inspect_pdfs_for_bleed(
            uploaded_files=[("sticker.pdf", src.read_bytes())]
        )
        self.assertEqual(insp["total_pages"], 1)
        self.assertAlmostEqual(insp["items"][0]["existing_bleed_mm"], 0.0, places=1)

        res = bleed_dieline_service.run_bleed_dieline_job(
            source_job_id=insp["source_job_id"],
            bleed_mode="solid",
            bleed_top_mm=2.0,
            bleed_bottom_mm=2.0,
            bleed_left_mm=2.0,
            bleed_right_mm=2.0,
            cut_shape="circle",
            export_separate_dieline=True,
        )
        self.assertEqual(res["items_count"], 1)
        self.assertEqual(len(res["design_files"]), 1)
        self.assertEqual(len(res["dieline_files"]), 1)
        self.assertAlmostEqual(res["trim_w_mm"], 60.0, places=1)
        self.assertIsNotNone(res["zip_file"])

    def test_fastapi_bleed_dieline_endpoints_smoke(self) -> None:
        from fastapi.testclient import TestClient
        from app.api import app

        client = TestClient(app)
        src = _create_hangtag_pdf(self.tmp_dir / "api_tag.pdf", 50.0, 90.0)
        r1 = client.post(
            "/api/bleed-dieline/inspect",
            files=[("files", ("api_tag.pdf", src.read_bytes(), "application/pdf"))],
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        insp = r1.json()

        r2 = client.post(
            "/api/bleed-dieline/run",
            json={
                "source_job_id": insp["source_job_id"],
                "bleed_mode": "edge_clamp",
                "bleed_top_mm": 2.0,
                "bleed_bottom_mm": 2.0,
                "bleed_left_mm": 2.0,
                "bleed_right_mm": 2.0,
                "cut_enabled": True,
                "corner_radius_mm": 3.0,
                "hole_enabled": True,
                "export_separate_dieline": True,
            },
        )
        self.assertEqual(r2.status_code, 200, r2.text)
        data = r2.json()
        self.assertIsNotNone(data["primary_dieline_file"])
        self.assertAlmostEqual(data["trim_w_mm"], 50.0, places=1)


if __name__ == "__main__":
    unittest.main()
