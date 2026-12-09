"""Unit and service tests for Universal VDP (1D — Sizes, Articles, Barcodes, QR, DataMatrix)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pymupdf

from engines.design_extractor.extractor_engine import mm_to_pt
from engines.pdf_prep.gs_runner import get_ghostscript_info
from engines.vdp.barcode_vector import validate_ean13
from engines.vdp.data_loader import build_sample_xlsx, parse_tabular_file
from engines.vdp.vdp_engine import (
    VdpFieldSpec,
    detect_template_placeholders,
    render_vdp_row_to_doc,
)
from app.services import vdp_service


def _create_vdp_template_pdf(path: Path, bg_color=(0.85, 0.96, 0.90)) -> Path:
    """50x90 mm colored hangtag template with {{SIZE}}, {{ART}}, {{EAN13}} placeholders + static old text."""
    w_pt, h_pt = mm_to_pt(50.0), mm_to_pt(90.0)
    doc = pymupdf.open()
    page = doc.new_page(width=w_pt, height=h_pt)

    s = page.new_shape()
    s.draw_rect(pymupdf.Rect(0, 0, w_pt, h_pt))
    s.finish(fill=bg_color, color=(0.0, 0.5, 0.2), width=mm_to_pt(0.25))
    s.commit()

    page.insert_text(pymupdf.Point(mm_to_pt(10.0), mm_to_pt(15.0)), "{{ART}}", fontsize=10, color=(0, 0, 0))
    page.insert_text(pymupdf.Point(mm_to_pt(14.0), mm_to_pt(30.0)), "{{SIZE}}", fontsize=14, color=(0, 0, 0))
    page.insert_text(pymupdf.Point(mm_to_pt(10.0), mm_to_pt(45.0)), "OLD_PRICE", fontsize=9, color=(0, 0, 0))
    doc.save(str(path))
    doc.close()
    return path


class TestUniversalVdp(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ean13_validation_and_check_digit(self) -> None:
        code13, warn = validate_ean13("462054468695")
        self.assertEqual(code13, "4620544686957")
        self.assertIsNone(warn)

        fixed, warn2 = validate_ean13("4620544686950")
        self.assertEqual(fixed, "4620544686957")
        self.assertIsNotNone(warn2)

    def test_xlsx_and_csv_parsing_preserves_barcodes(self) -> None:
        xlsx_bytes = build_sample_xlsx(
            ["SIZE", "ART", "EAN13", "QTY"],
            [
                {"SIZE": "XS", "ART": "W26-001", "EAN13": "4620544686957", "QTY": "2"},
                {"SIZE": "XL", "ART": "W26-002", "EAN13": "4620544686964", "QTY": "3"},
            ],
        )
        parsed = parse_tabular_file("orders.xlsx", xlsx_bytes)
        self.assertEqual(parsed["columns"], ["SIZE", "ART", "EAN13", "QTY"])
        self.assertEqual(parsed["row_count"], 2)
        self.assertEqual(parsed["rows"][0]["EAN13"], "4620544686957")

        csv_bytes = "SIZE;ART;EAN13\nS;A-01;4620544686957\nM;A-02;4620544686964\n".encode("utf-8-sig")
        parsed_csv = parse_tabular_file("orders.csv", csv_bytes)
        self.assertEqual(parsed_csv["row_count"], 2)
        self.assertEqual(parsed_csv["rows"][1]["SIZE"], "M")

    def test_placeholder_detection_and_all_5_vector_barcodes(self) -> None:
        tpl = _create_vdp_template_pdf(self.tmp_dir / "tpl.pdf")
        doc = pymupdf.open(str(tpl))
        try:
            detected = detect_template_placeholders(doc[0])
            names = {f.name for f in detected}
            self.assertIn("ART", names)
            self.assertIn("SIZE", names)
        finally:
            doc.close()

        # Render a row with text replacement, visual cover replacement, and all 5 vector barcodes
        fields = [
            *detected,
            VdpFieldSpec(
                id="price_zone",
                name="PRICE",
                field_type="text",
                column="PRICE",
                rect_mm=(8.0, 40.0, 38.0, 48.0),
                cover_existing=True,
                cover_mode="auto",
                font_size_pt=10.0,
            ),
            VdpFieldSpec(
                id="bc_ean13",
                name="EAN13",
                field_type="ean13",
                column="EAN13",
                rect_mm=(4.0, 50.0, 46.0, 64.0),
                cover_existing=False,
            ),
            VdpFieldSpec(
                id="bc_qr",
                name="QR",
                field_type="qr",
                column="QR",
                rect_mm=(4.0, 66.0, 22.0, 84.0),
                cover_existing=False,
            ),
            VdpFieldSpec(
                id="bc_dm",
                name="DM",
                field_type="datamatrix",
                column="DM",
                rect_mm=(26.0, 66.0, 44.0, 84.0),
                cover_existing=False,
            ),
            VdpFieldSpec(
                id="cnt",
                name="SEQ",
                field_type="counter",
                rect_mm=(34.0, 4.0, 47.0, 10.0),
                cover_existing=False,
                counter_prefix="#",
                counter_start=10,
                counter_pad=3,
                font_size_pt=7.0,
            ),
        ]
        row = {
            "ART": "PG-2026-VDP",
            "SIZE": "XXL",
            "PRICE": "249 000",
            "EAN13": "462054468695",
            "QR": "https://printgoo.uz/xxl",
            "DM": "0104620544686957215ABC12345",
        }
        out_doc, warns = render_vdp_row_to_doc(tpl, 0, fields, row, row_index=2)
        try:
            self.assertEqual(warns, [])
            page = out_doc[0]
            txt = page.get_text().replace("\xad", "-").replace("\xa0", " ")
            self.assertIn("PG-2026-VDP", txt)
            self.assertIn("XXL", txt)
            self.assertIn("249 000", txt)
            self.assertIn("#012", txt)
            self.assertNotIn("OLD_PRICE", txt)
            self.assertNotIn("{{SIZE}}", txt)

            # Barcodes + QR + DataMatrix must be 100% vector (zero raster images, many vector drawings)
            self.assertEqual(len(page.get_images()), 0)
            self.assertGreater(len(page.get_drawings()), 80)
        finally:
            out_doc.close()

    def test_vdp_service_batch_unique_and_qty_and_curves(self) -> None:
        tpl = _create_vdp_template_pdf(self.tmp_dir / "tpl_srv.pdf")
        insp = vdp_service.inspect_template_for_vdp(uploaded_file=("tpl_srv.pdf", tpl.read_bytes()))
        self.assertGreaterEqual(len(insp["detected_fields"]), 2)

        fields = list(insp["detected_fields"])
        fields.append({
            "id": "c128",
            "name": "CODE128",
            "field_type": "code128",
            "column": "CODE128",
            "rect_mm": [5.0, 55.0, 45.0, 70.0],
            "cover_existing": False,
        })
        rows = [
            {"ART": "A1", "SIZE": "S", "CODE128": "A1-S", "QTY": "2"},
            {"ART": "A1", "SIZE": "M", "CODE128": "A1-M", "QTY": "3"},
        ]

        # Preview single row
        prev = vdp_service.render_vdp_preview_row(insp["source_job_id"], fields, rows[0], row_index=0)
        self.assertTrue(prev["preview_data_url"].startswith("data:image/png;base64,"))

        # Run batch with repeat_by_qty + curves (if GS available)
        gs_avail = get_ghostscript_info()["available"]
        res = vdp_service.run_vdp_job(
            source_job_id=insp["source_job_id"],
            fields=fields,
            rows=rows,
            output_mode="repeat_by_qty",
            qty_column="QTY",
            convert_to_curves=gs_avail,
        )
        self.assertEqual(res["rows_count"], 2)
        self.assertEqual(res["total_pages"], 5)
        self.assertIsNotNone(res["combined_file"])
        self.assertIsNotNone(res["zip_file"])

    def test_fastapi_vdp_endpoints_smoke(self) -> None:
        from fastapi.testclient import TestClient
        from app.api import app

        client = TestClient(app)
        tpl = _create_vdp_template_pdf(self.tmp_dir / "api_tpl.pdf")

        fonts_resp = client.get("/api/vdp/fonts")
        self.assertEqual(fonts_resp.status_code, 200)
        self.assertGreater(len(fonts_resp.json()["fonts"]), 0)

        insp_resp = client.post(
            "/api/vdp/inspect-template",
            files={"file": ("api_tpl.pdf", tpl.read_bytes(), "application/pdf")},
        )
        self.assertEqual(insp_resp.status_code, 200, insp_resp.text)
        insp = insp_resp.json()
        self.assertGreaterEqual(len(insp["detected_fields"]), 2)

        sample_resp = client.post("/api/vdp/export-sample-xlsx", json={"columns": ["ART", "SIZE", "EAN13"]})
        self.assertEqual(sample_resp.status_code, 200)
        self.assertGreater(len(sample_resp.content), 1000)

        parse_resp = client.post(
            "/api/vdp/parse-data",
            files={"file": ("sample.xlsx", sample_resp.content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(parse_resp.status_code, 200, parse_resp.text)
        parsed = parse_resp.json()
        self.assertEqual(parsed["row_count"], 4)

        run_resp = client.post(
            "/api/vdp/run",
            json={
                "source_job_id": insp["source_job_id"],
                "fields": insp["detected_fields"],
                "rows": parsed["rows"],
                "output_mode": "unique",
                "convert_to_curves": False,
            },
        )
        self.assertEqual(run_resp.status_code, 200, run_resp.text)
        self.assertEqual(run_resp.json()["rows_count"], 4)


if __name__ == "__main__":
    unittest.main()
