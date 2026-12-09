"""Excel (.xlsx) & CSV/TSV parser and sample Excel template builder for Universal VDP."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any, Dict, List, Optional

import openpyxl
from openpyxl.styles import Font, PatternFill


def _cell_to_clean_str(val: Any) -> str:
    """Converts Excel/CSV cell values cleanly without turning EAN-13 integers into `4.62e+12`."""
    if val is None:
        return ""
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return f"{val:g}"
    return str(val).strip()


def _deduplicate_headers(raw_headers: List[str]) -> List[str]:
    seen: Dict[str, int] = {}
    out: List[str] = []
    for idx, h in enumerate(raw_headers, start=1):
        base = h.strip() or f"USTUN_{idx}"
        if base in seen:
            seen[base] += 1
            out.append(f"{base}_{seen[base]}")
        else:
            seen[base] = 1
            out.append(base)
    return out


def parse_tabular_file(filename: str, raw_bytes: bytes) -> Dict[str, Any]:
    """
    Parses `.xlsx`, `.xlsm`, `.csv`, or `.tsv` bytes into `{columns, rows, row_count, warnings}`.
    Every cell is returned as a clean string so barcodes and leading-zero codes stay intact.
    """
    ext = Path(filename or "data.csv").suffix.lower()
    warnings: List[str] = []

    if ext in (".xlsx", ".xlsm"):
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True, read_only=True)
        try:
            ws = wb.active
            if ws is None:
                raise ValueError("Excel faylda faol varaq (sheet) topilmadi.")
            raw_rows: List[List[str]] = []
            for row in ws.iter_rows(values_only=True):
                cleaned = [_cell_to_clean_str(c) for c in row]
                if any(cleaned):
                    raw_rows.append(cleaned)
        finally:
            wb.close()
    else:
        text: Optional[str] = None
        for enc in ("utf-8-sig", "utf-8", "cp1251", "latin1"):
            try:
                text = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError("CSV fayl kodirovkasini o'qib bo'lmadi.")

        lines = [ln for ln in text.splitlines() if ln.strip()]
        if not lines:
            raise ValueError("CSV fayl bo'sh.")

        first_line = lines[0]
        # Auto-detect delimiter
        delimiter = ","
        try:
            dialect = csv.Sniffer().sniff("\n".join(lines[:10]), delimiters=",;\t")
            delimiter = dialect.delimiter
        except Exception:
            counts = {d: first_line.count(d) for d in (";", "\t", ",")}
            best = max(counts.items(), key=lambda kv: kv[1])
            if best[1] > 0:
                delimiter = best[0]

        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        raw_rows = []
        for row in reader:
            cleaned = [str(c).strip() for c in row]
            if any(cleaned):
                raw_rows.append(cleaned)

    if not raw_rows:
        raise ValueError("Faylda hech qanday ma'lumot topilmadi.")

    # Trim trailing empty header columns
    header_raw = list(raw_rows[0])
    while header_raw and not header_raw[-1]:
        header_raw.pop()
    if not header_raw:
        raise ValueError("Birinchi qatorda ustun sarlavhalari (header) topilmadi.")

    columns = _deduplicate_headers(header_raw)
    data_rows: List[Dict[str, str]] = []
    for r in raw_rows[1:]:
        row_dict: Dict[str, str] = {}
        has_any = False
        for c_idx, col_name in enumerate(columns):
            val = r[c_idx] if c_idx < len(r) else ""
            row_dict[col_name] = val
            if val:
                has_any = True
        if has_any:
            data_rows.append(row_dict)

    if not data_rows:
        warnings.append("Sarlavha topildi, lekin ma'lumot qatorlari bo'sh.")

    return {
        "columns": columns,
        "rows": data_rows,
        "row_count": len(data_rows),
        "warnings": warnings,
    }


def build_sample_xlsx(
    columns: List[str],
    sample_rows: Optional[List[Dict[str, Any]]] = None,
) -> bytes:
    """Builds a clean ready-to-fill `.xlsx` template with text-formatted barcode columns."""
    cols = [c.strip() for c in columns if c and c.strip()] or ["SIZE", "ART", "EAN13", "QTY"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "VDP_Data"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1E40AF", end_color="1E40AF", fill_type="solid")

    for c_idx, col in enumerate(cols, start=1):
        cell = ws.cell(row=1, column=c_idx, value=col)
        cell.font = header_font
        cell.fill = header_fill
        ws.column_dimensions[openpyxl.utils.get_column_letter(c_idx)].width = max(14, len(col) + 4)

    rows_to_write = sample_rows
    if not rows_to_write:
        defaults_sizes = ["S", "M", "L", "XL"]
        rows_to_write = []
        for idx, sz in enumerate(defaults_sizes, start=1):
            r: Dict[str, Any] = {}
            for col in cols:
                up = col.upper()
                if "SIZE" in up or "RAZMER" in up:
                    r[col] = sz
                elif "EAN13" in up or "BARCODE" in up or "SHTRIX" in up:
                    r[col] = f"46205446869{idx}0"[:12]
                elif "EAN8" in up:
                    r[col] = f"462054{idx}"[:7]
                elif "DM" in up or "DATAMATRIX" in up or "KIZ" in up:
                    r[col] = f"0104620544686957215TEST00{idx}"
                elif "QR" in up:
                    r[col] = f"https://printgoo.uz/item/{sz}"
                elif "QTY" in up or "SONI" in up:
                    r[col] = "10"
                elif "PRICE" in up or "NARX" in up:
                    r[col] = "199 000"
                else:
                    r[col] = f"ART-2026-{sz}"
            rows_to_write.append(r)

    for r_idx, row_dict in enumerate(rows_to_write, start=2):
        for c_idx, col in enumerate(cols, start=1):
            val = _cell_to_clean_str(row_dict.get(col, ""))
            cell = ws.cell(row=r_idx, column=c_idx, value=val)
            cell.number_format = "@"

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()
