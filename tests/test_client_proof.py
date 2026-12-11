"""Unit and service tests for Tasdiqlash Blankasi (2C — Multilingual Client Proof Sheet)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pymupdf

from engines.client_proof.proof_engine import ProofColorEntry, ProofSpec, build_proof_sheet_doc
from engines.design_extractor.extractor_engine import mm_to_pt, pt_to_mm
from app.services import proof_service


def _create_label_pdf(path: Path, w_mm: float = 30.0, h_mm: float = 120.0, title: str = "CARE LABEL") -> Path:
    w_pt, h_pt = mm_to_pt(w_mm), mm_to_pt(h_mm)
    doc = pymupdf.open()
    page = doc.new_page(width=w_pt, height=h_pt)
    s = page.new_shape()
    s.draw_rect(pymupdf.Rect(0, 0, w_pt, h_pt))
    s.finish(fill=(0.95, 0.98, 0.96), color=(0.0, 0.5, 0.25), width=0.6)
    s.commit()
    page.insert_text(pymupdf.Point(mm_to_pt(4), mm_to_pt(30)), title, fontsize=8, color=(0, 0, 0))
    doc.save(str(path))
    doc.close()
    return path


class TestClientProof(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_uz_ru_en_landscape_and_portrait_proof_sheets(self) -> None:
        lbl = _create_label_pdf(self.tmp_dir / "label.pdf", 30.0, 120.0, "COTTON 100%")

        for lang, expected_title, orient, exp_w, exp_h in [
            ("uz", "TASDIQLASH MAKETI", "landscape", 297.0, 210.0),
            ("ru", "МАКЕТ НА УТВЕРЖДЕНИЕ", "portrait", 210.0, 297.0),
            ("en", "APPROVAL PROOF SHEET", "landscape", 297.0, 210.0),
        ]:
            spec = ProofSpec(
                language=lang,
                orientation=orient,
                order_number="№ 2026-777",
                client_name="UzTex Apparel",
                product_name="Satin Care Label",
                material="Satin oq 30mm",
                quantity="10 000 dona",
                sew_top_mm=10.0,
                fold_axis="horizontal",
                colors=[
                    ProofColorEntry(name="Qora (Black)", hex="#000000", cmyk_label="C0 M0 Y0 K100"),
                    ProofColorEntry(name="PANTONE 348 C", hex="#00843D", cmyk_label="Spot"),
                ],
            )
            pdoc = build_proof_sheet_doc([(lbl, 0, "label")], spec)
            try:
                self.assertEqual(len(pdoc), 1)
                p = pdoc[0]
                self.assertAlmostEqual(pt_to_mm(p.rect.width), exp_w, delta=0.5)
                self.assertAlmostEqual(pt_to_mm(p.rect.height), exp_h, delta=0.5)
                txt = p.get_text().replace("\xad", "-").replace("\xa0", " ")
                self.assertIn(expected_title, txt)
                self.assertIn("2026-777", txt)
                self.assertIn("30.0", txt)
                self.assertIn("120.0", txt)
                self.assertIn("PANTONE 348 C", txt)
                # PrintGoo vector logo + CAD arrows + swatches must be vector drawings
                self.assertGreater(len(p.get_drawings()), 25)
            finally:
                pdoc.close()

    def test_front_back_pairing_and_service_200dpi_png(self) -> None:
        f_pdf = _create_label_pdf(self.tmp_dir / "front.pdf", 40.0, 70.0, "FRONT SIDE")
        b_pdf = _create_label_pdf(self.tmp_dir / "back.pdf", 40.0, 70.0, "BACK SIDE")

        insp = proof_service.inspect_pdfs_for_proof(
            uploaded_files=[("front.pdf", f_pdf.read_bytes()), ("back.pdf", b_pdf.read_bytes())]
        )
        self.assertEqual(insp["total_pages"], 2)
        self.assertGreaterEqual(len(insp["detected_colors"]), 1)

        res = proof_service.run_proof_job(
            source_job_id=insp["source_job_id"],
            language="uz",
            orientation="landscape",
            order_number="PG-901",
            client_name="Test Client",
            pair_front_back=True,
        )
        self.assertEqual(res["sheet_count"], 1)
        self.assertEqual(len(res["png_files"]), 1)
        self.assertIsNotNone(res["zip_file"])

    def test_fastapi_proof_endpoints_smoke(self) -> None:
        from fastapi.testclient import TestClient
        from app.api import app

        client = TestClient(app)
        lbl = _create_label_pdf(self.tmp_dir / "api_lbl.pdf", 30.0, 100.0)
        r1 = client.post(
            "/api/proof/inspect",
            files=[("files", ("api_lbl.pdf", lbl.read_bytes(), "application/pdf"))],
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        insp = r1.json()

        r2 = client.post(
            "/api/proof/run",
            json={
                "source_job_id": insp["source_job_id"],
                "language": "ru",
                "orientation": "landscape",
                "order_number": "PG-100",
                "client_name": "Demo Brand",
            },
        )
        self.assertEqual(r2.status_code, 200, r2.text)
        data = r2.json()
        self.assertEqual(data["sheet_count"], 1)
        self.assertTrue(data["primary_png"].endswith(".png"))


if __name__ == "__main__":
    unittest.main()
