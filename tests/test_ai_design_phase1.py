"""Unit tests for AI Design Phase 1 upgrades:
- Smart Skill Router (`route_skills_for_job`)
- Font Catalog & Uzbek Cyrillic glyph detection
- Color & Otsu auto-threshold tracing (`trace_raster.py` + `vtracer` 1.0 API)
- Vertical & horizontal icon strip detection (`inspect_pdf.py`)
- Visual Self-Critique QA Auditor (`render_audit.py`)
- Workspace seeding (`render_audit.py` + `fonts_catalog.json`)
"""

from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

from app.config import BASE_DIR, CLAUDE_SKILLS_DIR
from app.services import claude_design_service as cds

PT_PER_MM = 72.0 / 25.4


def _load_script_module(rel_path: str, mod_name: str):
    path = BASE_DIR / rel_path
    spec = importlib.util.spec_from_file_location(mod_name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestSmartSkillRouter(unittest.TestCase):
    AVAIL = [
        "vectorcraft-master",
        "label-packaging-design",
        "vector-asset-sourcing",
        "pdf-vector-rebuilder",
        "my-custom-brand",
    ]

    def test_from_scratch_excludes_pdf_rebuilder_and_keeps_custom(self) -> None:
        r = cds.route_skills_for_job(
            prompt="60x40 mm kosmetika etiketkasi yarat",
            input_filenames=[],
            width_mm=60.0,
            height_mm=40.0,
            available_skills=self.AVAIL,
            auto_route=True,
        )
        self.assertEqual(r["mode"], "from_scratch")
        self.assertNotIn("pdf-vector-rebuilder", r["skills"])
        self.assertIn("vectorcraft-master", r["skills"])
        self.assertIn("label-packaging-design", r["skills"])
        self.assertIn("vector-asset-sourcing", r["skills"])
        self.assertIn("my-custom-brand", r["skills"])
        self.assertTrue(r["auto_routed"])

    def test_pdf_input_without_size_routes_to_pdf_vectorize(self) -> None:
        r = cds.route_skills_for_job(
            prompt="Ushbu PDF ni 100% vektorga o'tkaz",
            input_filenames=["care_labels.pdf"],
            width_mm=None,
            height_mm=None,
            available_skills=self.AVAIL,
            auto_route=True,
        )
        self.assertEqual(r["mode"], "pdf_vectorize")
        self.assertEqual(
            r["skills"],
            ["pdf-vector-rebuilder", "vector-asset-sourcing", "my-custom-brand"],
        )
        self.assertIn("vectorcraft-master", r["skipped_skills"])

    def test_pdf_input_with_explicit_size_redesign_routes_to_vectorcraft(self) -> None:
        r = cds.route_skills_for_job(
            prompt="Bu PDF dagi g'oyadan 80x50 mm yangi dizayn qil",
            input_filenames=["old_sample.pdf"],
            width_mm=80.0,
            height_mm=50.0,
            available_skills=self.AVAIL,
            auto_route=True,
        )
        self.assertEqual(r["mode"], "from_scratch")
        self.assertIn("vectorcraft-master", r["skills"])
        self.assertNotIn("pdf-vector-rebuilder", r["skills"])

    def test_photo_input_routes_to_photo_redesign(self) -> None:
        r = cds.route_skills_for_job(
            prompt="Shu rasmdagi etiketkani chizib ber",
            input_filenames=["photo_123.jpg"],
            width_mm=30.0,
            height_mm=70.0,
            available_skills=self.AVAIL,
            auto_route=True,
        )
        self.assertEqual(r["mode"], "photo_redesign")
        self.assertIn("vectorcraft-master", r["skills"])
        self.assertIn("vector-asset-sourcing", r["skills"])
        self.assertNotIn("pdf-vector-rebuilder", r["skills"])

    def test_manual_override_respects_requested_skills(self) -> None:
        r = cds.route_skills_for_job(
            prompt="Test",
            input_filenames=[],
            available_skills=self.AVAIL,
            requested_skills=["vectorcraft-master"],
            auto_route=False,
        )
        self.assertFalse(r["auto_routed"])
        self.assertEqual(r["skills"], ["vectorcraft-master"])


class TestFontCatalogAndSeeding(unittest.TestCase):
    def test_workspace_seeds_render_audit_and_fonts_catalog(self) -> None:
        cds.ensure_claude_workspace()
        self.assertTrue((CLAUDE_SKILLS_DIR / "vectorcraft-master" / "scripts" / "render_audit.py").is_file())
        self.assertTrue((CLAUDE_SKILLS_DIR / "vectorcraft-master" / "SKILL.md").is_file())
        self.assertTrue((CLAUDE_SKILLS_DIR / "label-packaging-design" / "SKILL.md").is_file())
        self.assertTrue(cds.CLAUDE_FONTS_CATALOG_PATH.is_file())

    def test_font_catalog_detects_bundled_arial_uzbek_cyrillic(self) -> None:
        cat = cds.write_fonts_catalog()
        self.assertGreaterEqual(cat["total_font_files"], 2)
        arial = [f for f in cat["fonts"] if f["file"].lower() == "arial.ttf"]
        self.assertTrue(arial, "Bundled arial.ttf should be discovered")
        self.assertTrue(arial[0]["ru_cyrillic"])
        self.assertTrue(arial[0]["uz_cyrillic"])
        summary = cds.get_prompt_fonts_summary()
        self.assertIn("fonts_catalog.json", summary)


class TestTraceRasterAndStripDetection(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)
        self.trace_mod = _load_script_module(
            "data/default_skills/pdf-vector-rebuilder/scripts/trace_raster.py",
            "printgoo_test_trace_raster",
        )
        self.inspect_mod = _load_script_module(
            "data/default_skills/pdf-vector-rebuilder/scripts/inspect_pdf.py",
            "printgoo_test_inspect_pdf",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_color_vs_mono_detection_and_vtracer_color(self) -> None:
        # Colorful red & gold badge on white background
        color_png = self.tmp_dir / "color_logo.png"
        img = Image.new("RGB", (160, 160), (255, 255, 255))
        dr = ImageDraw.Draw(img)
        dr.ellipse([20, 20, 140, 140], fill=(210, 30, 45))
        dr.rectangle([50, 50, 110, 110], fill=(245, 180, 20))
        img.save(color_png)

        self.assertTrue(self.trace_mod.is_colorful_image(color_png))
        out_svg = self.tmp_dir / "color_logo.svg"
        backend = self.trace_mod.trace_image_to_svg(color_png, out_svg, color_mode="auto", max_colors=6)
        self.assertEqual(backend, "vtracer-color")
        svg_text = out_svg.read_text(encoding="utf-8")
        self.assertIn("<svg", svg_text)
        self.assertIn("<path", svg_text)

        # Monochrome faded gray mark on white background -> Otsu auto threshold
        mono_png = self.tmp_dir / "faded_mono.png"
        mimg = Image.new("RGB", (120, 80), (250, 250, 250))
        mdr = ImageDraw.Draw(mimg)
        mdr.rectangle([20, 20, 100, 60], fill=(165, 165, 165))
        mimg.save(mono_png)

        self.assertFalse(self.trace_mod.is_colorful_image(mono_png))
        otsu_t = self.trace_mod.compute_otsu_threshold(mimg.convert("L"))
        self.assertGreater(otsu_t, 165)
        self.assertLess(otsu_t, 250)

        mono_svg = self.tmp_dir / "faded_mono.svg"
        mono_backend = self.trace_mod.trace_image_to_svg(mono_png, mono_svg, color_mode="binary", threshold="auto")
        self.assertIn(mono_backend, ("potrace", "vtracer-bw", "fallback"))
        self.assertIn("<svg", mono_svg.read_text(encoding="utf-8"))

    def test_horizontal_and_vertical_strip_detection(self) -> None:
        # Horizontal 4-icon strip (200x40)
        h_img = Image.new("RGB", (200, 40), (255, 255, 255))
        hdr = ImageDraw.Draw(h_img)
        for i in range(4):
            x0 = 10 + i * 48
            hdr.rectangle([x0, 6, x0 + 28, 34], outline=(0, 0, 0), width=3)
        h_buf = io.BytesIO()
        h_img.save(h_buf, format="PNG")
        orient_h, boxes_h = self.inspect_mod.detect_icon_strip_boxes(h_buf.getvalue())
        self.assertEqual(orient_h, "horizontal")
        self.assertEqual(len(boxes_h), 4)

        # Vertical 4-icon strip (40x200)
        v_img = Image.new("RGB", (40, 200), (255, 255, 255))
        vdr = ImageDraw.Draw(v_img)
        for i in range(4):
            y0 = 10 + i * 48
            vdr.rectangle([6, y0, 34, y0 + 28], outline=(0, 0, 0), width=3)
        v_buf = io.BytesIO()
        v_img.save(v_buf, format="PNG")
        orient_v, boxes_v = self.inspect_mod.detect_icon_strip_boxes(v_buf.getvalue())
        self.assertEqual(orient_v, "vertical")
        self.assertEqual(len(boxes_v), 4)


class TestRenderAuditQA(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)
        self.qa_mod = _load_script_module(
            "data/default_skills/vectorcraft-master/scripts/render_audit.py",
            "printgoo_test_render_audit",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_clean_design_passes_qa(self) -> None:
        pdf_path = self.tmp_dir / "clean_60x40.pdf"
        doc = pymupdf.open()
        page = doc.new_page(width=60 * PT_PER_MM, height=40 * PT_PER_MM)
        sh = page.new_shape()
        sh.draw_rect(page.rect)
        sh.finish(fill=(0.9, 0.5, 0.4, 0.6), color=None)
        sh.commit()
        page.insert_text(
            pymupdf.Point(15 * PT_PER_MM, 18 * PT_PER_MM),
            "AROMA LUX",
            fontsize=12,
            color=(0.0, 0.0, 0.0, 0.0),
        )
        page.insert_text(
            pymupdf.Point(15 * PT_PER_MM, 28 * PT_PER_MM),
            "50 ML",
            fontsize=8,
            color=(0.0, 0.0, 0.0, 0.0),
        )
        doc.save(str(pdf_path))
        doc.close()

        rep = self.qa_mod.audit_design_pdf(
            pdf_path,
            self.tmp_dir / "qa_clean",
            expected_w_mm=60.0,
            expected_h_mm=40.0,
            safe_mm=2.5,
            dpi=144,
        )
        self.assertTrue(rep["passed"], rep["critical_issues"])
        self.assertEqual(rep["critical_issues"], [])
        self.assertTrue(Path(rep["pages"][0]["clean_png"]).is_file())
        self.assertTrue(Path(rep["pages"][0]["qa_grid_png"]).is_file())

    def test_dirty_design_catches_overflow_overlap_and_size(self) -> None:
        pdf_path = self.tmp_dir / "dirty.pdf"
        doc = pymupdf.open()
        page = doc.new_page(width=50 * PT_PER_MM, height=30 * PT_PER_MM)
        # Overlapping texts
        page.insert_text(pymupdf.Point(12 * PT_PER_MM, 15 * PT_PER_MM), "OVERLAP ONE", fontsize=12)
        page.insert_text(pymupdf.Point(13 * PT_PER_MM, 15.5 * PT_PER_MM), "OVERLAP TWO", fontsize=12)
        # Overflowing past right edge
        page.insert_text(pymupdf.Point(40 * PT_PER_MM, 25 * PT_PER_MM), "VERY LONG OVERFLOWING TEXT", fontsize=12)
        doc.save(str(pdf_path))
        doc.close()

        rep = self.qa_mod.audit_design_pdf(
            pdf_path,
            self.tmp_dir / "qa_dirty",
            expected_w_mm=60.0,
            expected_h_mm=40.0,
            safe_mm=2.5,
            dpi=144,
        )
        self.assertFalse(rep["passed"])
        joined = "\n".join(rep["critical_issues"])
        self.assertIn("!=", joined)
        self.assertIn("overflows", joined)
        self.assertIn("overlapping", joined)

    def test_fastapi_ai_design_fonts_and_status_smoke(self) -> None:
        from fastapi.testclient import TestClient
        from app.api import app

        client = TestClient(app)
        st = client.get("/api/ai-design/status")
        self.assertEqual(st.status_code, 200)
        st_data = st.json()
        self.assertIn("fonts_count", st_data)
        self.assertTrue(st_data.get("vtracer_installed"))

        fn = client.get("/api/ai-design/fonts")
        self.assertEqual(fn.status_code, 200)
        fn_data = fn.json()
        self.assertIn("families", fn_data)
        self.assertIn("recommended_pairings", fn_data)


if __name__ == "__main__":
    unittest.main()
