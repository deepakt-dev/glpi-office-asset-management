"""Optional manual GPT-assisted cleaning helper (100% offline, user-controlled, zero automatic upload)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Font, PatternFill

from app.imports.workbook_analyser import cell_to_clean_str
from app.security.validators import is_sensitive_header


def create_sanitised_workbook(
    output_path: Path,
    headers: list[str],
    rows: list[tuple[int, list[str]]],
    strip_sensitive_columns: bool = True,
    columns_to_strip: set[int] | None = None,
) -> dict[str, Any]:
    """
    Create a local sanitised XLSX workbook stripping sensitive PII and license keys
    before the user manually chooses to upload it externally.
    Never transmits data anywhere.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    stripped_indices: set[int] = set(columns_to_strip or set())
    if strip_sensitive_columns:
        for idx, h in enumerate(headers):
            if is_sensitive_header(h):
                stripped_indices.add(idx)

    kept_indices = [i for i in range(len(headers)) if i not in stripped_indices]
    kept_headers = ["Source_Row"] + [headers[i] for i in kept_indices]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sanitised_Inventory"
    fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    font = Font(bold=True, color="FFFFFF")

    for ci, h in enumerate(kept_headers, 1):
        c = ws.cell(row=1, column=ci, value=h)
        c.fill = fill
        c.font = font

    for ri, (row_num, cells) in enumerate(rows, 2):
        ws.cell(row=ri, column=1, value=str(row_num)).number_format = "@"
        for out_ci, src_idx in enumerate(kept_indices, 2):
            val = cells[src_idx] if src_idx < len(cells) else ""
            c = ws.cell(row=ri, column=out_ci, value=val)
            c.number_format = "@"

    wb.save(output_path)
    return {
        "path": str(output_path),
        "kept_headers": kept_headers[1:],
        "stripped_headers": [headers[i] for i in sorted(stripped_indices)],
        "row_count": len(rows),
    }


def compare_returned_cleaned_xlsx(
    returned_path: Path,
    original_headers: list[str],
    original_rows: list[tuple[int, list[str]]],
    existing_asset_tags: set[str],
) -> list[dict[str, Any]]:
    """
    Compare a manually cleaned XLSX returned by ChatGPT against local Original_Data
    and flag differences as Confirmed (whitespace/casing) vs Uncertain (new/changed IDs/serials).
    """
    wb = openpyxl.load_workbook(returned_path, data_only=True)
    try:
        ws = wb["Cleaned_Data"] if "Cleaned_Data" in wb.sheetnames else wb[wb.sheetnames[0]]
        ret_raw = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()

    if not ret_raw:
        return []

    ret_hdr = [cell_to_clean_str(x).strip() for x in ret_raw[0]]
    orig_by_row = {r_num: cells for r_num, cells in original_rows}
    diffs: list[dict[str, Any]] = []

    has_src_col = len(ret_hdr) > 0 and ret_hdr[0].lower() in ("source_row", "source row")
    for idx, raw_r in enumerate(ret_raw[1:], start=2):
        vals = [cell_to_clean_str(v) for v in raw_r]
        if not any(v.strip() for v in vals):
            continue
        if has_src_col and vals[0].isdigit():
            src_row = int(vals[0])
            ret_cells = vals[1:]
            col_names = ret_hdr[1:]
        else:
            src_row = original_rows[idx - 2][0] if (idx - 2) < len(original_rows) else idx
            ret_cells = vals
            col_names = ret_hdr

        orig_cells = orig_by_row.get(src_row, [])
        orig_map = {original_headers[i].strip(): (orig_cells[i] if i < len(orig_cells) else "") for i in range(len(original_headers))}

        for ci, cname in enumerate(col_names):
            new_v = ret_cells[ci].strip() if ci < len(ret_cells) else ""
            old_v = orig_map.get(cname.strip(), "")
            if new_v != old_v:
                cl = cname.lower()
                is_critical = any(k in cl for k in ("asset", "serial", "sl", "date", "user", "employee"))
                in_db = new_v.upper() in existing_asset_tags if "asset" in cl and new_v else False
                status = "Uncertain - Review Required" if (is_critical or old_v == "") else "Safe Standardisation"
                if in_db:
                    status = "Conflict - Matches Existing DB Asset ID"
                diffs.append({
                    "source_row": src_row,
                    "field": cname,
                    "original": old_v,
                    "returned": new_v,
                    "classification": status,
                })
    return diffs
