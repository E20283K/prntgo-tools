"""Unit and service tests for Rang Ustasi (2A — Color Inspector, Merge/Replace & Plates)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pymupdf

from engines.color_studio.color_engine import (
    ColorActionSpec,
    PlateExportOptions,
    export_color_plates,
    inspect_pdf_colors,
    remap_pdf_colors,
)
from engines.design_extractor.extractor_engine import mm_to_pt, pt_to_mm
from app.services import color_studio_service


def _create_three_color_pdf(path: Path) -> Path:
    """30x60 mm label with 2 distinct blacks (#000000 and #262626) + bright Red (#E30613)."""
    w_pt, h_pt = mm_to_pt(30.0), mm_to_pt(60.0)
    doc = pymupdf.open()
    page = doc.new_page(width=w_pt, height=h_pt)

    # Pure black rectangle
    s1 = page.new_shape()
    s1.draw_rect(pymupdf.Rect(mm_to_pt(3), mm_to_pt(4), mm_to_pt(12), mm_to_pt(14)))
    s1.finish(fill=(0.0, 0.0, 0.0), color=None)
    s1.commit()

    # Dark charcoal (#262626 -> ~0.15 gray)
    s2 = page.new_shape()
    s2.draw_rect(pymupdf.Rect(mm_to_pt(15), mm_to_pt(4), mm_to_pt(25), mm_to_pt(14)))
    s2.finish(fill=(0.15, 0.15, 0.15), color=None)
    s2.commit()

    # Bright Red logo block
    s3 = page.new_shape()
    s3.draw_rect(pymupdf.Rect(mm_to_pt(5), mm_to_pt(25), mm_to_pt(25), mm_to_pt(45)))
    s3.finish(fill=(0.89, 0.02, 0.07), color=None)
    s3.commit()

    doc.save(str(path))
    doc.close()
    return path


class TestColorStudio(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_fine_inspection_spots_two_blacks_and_red(self) -> None:
        pdf = _create_three_color_pdf(self.tmp_dir / "three.pdf")
        swatches = inspect_pdf_colors(pdf, tolerance=0.04)
        self.assertEqual(len(swatches), 3, f"Expected 3 distinct swatches, got {swatches}")
        blacks = [s for s in swatches if s.is_black_like]
        self.assertEqual(len(blacks), 2)

    def test_merge_blacks_and_delete_red_and_plates(self) -> None:
        pdf = _create_three_color_pdf(self.tmp_dir / "src.pdf")
        swatches = inspect_pdf_colors(pdf, tolerance=0.04)
        blacks = [s for s in swatches if s.is_black_like]
        reds = [s for s in swatches if not s.is_black_like]
        self.assertEqual(len(blacks), 2)
        self.assertEqual(len(reds), 1)

        # Merge second black into first black (pure K100), keep red
        actions = [
            ColorActionSpec(id=blacks[0].id, source_rgb=blacks[0].rgb, action="keep"),
            ColorActionSpec(
                id=blacks[1].id,
                source_rgb=blacks[1].rgb,
                action="merge",
                target_id=blacks[0].id,
                target_pure_k100=True,
            ),
            ColorActionSpec(id=reds[0].id, source_rgb=reds[0].rgb, action="keep"),
        ]
        merged_pdf = self.tmp_dir / "merged.pdf"
        remap_pdf_colors(pdf, merged_pdf, actions, tolerance=0.05)

        after_swatches = inspect_pdf_colors(merged_pdf, tolerance=0.04)
        self.assertEqual(len(after_swatches), 2, f"Should be 2 colors after merging blacks: {after_swatches}")

        # Export plates with Mirror X, Negative, Trapping, and Registration Marks
        plates = export_color_plates(
            merged_pdf,
            after_swatches,
            out_dir=self.tmp_dir / "plates",
            options=PlateExportOptions(
                mirror_x=True,
                negative=True,
                trapping_mm=0.15,
                registration_marks=True,
            ),
        )
        self.assertEqual(len(plates), 2)
        for pl in plates:
            pdoc = pymupdf.open(str(pl["path"]))
            try:
                # Registration marks expand 30x60 by +12mm -> 42x72mm
                self.assertAlmostEqual(pt_to_mm(pdoc[0].rect.width), 42.0, delta=0.5)
                self.assertAlmostEqual(pt_to_mm(pdoc[0].rect.height), 72.0, delta=0.5)
                stream = pdoc[0].read_contents().decode("latin1")
                self.assertIn("0 g", stream)  # negative black bg
                self.assertIn("-1 0 0 1", stream)  # mirror X
            finally:
                pdoc.close()

        # Also test delete action removes red completely
        del_pdf = self.tmp_dir / "deleted_red.pdf"
        remap_pdf_colors(
            merged_pdf,
            del_pdf,
            [
                ColorActionSpec(id=after_swatches[0].id, source_rgb=after_swatches[0].rgb, action="keep"),
                ColorActionSpec(id=after_swatches[1].id, source_rgb=after_swatches[1].rgb, action="delete"),
            ],
            tolerance=0.05,
        )
        remaining = inspect_pdf_colors(del_pdf, tolerance=0.04)
        self.assertEqual(len(remaining), 1)

    def test_color_studio_service(self) -> None:
        pdf = _create_three_color_pdf(self.tmp_dir / "srv.pdf")
        insp = color_studio_service.inspect_pdf_for_colors(
            uploaded_file=("srv.pdf", pdf.read_bytes()),
            tolerance=0.04,
        )
        self.assertEqual(len(insp["colors"]), 3)
        res = color_studio_service.run_color_studio_job(
            source_job_id=insp["source_job_id"],
            actions=[
                {**c, "action": "keep"} for c in insp["colors"]
            ],
            export_plates=True,
            mirror_x=False,
            negative=False,
            trapping_mm=0.1,
            registration_marks=False,
        )
        self.assertEqual(res["plates_count"], 3)
        self.assertIsNotNone(res["combined_plates_file"])
        self.assertIsNotNone(res["zip_file"])

    def test_fastapi_color_studio_endpoints_smoke(self) -> None:
        from fastapi.testclient import TestClient
        from app.api import app

        client = TestClient(app)
        pdf = _create_three_color_pdf(self.tmp_dir / "api_c.pdf")
        r1 = client.post(
            "/api/color-studio/inspect",
            files={"file": ("api_c.pdf", pdf.read_bytes(), "application/pdf")},
            data={"tolerance": "0.04"},
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        insp = r1.json()
        self.assertEqual(len(insp["colors"]), 3)

        r2 = client.post(
            "/api/color-studio/reinspect",
            json={"source_job_id": insp["source_job_id"], "tolerance": "0.28"},
        )
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(len(r2.json()["colors"]), 2)

        r3 = client.post(
            "/api/color-studio/run",
            json={
                "source_job_id": insp["source_job_id"],
                "actions": [{**c, "action": "keep"} for c in insp["colors"]],
                "export_plates": True,
            },
        )
        self.assertEqual(r3.status_code, 200, r3.text)
        self.assertGreaterEqual(r3.json()["plates_count"], 2)


if __name__ == "__main__":
    unittest.main()
