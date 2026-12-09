"""Universal Variable Data Printing (VDP) Engine — Sizes, Articles, Barcodes, QR & DataMatrix."""

from engines.vdp.barcode_vector import (
    SUPPORTED_BARCODE_TYPES,
    draw_barcode_in_rect,
    validate_ean13,
)
from engines.vdp.data_loader import (
    build_sample_xlsx,
    parse_tabular_file,
)
from engines.vdp.vdp_engine import (
    VdpFieldSpec,
    detect_template_placeholders,
    list_available_fonts,
    render_vdp_row_to_doc,
    resolve_field_value,
    sample_zone_bg_hex,
)

__all__ = [
    "SUPPORTED_BARCODE_TYPES",
    "VdpFieldSpec",
    "build_sample_xlsx",
    "detect_template_placeholders",
    "draw_barcode_in_rect",
    "list_available_fonts",
    "parse_tabular_file",
    "render_vdp_row_to_doc",
    "resolve_field_value",
    "sample_zone_bg_hex",
    "validate_ean13",
]
