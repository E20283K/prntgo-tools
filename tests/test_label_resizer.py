"""Automated unit & integration tests for Label Frame Resizer (Ramka O'lchami)."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.jobs import get_job_dir
from app.services import resizer_service
from engines.label_resizer.resizer_engine import (
    ANCHOR_FACTORS,
    ResizeSpec,
    inspect_page_for_resize,
    mm_to_pt,
    pt_to_mm,
    resize_pdf_page_to_doc,
)


def _create_label_pdf(
    path: Path,
    w_mm: float = 30.0,
    h_mm: float = 120.0,
    with_border: bool = True,
    bg_rgb: tuple[float, float, float] | None = None,
    rotation: int = 0,
    extra_top_marker: bool = False,
) -> Path:
    """Creates a realistic vector garment care label PDF for testing."""
    doc = pymupdf.open()
    page = doc.new_page(width=mm_to_pt(w_mm), height=mm_to_pt(h_mm))

    if bg_rgb is not None:
        bg_shape = page.new_shape()
        bg_shape.draw_rect(pymupdf.Rect(0, 0, mm_to_pt(w_mm), mm_to_pt(h_mm)))
        bg_shape.finish(fill=bg_rgb, color=None)
        bg_shape.commit()

    # Interior artwork box (10x10 mm square centered horizontally, 40 mm from top)
    art_shape = page.new_shape()
    art_rect = pymupdf.Rect(
        mm_to_pt(w_mm / 2 - 5.0),
        mm_to_pt(40.0),
        mm_to_pt(w_mm / 2 + 5.0),
        mm_to_pt(50.0),
    )
    art_shape.draw_rect(art_rect)
    art_color = (1.0, 1.0, 1.0) if bg_rgb else (0.0, 0.0, 0.0)
    art_shape.finish(fill=art_color, color=None)
    art_shape.commit()

    # Interior text
    text_color = (1.0, 1.0, 1.0) if bg_rgb else (0.0, 0.0, 0.0)
    page.insert_text(
        pymupdf.Point(mm_to_pt(4.0), mm_to_pt(20.0)),
        "W26WSWS05C",
        fontsize=8,
        color=text_color,
    )

    if extra_top_marker:
        mk = page.new_shape()
        mk.draw_rect(pymupdf.Rect(mm_to_pt(5.0), mm_to_pt(2.0), mm_to_pt(10.0), mm_to_pt(5.0)))
        mk.finish(fill=(0.8, 0.1, 0.1), color=None)
        mk.commit()

    if with_border:
        b_shape = page.new_shape()
        b_shape.draw_rect(pymupdf.Rect(0, 0, mm_to_pt(w_mm), mm_to_pt(h_mm)))
        b_shape.finish(color=(0.0, 0.0, 0.0), width=mm_to_pt(0.2))
        b_shape.commit()

    if rotation in (90, 180, 270):
        page.set_rotation(rotation)

    doc.save(str(path))
    doc.close()
    return path


def _find_inner_art_rect_mm(page: pymupdf.Page) -> pymupdf.Rect:
    """Locates our 10x10 mm interior square drawing in visual mm coordinates."""
    for d in page.get_drawings():
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        w = pt_to_mm(r.width)
        h = pt_to_mm(r.height)
        if abs(w - 10.0) < 0.3 and abs(h - 10.0) < 0.3:
            return pymupdf.Rect(
                pt_to_mm(r.x0),
                pt_to_mm(r.y0),
                pt_to_mm(r.x1),
                pt_to_mm(r.y1),
            )
    raise AssertionError("Interior 10x10 mm artwork square not found!")


class TestLabelResizerEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="test_resizer_"))
        self.created_job_ids: list[str] = []

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        for jid in self.created_job_ids:
            try:
                jdir = get_job_dir(jid)
                shutil.rmtree(jdir, ignore_errors=True)
            except Exception:
                pass

    def test_bottom_center_sewing_allowance_30x120_to_30x130(self) -> None:
        src_pdf = _create_label_pdf(self.tmp_dir / "label_30x120.pdf", 30.0, 120.0, with_border=True)

        spec = ResizeSpec(
            mode="exact",
            target_w_mm=30.0,
            target_h_mm=130.0,
            anchor="bottom-center",
            border_mode="auto",
        )
        out_doc, geom, src_meta = resize_pdf_page_to_doc(src_pdf, 0, spec)
        try:
            self.assertTrue(src_meta.has_outer_border)
            self.assertAlmostEqual(geom.pad_top_mm, 10.0, places=2)
            self.assertAlmostEqual(geom.pad_bottom_mm, 0.0, places=2)

            page = out_doc[0]
            self.assertAlmostEqual(pt_to_mm(page.rect.width), 30.0, delta=0.05)
            self.assertAlmostEqual(pt_to_mm(page.rect.height), 130.0, delta=0.05)

            # Interior 10x10 mm square stays 10x10 mm (unscaled) and shifted down by +10 mm
            art_mm = _find_inner_art_rect_mm(page)
            self.assertAlmostEqual(art_mm.width, 10.0, delta=0.05)
            self.assertAlmostEqual(art_mm.height, 10.0, delta=0.05)
            self.assertAlmostEqual(art_mm.x0, 10.0, delta=0.1)
            self.assertAlmostEqual(art_mm.y0, 50.0, delta=0.1)  # was 40.0 + 10.0 top pad

            # Text preserved and unscaled
            txt = page.get_text("text")
            self.assertIn("W26WSWS05C", txt)

            # New outer border matches 30x130 mm; old 30x120 mm border is gone
            out_meta = inspect_page_for_resize(page, 0)
            self.assertTrue(out_meta.has_outer_border)
            old_borders = [
                d for d in page.get_drawings()
                if d.get("color") is not None
                and abs(pt_to_mm(d["rect"].height) - 120.0) < 0.5
            ]
            self.assertEqual(len(old_borders), 0, "Old 30x120 border must be removed")

            # No CorelDRAW-breaking clipping masks (`W n` / `W* n`)
            stream_txt = page.read_contents().decode("latin1", errors="ignore")
            self.assertNotIn(" W n", stream_txt)
            self.assertNotIn(" W* n", stream_txt)
        finally:
            out_doc.close()

    def test_all_9_anchors_exact_displacement(self) -> None:
        src_pdf = _create_label_pdf(self.tmp_dir / "anchors.pdf", 30.0, 120.0, with_border=True)
        for anchor_key, (fx, fy) in ANCHOR_FACTORS.items():
            with self.subTest(anchor=anchor_key):
                spec = ResizeSpec(
                    mode="exact",
                    target_w_mm=40.0,  # dw = +10
                    target_h_mm=140.0,  # dh = +20
                    anchor=anchor_key,
                    border_mode="auto",
                )
                out_doc, geom, _ = resize_pdf_page_to_doc(src_pdf, 0, spec)
                try:
                    page = out_doc[0]
                    self.assertAlmostEqual(pt_to_mm(page.rect.width), 40.0, delta=0.05)
                    self.assertAlmostEqual(pt_to_mm(page.rect.height), 140.0, delta=0.05)
                    art_mm = _find_inner_art_rect_mm(page)
                    expected_x0 = 10.0 + 10.0 * fx
                    expected_y0 = 40.0 + 20.0 * fy
                    self.assertAlmostEqual(art_mm.x0, expected_x0, delta=0.15)
                    self.assertAlmostEqual(art_mm.y0, expected_y0, delta=0.15)
                    self.assertAlmostEqual(art_mm.width, 10.0, delta=0.05)
                    self.assertAlmostEqual(art_mm.height, 10.0, delta=0.05)
                finally:
                    out_doc.close()

    def test_border_modes_auto_always_none(self) -> None:
        borderless_pdf = _create_label_pdf(self.tmp_dir / "borderless.pdf", 30.0, 120.0, with_border=False)
        bordered_pdf = _create_label_pdf(self.tmp_dir / "bordered.pdf", 30.0, 120.0, with_border=True)

        # Auto on borderless -> stays borderless
        d1, _, _ = resize_pdf_page_to_doc(
            borderless_pdf, 0, ResizeSpec(mode="delta", delta_h_mm=10.0, border_mode="auto")
        )
        try:
            self.assertFalse(inspect_page_for_resize(d1[0]).has_outer_border)
        finally:
            d1.close()

        # Always on borderless -> draws outer border
        d2, _, _ = resize_pdf_page_to_doc(
            borderless_pdf, 0, ResizeSpec(mode="delta", delta_h_mm=10.0, border_mode="always", border_width_mm=0.25)
        )
        try:
            meta2 = inspect_page_for_resize(d2[0])
            self.assertTrue(meta2.has_outer_border)
            self.assertAlmostEqual(meta2.border_width_mm, 0.25, delta=0.05)
        finally:
            d2.close()

        # None on bordered -> removes border completely
        d3, _, _ = resize_pdf_page_to_doc(
            bordered_pdf, 0, ResizeSpec(mode="delta", delta_h_mm=10.0, border_mode="none")
        )
        try:
            self.assertFalse(inspect_page_for_resize(d3[0]).has_outer_border)
        finally:
            d3.close()

    def test_colored_background_extend_on_and_off(self) -> None:
        dark_pdf = _create_label_pdf(
            self.tmp_dir / "dark_satin.pdf",
            30.0,
            120.0,
            with_border=False,
            bg_rgb=(0.1, 0.15, 0.2),
        )

        # extend_background=True -> top added 10mm strip is dark
        d_on, _, _ = resize_pdf_page_to_doc(
            dark_pdf,
            0,
            ResizeSpec(mode="delta", delta_h_mm=10.0, anchor="bottom-center", extend_background=True),
        )
        try:
            pix = d_on[0].get_pixmap(dpi=72, alpha=False)
            r, g, b = pix.pixel(pix.width // 2, 4)  # top 4px inside added sewing zone
            self.assertLess(r, 60)
            self.assertLess(g, 70)
            self.assertLess(b, 80)
        finally:
            d_on.close()

        # extend_background=False -> top added 10mm strip stays white
        d_off, _, _ = resize_pdf_page_to_doc(
            dark_pdf,
            0,
            ResizeSpec(mode="delta", delta_h_mm=10.0, anchor="bottom-center", extend_background=False),
        )
        try:
            pix = d_off[0].get_pixmap(dpi=72, alpha=False)
            r, g, b = pix.pixel(pix.width // 2, 4)
            self.assertGreater(r, 245)
            self.assertGreater(g, 245)
            self.assertGreater(b, 245)
        finally:
            d_off.close()

    def test_stitch_marks_dashed_and_ticks(self) -> None:
        src_pdf = _create_label_pdf(self.tmp_dir / "stitch.pdf", 30.0, 120.0, with_border=True)

        # Dashed line at y = 10 mm from top spanning full 30 mm width
        d_dash, _, _ = resize_pdf_page_to_doc(
            src_pdf,
            0,
            ResizeSpec(
                mode="delta",
                delta_h_mm=10.0,
                anchor="bottom-center",
                stitch_mark_enabled=True,
                stitch_mark_style="dashed",
            ),
        )
        try:
            seam_lines = [
                d for d in d_dash[0].get_drawings()
                if abs(pt_to_mm(d["rect"].y0) - 10.0) < 0.3
                and abs(pt_to_mm(d["rect"].height)) < 0.4
                and abs(pt_to_mm(d["rect"].width) - 30.0) < 0.5
            ]
            self.assertGreaterEqual(len(seam_lines), 1, "Dashed seam line at y=10mm not found")
        finally:
            d_dash.close()

        # Ticks style: two 2 mm side ticks at y = 10 mm
        d_ticks, _, _ = resize_pdf_page_to_doc(
            src_pdf,
            0,
            ResizeSpec(
                mode="delta",
                delta_h_mm=10.0,
                anchor="bottom-center",
                stitch_mark_enabled=True,
                stitch_mark_style="ticks",
            ),
        )
        try:
            seam_drawings = [
                d for d in d_ticks[0].get_drawings()
                if abs(pt_to_mm(d["rect"].y0) - 10.0) < 0.3
                and abs(pt_to_mm(d["rect"].height)) < 0.4
            ]
            self.assertGreaterEqual(len(seam_drawings), 1)
            # In ticks mode, stroke drawing contains 2 short 2mm segments (items)
            tick_items = [it for d in seam_drawings for it in d.get("items", []) if it[0] == "l"]
            self.assertEqual(len(tick_items), 2)
            for it in tick_items:
                seg_len_mm = abs(pt_to_mm(it[2].x - it[1].x))
                self.assertAlmostEqual(seg_len_mm, 2.0, delta=0.15)
        finally:
            d_ticks.close()

    def test_shrink_removes_outside_vectors(self) -> None:
        src_pdf = _create_label_pdf(
            self.tmp_dir / "shrink.pdf",
            30.0,
            120.0,
            with_border=True,
            extra_top_marker=True,
        )
        d_sh, geom, _ = resize_pdf_page_to_doc(
            src_pdf,
            0,
            ResizeSpec(mode="exact", target_w_mm=30.0, target_h_mm=110.0, anchor="bottom-center"),
        )
        try:
            self.assertAlmostEqual(geom.pad_top_mm, -10.0, places=2)
            page = d_sh[0]
            self.assertAlmostEqual(pt_to_mm(page.rect.height), 110.0, delta=0.05)

            # Red top marker (was at y=2..5mm, outside top 10mm cut) must be surgically dropped
            red_markers = [
                d for d in page.get_drawings()
                if d.get("fill") and d["fill"][0] > 0.6 and d["fill"][1] < 0.3
            ]
            self.assertEqual(len(red_markers), 0, "Off-page top marker should be removed on shrink")

            # Main 10x10 interior artwork survives at y = 40 - 10 = 30 mm
            art_mm = _find_inner_art_rect_mm(page)
            self.assertAlmostEqual(art_mm.y0, 30.0, delta=0.15)
        finally:
            d_sh.close()

    def test_rotated_90_page(self) -> None:
        # Create 120x30 page rotated 90 deg -> visually 30x120 mm
        rot_pdf = _create_label_pdf(self.tmp_dir / "rotated.pdf", 120.0, 30.0, with_border=True, rotation=90)
        d_out, geom, src_meta = resize_pdf_page_to_doc(
            rot_pdf,
            0,
            ResizeSpec(mode="exact", target_w_mm=30.0, target_h_mm=130.0, anchor="bottom-center"),
        )
        try:
            self.assertAlmostEqual(src_meta.width_mm, 30.0, delta=0.1)
            self.assertAlmostEqual(src_meta.height_mm, 120.0, delta=0.1)
            self.assertEqual(d_out[0].rotation, 0)
            self.assertAlmostEqual(pt_to_mm(d_out[0].rect.width), 30.0, delta=0.05)
            self.assertAlmostEqual(pt_to_mm(d_out[0].rect.height), 130.0, delta=0.05)
            self.assertIn("W26WSWS05C", d_out[0].get_text("text"))
        finally:
            d_out.close()

    def test_val_montaji_pdf_inspector_compatibility(self) -> None:
        """Verifies Val Montaji's pdf_inspector reads the exact resized 30x130 mm label cleanly."""
        label_imp_root = str(ROOT_DIR / "engines" / "label_imp")
        if label_imp_root not in sys.path:
            sys.path.insert(0, label_imp_root)
        from core.pdf_inspector import inspect_pdf_designs

        src_pdf = _create_label_pdf(self.tmp_dir / "for_val.pdf", 30.0, 120.0, with_border=True)
        out_doc, _, _ = resize_pdf_page_to_doc(
            src_pdf,
            0,
            ResizeSpec(mode="exact", target_w_mm=30.0, target_h_mm=130.0, anchor="bottom-center"),
        )
        out_path = self.tmp_dir / "resized_30x130.pdf"
        out_doc.save(str(out_path))
        out_doc.close()

        designs = inspect_pdf_designs(out_path)
        self.assertEqual(len(designs), 1)
        self.assertAlmostEqual(designs[0].width_mm, 30.0, delta=0.1)
        self.assertAlmostEqual(designs[0].length_mm, 130.0, delta=0.1)
        self.assertTrue(designs[0].has_outer_border)

    def test_service_multipage_and_per_page_override(self) -> None:
        p1 = _create_label_pdf(self.tmp_dir / "a.pdf", 30.0, 120.0, with_border=True)
        p2 = _create_label_pdf(self.tmp_dir / "b.pdf", 40.0, 90.0, with_border=True)

        insp = resizer_service.inspect_pdfs_for_resize(
            uploaded_files=[
                ("a.pdf", p1.read_bytes()),
                ("b.pdf", p2.read_bytes()),
            ]
        )
        self.created_job_ids.append(insp["source_job_id"])
        self.assertEqual(insp["files_count"], 2)
        self.assertEqual(insp["total_pages"], 2)

        run_items = [
            {
                "id": insp["items"][0]["id"],
                "file_index": insp["items"][0]["file_index"],
                "page_index": insp["items"][0]["page_index"],
                "filename": insp["items"][0]["filename"],
                "stored_filename": insp["items"][0]["stored_filename"],
            },
            {
                "id": insp["items"][1]["id"],
                "file_index": insp["items"][1]["file_index"],
                "page_index": insp["items"][1]["page_index"],
                "filename": insp["items"][1]["filename"],
                "stored_filename": insp["items"][1]["stored_filename"],
                # Per-page override on page 2
                "mode": "delta",
                "delta_w_mm": 0.0,
                "delta_h_mm": 15.0,
                "anchor": "top-center",
            },
        ]

        res = resizer_service.run_resize_job(
            source_job_id=insp["source_job_id"],
            items=run_items,
            mode="delta",
            delta_w_mm=0.0,
            delta_h_mm=10.0,
            anchor="bottom-center",
        )
        self.created_job_ids.append(res["job_id"])

        self.assertEqual(res["items_count"], 2)
        self.assertAlmostEqual(res["items"][0]["width_mm"], 30.0, delta=0.1)
        self.assertAlmostEqual(res["items"][0]["height_mm"], 130.0, delta=0.1)
        self.assertAlmostEqual(res["items"][1]["width_mm"], 40.0, delta=0.1)
        self.assertAlmostEqual(res["items"][1]["height_mm"], 105.0, delta=0.1)
        self.assertIsNotNone(res["combined_file"])
        self.assertIsNotNone(res["zip_file"])

    def test_fastapi_endpoints_smoke(self) -> None:
        from fastapi.testclient import TestClient

        from app.api import app
        from app.auth import require_auth

        app.dependency_overrides[require_auth] = lambda: None
        try:
            client = TestClient(app)
            src_pdf = _create_label_pdf(self.tmp_dir / "api_label.pdf", 30.0, 120.0, with_border=True)

            r_insp = client.post(
                "/api/resizer/inspect",
                files=[("files", ("api_label.pdf", src_pdf.read_bytes(), "application/pdf"))],
            )
            self.assertEqual(r_insp.status_code, 200, r_insp.text)
            insp_data = r_insp.json()
            self.created_job_ids.append(insp_data["source_job_id"])
            self.assertEqual(insp_data["total_pages"], 1)

            item = insp_data["items"][0]
            r_run = client.post(
                "/api/resizer/run",
                json={
                    "source_job_id": insp_data["source_job_id"],
                    "items": [
                        {
                            "id": item["id"],
                            "file_index": item["file_index"],
                            "page_index": item["page_index"],
                            "filename": item["filename"],
                            "stored_filename": item["stored_filename"],
                        }
                    ],
                    "mode": "exact",
                    "target_w_mm": 30.0,
                    "target_h_mm": 130.0,
                    "anchor": "bottom-center",
                    "border_mode": "auto",
                    "extend_background": True,
                    "stitch_mark_enabled": True,
                    "stitch_mark_style": "dashed",
                },
            )
            self.assertEqual(r_run.status_code, 200, r_run.text)
            run_data = r_run.json()
            self.created_job_ids.append(run_data["job_id"])
            self.assertEqual(run_data["items_count"], 1)
            self.assertAlmostEqual(run_data["items"][0]["height_mm"], 130.0, delta=0.1)
        finally:
            app.dependency_overrides.pop(require_auth, None)


if __name__ == "__main__":
    unittest.main()
