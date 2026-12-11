"""Auto-Bleed, PDF /TrimBox, /Separation /CutContour, /Crease & Hangtag Hole Engine."""

from engines.bleed_dieline.bleed_engine import (
    BleedDielineSpec,
    BleedPageMeta,
    build_bleed_and_dieline_docs,
    inspect_page_for_bleed,
)

__all__ = [
    "BleedDielineSpec",
    "BleedPageMeta",
    "build_bleed_and_dieline_docs",
    "inspect_page_for_bleed",
]
