"""Unit and service tests for Buklama Etiketka (1A — Folded Label Builder)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Tuple

import pymupdf

from engines.design_extractor.extractor_engine import mm_to_pt, pt_to_mm
from engines.label_folder.folder_engine import (
    FoldSpec,
    build_folded_label_doc,
    compute_fold_geometry,
)
from engines.label_imp.core.pdf_inspector import inspect_pdf_designs
from app.services import folder_service


def _create_panel_pdf(
    path: Path,
    w_mm: float = 30.0,
    h_mm: float = 60.0,
    marker_mm: Tuple[float, float, float, float] = (3.0, 4.0, 10.0, 10.0),
    marker_color: Tuple[float, float, float] = (0.1, 0.1, 0.1),
    label_text: str = "FRONT",
    bg_color: Tuple[float, float, float] | None = None,
    with_border: bool = True,
) -> Path:
    w_pt = mm_to_pt(w_mm)
    h_pt = mm_to_pt(h_mm)
    doc = pymupdf.open()
    page = doc.new_page(width=w_pt, height=h_pt)

    if bg_color is not None:
        s = page.new_shape()
        s.draw_rect(pymupdf.Rect(0, 0, w_pt, h_pt))
        s.finish(fill=bg_color, color=None)
        s.commit()

    # Asymmetric marker rectangle so rotation / placement can be verified mathematically
    mx0, my0, mx1, my1 = marker_mm
    ms = page.new_shape()
    ms.draw_rect(pymupdf.Rect(mm_to_pt(mx0), mm_to_pt(my0), mm_to_pt(mx1), mm_to_pt(my1)))
    ms.finish(fill=marker_color, color=None)
    ms.commit()

    page.insert_text(
        pymupdf.Point(mm_to_pt(5.0), mm_to_pt(h_mm * 0.5)),
        label_text,
        fontsize=8,
        color=(0, 0, 0),
    )

    if with_border:
        bs = page.new_shape()
        bs.draw_rect(pymupdf.Rect(0, 0, w_pt, h_pt))
        bs.finish(color=(0.0, 0.6, 0.2), width=mm_to_pt(0.25))
        bs.commit()

    doc.save(str(path))
    doc.close()
    return path


class TestLabelFolderEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_vertical_bottom_fold_geometry_and_180_back_rotation(self) -> None:
        """30x60 Front + 30x60 Back + 10mm top/bottom sew -> 30x140 mm, Back rotated 180°."""
        front_p = _create_panel_pdf(
            self.tmp_dir / "front.pdf",
            30.0,
            60.0,
            marker_mm=(2.0, 3.0, 8.0, 9.0),
            marker_color=(0.9, 0.1, 0.1),
            label_text="FRONT",
        )
        back_p = _create_panel_pdf(
            self.tmp_dir / "back.pdf",
            30.0,
            60.0,
            marker_mm=(2.0, 3.0, 8.0, 9.0),
            marker_color=(0.1, 0.2, 0.9),
            label_text="BACK",
        )
        spec = FoldSpec(
            preset="vertical-bottom-fold",
            sew_start_mm=10.0,
            sew_end_mm=10.0,
            fold_gap_mm=0.0,
            strip_inner_borders=True,
            border_mode="auto",
            fold_mark_style="dashed",
        )
        out_doc, geom = build_folded_label_doc(front_p, 0, back_p, 0, spec)
        try:
            self.assertAlmostEqual(geom.total_w_mm, 30.0, places=2)
            self.assertAlmostEqual(geom.total_h_mm, 140.0, places=2)
            self.assertEqual(geom.front_rotation, 0)
            self.assertEqual(geom.back_rotation, 180)
            self.assertAlmostEqual(geom.fold_lines_mm[0], 70.0, places=2)

            page = out_doc[0]
            self.assertAlmostEqual(pt_to_mm(page.rect.width), 30.0, places=1)
            self.assertAlmostEqual(pt_to_mm(page.rect.height), 140.0, places=1)

            # Verify ZERO W/W* clipping masks in page content stream
            stream_txt = page.read_contents().decode("latin1")
            self.assertNotIn(" W n", stream_txt)
            self.assertNotIn(" W* n", stream_txt)

            # Check marker positions (red=front upright at y=10+3..10+9=13..19;
            # blue=back rotated 180° inside y=70..130 -> x=30-8..30-2=22..28, y=130-9..130-3=121..127)
            drawings = page.get_drawings()
            red_rects = [
                d["rect"] for d in drawings
                if d.get("fill") and d["fill"][0] > 0.7 and d["fill"][2] < 0.3
            ]
            blue_rects = [
                d["rect"] for d in drawings
                if d.get("fill") and d["fill"][2] > 0.7 and d["fill"][0] < 0.3
            ]
            self.assertTrue(red_rects, "Front marker missing")
            self.assertTrue(blue_rects, "Back marker missing")
            rr = red_rects[0]
            br = blue_rects[0]
            self.assertAlmostEqual(pt_to_mm(rr.x0), 2.0, delta=0.5)
            self.assertAlmostEqual(pt_to_mm(rr.y0), 13.0, delta=0.5)
            self.assertAlmostEqual(pt_to_mm(br.x0), 22.0, delta=0.5)
            self.assertAlmostEqual(pt_to_mm(br.y0), 121.0, delta=0.5)

            # Verify Val Montaji (label_imp) compatibility
            out_path = self.tmp_dir / "folded_out.pdf"
            out_doc.save(str(out_path))
            inspected = inspect_pdf_designs(out_path)
            self.assertEqual(len(inspected), 1)
            self.assertAlmostEqual(inspected[0].width_mm, 30.0, delta=0.6)
            self.assertAlmostEqual(inspected[0].length_mm, 140.0, delta=0.6)
        finally:
            out_doc.close()

    def test_vertical_top_fold_horizontal_book_and_end_fold(self) -> None:
        g_top = compute_fold_geometry(
            30.0, 50.0, 30.0, 50.0,
            FoldSpec(preset="vertical-top-fold", sew_start_mm=8.0, sew_end_mm=8.0, fold_gap_mm=2.0),
        )
        self.assertAlmostEqual(g_top.total_w_mm, 30.0, places=2)
        self.assertAlmostEqual(g_top.total_h_mm, 118.0, places=2)
        # In vertical-top-fold, Back is top (y=8..58), Front is bottom (y=60..110)
        self.assertAlmostEqual(g_top.back_rect_mm[1], 8.0, places=2)  # type: ignore[index]
        self.assertAlmostEqual(g_top.front_rect_mm[1], 60.0, places=2)

        g_book = compute_fold_geometry(
            40.0, 70.0, 40.0, 70.0,
            FoldSpec(preset="horizontal-book", sew_start_mm=0.0, sew_end_mm=0.0, fold_gap_mm=0.0),
        )
        self.assertAlmostEqual(g_book.total_w_mm, 80.0, places=2)
        self.assertAlmostEqual(g_book.total_h_mm, 70.0, places=2)
        self.assertEqual(g_book.front_rotation, 0)
        self.assertEqual(g_book.back_rotation, 0)

        g_end = compute_fold_geometry(
            60.0, 25.0, None, None,
            FoldSpec(preset="end-fold", sew_start_mm=8.0, sew_end_mm=8.0, end_fold_axis="horizontal"),
        )
        self.assertAlmostEqual(g_end.total_w_mm, 76.0, places=2)
        self.assertAlmostEqual(g_end.total_h_mm, 25.0, places=2)
        self.assertIsNone(g_end.back_rect_mm)
        self.assertEqual(len(g_end.fold_lines_mm), 2)

    def test_colored_background_extension_and_blank_back(self) -> None:
        front_p = _create_panel_pdf(
            self.tmp_dir / "green_front.pdf",
            30.0,
            50.0,
            bg_color=(0.82, 0.96, 0.90),
            with_border=True,
        )
        spec = FoldSpec(
            preset="vertical-bottom-fold",
            sew_start_mm=10.0,
            sew_end_mm=10.0,
            extend_background=True,
            fold_mark_style="ticks",
            sew_mark_style="dashed",
        )
        out_doc, geom = build_folded_label_doc(front_p, 0, None, 0, spec)
        try:
            self.assertAlmostEqual(geom.total_h_mm, 120.0, places=2)
            # Sample top sewing zone & blank back center: both should carry the extended mint bg
            pix = out_doc[0].get_pixmap(dpi=72)
            top_px = pix.pixel(pix.width // 2, 5)
            bot_px = pix.pixel(pix.width // 2, pix.height - 5)
            self.assertGreater(top_px[1], top_px[0])  # Green > Red (mint fill)
            self.assertGreater(bot_px[1], bot_px[0])
        finally:
            out_doc.close()

    def test_folder_service_multi_pair(self) -> None:
        f1 = _create_panel_pdf(self.tmp_dir / "a_front.pdf", 30.0, 50.0, label_text="A1")
        b1 = _create_panel_pdf(self.tmp_dir / "a_back.pdf", 30.0, 50.0, label_text="B1")
        f2 = _create_panel_pdf(self.tmp_dir / "c_front.pdf", 30.0, 50.0, label_text="A2")

        insp = folder_service.inspect_pdfs_for_fold(
            uploaded_files=[
                ("a_front.pdf", f1.read_bytes()),
                ("a_back.pdf", b1.read_bytes()),
                ("c_front.pdf", f2.read_bytes()),
            ]
        )
        self.assertEqual(insp["total_pages"], 3)
        res = folder_service.run_fold_job(
            source_job_id=insp["source_job_id"],
            pairs=[
                {"front_id": insp["pages"][0]["id"], "back_id": insp["pages"][1]["id"]},
                {"front_id": insp["pages"][2]["id"], "back_id": insp["pages"][1]["id"]},
            ],
            preset="vertical-bottom-fold",
            sew_start_mm=10.0,
            sew_end_mm=10.0,
        )
        self.assertEqual(res["items_count"], 2)
        self.assertIsNotNone(res["combined_file"])
        self.assertIsNotNone(res["zip_file"])

    def test_fastapi_folder_endpoints_smoke(self) -> None:
        from fastapi.testclient import TestClient
        from app.api import app

        client = TestClient(app)
        f1 = _create_panel_pdf(self.tmp_dir / "api_f.pdf", 30.0, 50.0, label_text="F")
        b1 = _create_panel_pdf(self.tmp_dir / "api_b.pdf", 30.0, 50.0, label_text="B")

        resp = client.post(
            "/api/folder/inspect",
            files=[
                ("files", ("api_f.pdf", f1.read_bytes(), "application/pdf")),
                ("files", ("api_b.pdf", b1.read_bytes(), "application/pdf")),
            ],
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        insp = resp.json()
        self.assertEqual(insp["total_pages"], 2)

        run_resp = client.post(
            "/api/folder/run",
            json={
                "source_job_id": insp["source_job_id"],
                "pairs": [{"front_id": insp["pages"][0]["id"], "back_id": insp["pages"][1]["id"]}],
                "preset": "vertical-bottom-fold",
                "sew_start_mm": 10.0,
                "sew_end_mm": 10.0,
            },
        )
        self.assertEqual(run_resp.status_code, 200, run_resp.text)
        data = run_resp.json()
        self.assertEqual(data["items_count"], 1)
        self.assertAlmostEqual(data["items"][0]["height_mm"], 120.0, places=1)


if __name__ == "__main__":
    unittest.main()
