"""Vector PDF Folded Label (Center-Fold / Loop-Fold / Book-Fold / End-Fold) Engine."""

from engines.label_folder.folder_engine import (
    FOLD_PRESETS,
    FoldGeometry,
    FoldSpec,
    build_folded_label_doc,
    compute_fold_geometry,
    normalize_fold_preset,
)

__all__ = [
    "FOLD_PRESETS",
    "FoldGeometry",
    "FoldSpec",
    "build_folded_label_doc",
    "compute_fold_geometry",
    "normalize_fold_preset",
]
