---
name: pdf-vector-rebuilder
description: Analyze mixed vector+raster PDF files (including multi-page imposition sheets and repeating garment care/composition label grids) and convert/rebuild them into 100% pure CMYK vector PDFs at the EXACT original page dimensions and element placement. Use ONLY when the user provides an input .pdf file to analyze, vectorize, remove rasters from, or recreate at its original size.
---

# PDF Vector Rebuilder (100% Vector, Exact Original Size)

> **Scope Guard:** Activate this skill **ONLY** when an input `.pdf` file is provided for analysis, raster-to-vector conversion, or exact-size recreation. Do **NOT** use this skill for from-scratch designs where no input PDF is given.

## Core Strategy: Why In-Place PyMuPDF Surgery Beats Manual MCP Redraw

For mixed vector+raster PDFs — especially multi-page PDFs or dense repeating grids (e.g., 15–16 garment care labels across 2 pages with Cyrillic text, dashed fold lines, care icons, and vertical EAN-13 barcodes):
- **DO NOT** redraw 16 labels one-by-one via VectorCraft MCP tool calls (slow, prone to text/digit typos, no native barcode generator, risks 600s timeout).
- **DO NOT** image-trace EAN-13 / Code128 barcodes (tracing distorts bar widths and breaks barcode scanners!).
- **DO** use **In-Place PDF Surgery (PyMuPDF)** as the primary method:
  1. Keep the exact original page count, `MediaBox`/`CropBox`, all existing vector borders, dashed lines, Cyrillic text, and already-outlined logos untouched (`< 0.01 pt` drift).
  2. Remove **ONLY** the embedded raster images via PyMuPDF redaction (`apply_redactions(images=PDF_REDACT_IMAGE_REMOVE, graphics=PDF_REDACT_LINE_ART_NONE, text=PDF_REDACT_TEXT_NONE)`).
  3. Place crisp, **CMYK K100 `(0, 0, 0, 1)`** vector replacements at each raster's exact `bbox`.
  4. Verify **`0` embedded raster images** across the entire PDF, exact original dimensions, CMYK preflight clean, CorelDRAW `/CapHeight` compatibility, and visually inspect rendered side-by-side PNGs via `Read`.

---

## Mandatory 4-Step Workflow

Let `SKILL_DIR` be the directory containing this `SKILL.md`, and `WORK_DIR` be a temporary working folder (e.g. `<job_dir>/work_vec` or `/tmp/pdf_vec_work`).

### Step 1 — Deterministic PDF Audit (`inspect_pdf.py`)

Always run the audit script first via `Bash`:

```bash
python "<SKILL_DIR>/scripts/inspect_pdf.py" "<input.pdf>" --out "<WORK_DIR>"
```

This outputs:
- `<WORK_DIR>/audit.json` — exact page dimensions (`pt` & `mm`), vector drawing counts, text spans, font status, every raster image placement (`page`, `xref`, `bbox`, `width_pt`, `height_pt`, `dpi`, `in_form_xobject`), deduplicated unique rasters (`unique_rasters`), and automatic horizontal sub-box detection (`strip_sub_boxes`) for combined care-icon strips!
- `<WORK_DIR>/pages/page_001.png`, `page_002.png`, ... — 180 DPI visual reference renders.
- `<WORK_DIR>/rasters/xref_<N>.png` — SMask-composited cropped PNG of every unique raster image.

**Immediately inspect** `<WORK_DIR>/pages/page_001.png` (and page 2 if multi-page) plus every `<WORK_DIR>/rasters/xref_*.png` using the `Read` tool.

### Step 2 — Classify Every Unique Raster & Choose Exact Vector Replacement

| Raster Type | How to Replace (100% Vector, CMYK K100) |
|---|---|
| **Textile Care Symbols** (wash 30°C, no bleach, no tumble dry, iron 110°C, no dry clean, etc.) | Check `<SKILL_DIR>/assets/ginetex/` first (offline MIT cache), or fetch via `vector-asset-sourcing/scripts/assets.py` (always use `--cross` on plain base symbols for "do not" icons, e.g. `iconify:ginetex:bleaching --cross`). Place via `svg_k100.py` which auto-crops icon padding (`visual_bbox`) and converts to CMYK K100 with zero `W n` clipping masks. |
| **Combined Multi-Icon Strip** (e.g., 5 care icons merged into 1 horizontal or vertical raster) | Use `strip_sub_boxes` (and `strip_orientation`) from `audit.json` (auto-detects both horizontal rows and vertical columns) and place each individual `ginetex` SVG into its exact sub-box inside the strip `bbox`! |
| **EAN-13 Barcodes** (horizontal or 90°/270° rotated) | **NEVER trace!** Extract the 13-digit code from the PDF text spans near that barcode (`audit.json` / `page.get_text("words")`) or visual inspection. Draw mathematically exact GS1 K100 vector bars via `scripts/ean13_k100.py` (`rotate=0/90/180/270`; pass `bars_only=True` if the original PDF already has crisp vector digits next to raster bars!). |
| **Standard Print Marks** (EAC, CE, Mobius, recycling, flags) | Fetch clean SVG via `vector-asset-sourcing/scripts/assets.py` and place via `svg_k100.py`. |
| **Custom Client Logos / Wordmarks / Stamps** (monochrome or multi-color) | First check `audit.json` — if absent from `unique_rasters`, it is already vector and needs NO action! If it IS a raster, trace it cleanly into SVG via `scripts/trace_raster.py` (`--mode auto` automatically selects `vtracer` color tracing for multi-color logos and `potrace` with Otsu auto-threshold for monochrome marks; use `--mode color --max-colors 8` for clean spot-like brand logos), then place via `svg_k100.py` (`force_k100=False` for color logos!). |
| **Rasterized Text** | Replace with live vector text using `data/fonts/arial.ttf` (full Russian + Uzbek Cyrillic support) in CMYK K100 `(0, 0, 0, 1)`. |

### Step 3 — Execute In-Place Surgery (or Clean Rebuild Fallback)

Write and run a concise Python script in `<WORK_DIR>/rebuild.py` that imports the bundled helpers:

```python
import sys
from pathlib import Path
import pymupdf

SKILL_SCRIPTS = Path("<SKILL_DIR>/scripts")
sys.path.insert(0, str(SKILL_SCRIPTS))

from svg_k100 import remove_rasters_inplace, place_svg_k100, finalize_pdf_for_print
from ean13_k100 import draw_ean13_k100
from trace_raster import trace_image_to_svg
```

**Critical Rules during Step 3:**
1. **NEVER use `page.delete_image(xref)`** — PyMuPDF replaces deleted images with a 1×1 dummy image xref, which fails the zero-raster gate. Always use `remove_rasters_inplace(page, bboxes)` (which runs `add_redact_annot(bbox, fill=None)` + `apply_redactions(images=PDF_REDACT_IMAGE_REMOVE, graphics=PDF_REDACT_LINE_ART_NONE, text=PDF_REDACT_TEXT_NONE)`).
2. **CMYK K100 everywhere for black elements:** Use 4-tuple `(0, 0, 0, 1)` in PyMuPDF `shape.finish(fill=...)` / `insert_text(..., color=(0, 0, 0, 1))`, and always go through `place_svg_k100()` so SVG icons never leak RGB (`rg`/`RG`) into print preflight.
3. **Preserve exact page count and MediaBox/CropBox:** Never resize pages unless the user explicitly requested a different size.
4. **Full Programmatic Rebuild Fallback:** Only use `pymupdf.open()` (new doc with exact audited `width_pt × height_pt` per page) if the entire input PDF is a flat scan (0 vector drawings and 0 selectable text) or has corrupted font encodings.
5. **Direct PDF Output:** Save the final multi-page vector PDF directly to the required output path (`target_pdf_path` in Studio/Bot jobs, or `outputs/<name>.pdf` in Terminal) using `finalize_pdf_for_print(doc, output_pdf_path)` (runs `subset_fonts()`, CorelDRAW `/CapHeight` injection, and `garbage=4, deflate=True`).

### Step 4 — Mandatory Verification Gate (`verify_pdf.py`)

Before reporting completion, ALWAYS run:

```bash
python "<SKILL_DIR>/scripts/verify_pdf.py" "<input.pdf>" "<output.pdf>" --out "<WORK_DIR>/verify"
```

Check the JSON summary and visually inspect `<WORK_DIR>/verify/compare_page_001.png` (and every subsequent page) using `Read`:
- **`total_image_xrefs == 0`** and **`total_page_images == 0`** (ZERO rasters anywhere in the output PDF).
- **`dimensions_match == true`** (exact original page count & size within `0.15 mm`).
- **Preflight clean** (zero unexpected RGB warnings, zero missing fonts).
- **Visual comparison** shows crisp vector icons, razor-sharp EAN-13 barcode bars matching the original orientation and digits, exact Cyrillic text, and no shifted or clipped elements.

If ANY check fails or visual diff shows misalignment, fix `<WORK_DIR>/rebuild.py`, re-run, and re-verify until 100% clean.

---

## Batch Mode (Multiple Input PDFs — Shared Consistency)

When the user uploads **2 or more `.pdf` files** in the same job (e.g., multiple garment label sheets from the same collection/brand):
1. **Audit all input PDFs first** (`inspect_pdf.py` into separate `<WORK_DIR>/audit_01/`, `audit_02/`, ... folders).
2. **Enforce 100% cross-file visual consistency:**
   - Trace any shared brand logo/wordmark **ONCE** (e.g. `<WORK_DIR>/shared_logo.svg`) and reuse that exact SVG across every PDF in the batch.
   - Reuse the **exact same** `ginetex` SVG care icons, identical CMYK K100 `(0, 0, 0, 1)` color values, and identical `ean13_k100.py` parameters (`bwr_pt`, `OCR-B 10 BT.ttf`, orientation) across all files.
3. **Output one separate PDF per input PDF** (using the exact target filenames specified in the prompt, or `<out_dir>/<input_stem>_vector.pdf`), keeping each input PDF's own exact page count and page dimensions — **do NOT merge separate input PDFs into one file** unless the user explicitly asks to merge them.
4. **Verify every single output PDF** with `verify_pdf.py` (`total_image_xrefs == 0` and `dimensions_match == true` on every file) and visually inspect at least page 1 of each file with `Read`.

