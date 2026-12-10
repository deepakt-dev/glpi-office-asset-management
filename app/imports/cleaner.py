"""Reusable local Excel/CSV data-cleaning engine with comparison tracking and cleaned XLSX export."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Font, PatternFill

from app.imports.validator import RECOGNISED_STATUSES, parse_date_strict

MANUFACTURER_MAP = {
    "acer": "ACER",
    "acer all in one": "ACER",
    "acer laptop": "ACER",
    "dell": "DELL",
    "dell all in one": "DELL",
    "dell laptop": "DELL",
    "hp": "HP",
    "hp all in one": "HP",
    "hp laptop": "HP",
    "lenovo": "LENOVO",
    "lenova": "LENOVO",
    "lenova laptop": "LENOVO",
    "zebronic": "ZEBRONICS",
    "zebronics": "ZEBRONICS",
    "microtek": "MICROTEK",
    "microtech": "MICROTEK",
    "numeric": "NUMERIC",
    "tvse": "TVS",
    "tvs": "TVS",
    "canon": "CANON",
    "epson": "EPSON",
    "brother": "BROTHER",
    "cisco": "CISCO",
    "vertiv": "VERTIV",
    "bpe": "BPE",
    "uniline": "UNILINE",
    "logitech": "LOGITECH",
}

DEPARTMENT_MAP = {
    "f & a": "F & A",
    "f&a": "F & A",
    "finance": "F & A",
    "hr": "HR",
    "it": "IT",
    "cns": "CNS",
    "atm": "ATM",
    "security": "SECURITY",
    "engg-civil": "ENGG-CIVIL",
    "engg-elect": "ENGG-ELECT",
    "red office": "RED Office",
    "medical": "MEDICAL",
    "ops": "OPS",
}

CATEGORY_MAP = {
    "cpu": "Desktop / CPU",
    "desktop": "Desktop / CPU",
    "desktops": "Desktop / CPU",
    "laptop": "Laptops",
    "laptops": "Laptops",
    "ptr": "Printers",
    "printer": "Printers",
    "printers": "Printers",
    "scr": "Scanners",
    "scanner": "Scanners",
    "scanners": "Scanners",
    "ups": "UPS",
    "mon": "Peripherals",
    "monitor": "Peripherals",
    "kbd": "Peripherals",
    "mse": "Peripherals",
    "hdd": "Peripherals",
    "peripheral": "Peripherals",
    "peripherals": "Peripherals",
    "network": "Networking Equipment",
    "networking": "Networking Equipment",
}

NON_PRINTING_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass
class CleaningProposal:
    """Single field cleaning proposal derived from actual source cells."""

    source_row: int
    column_index: int
    field_name: str
    original_value: str
    proposed_value: str
    result: str  # 'Proposed' | 'Review' | 'Preserved'
    reason: str
    safe_auto: bool = False
    accepted: bool | None = None  # None = pending, True = accepted, False = rejected


@dataclass
class CleaningReport:
    """Complete cleaning pass output."""

    headers: list[str]
    original_rows: list[tuple[int, list[str]]]
    cleaned_rows: list[tuple[int, list[str]]]
    proposals: list[CleaningProposal] = field(default_factory=list)
    needs_review_rows: list[dict[str, Any]] = field(default_factory=list)


def _strip_clean_text(s: str) -> str:
    no_ctrl = NON_PRINTING_RE.sub("", s)
    no_nl = no_ctrl.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    return re.sub(r" {2,}", " ", no_nl.strip())


def analyse_and_propose_cleaning(
    headers: list[str],
    rows: list[tuple[int, list[str]]],
    mapping: dict[int, str],
    date_rule: str = "AUTO",
) -> CleaningReport:
    """Detect whitespace, spelling, date, currency, number-as-text, and duplicate issues without inventing values."""
    proposals: list[CleaningProposal] = []
    needs_review: list[dict[str, Any]] = []
    cleaned_rows: list[tuple[int, list[str]]] = []

    seen_exact_rows: dict[tuple[str, ...], int] = {}
    seen_ids: dict[str, int] = {}
    seen_serials: dict[str, int] = {}

    for row_num, cells in rows:
        row_out = list(cells)
        row_norm_sig = tuple(_strip_clean_text(c).upper() for c in cells)
        if any(row_norm_sig) and row_norm_sig in seen_exact_rows:
            needs_review.append({
                "source_row": row_num,
                "field": "ROW",
                "issue": "Exact duplicate row",
                "evidence": f"Matches row {seen_exact_rows[row_norm_sig]}",
            })
        elif any(row_norm_sig):
            seen_exact_rows[row_norm_sig] = row_num

        for col_idx, raw_val in enumerate(cells):
            orig = raw_val if raw_val is not None else ""
            if orig == "":
                continue
            target = mapping.get(col_idx, "")
            hname = headers[col_idx] if col_idx < len(headers) and headers[col_idx] else f"Col_{col_idx + 1}"

            # 1. Safe whitespace / line-break / non-printing character normalization
            ws_cleaned = _strip_clean_text(orig)
            if ws_cleaned != orig:
                proposals.append(
                    CleaningProposal(
                        source_row=row_num,
                        column_index=col_idx,
                        field_name=target or hname,
                        original_value=orig,
                        proposed_value=ws_cleaned,
                        result="Proposed",
                        reason="Whitespace / line break / non-printing cleanup",
                        safe_auto=True,
                        accepted=None,
                    )
                )

            base_val = ws_cleaned

            # 2. Target-aware semantic standardization
            if target == "asset_tag":
                if base_val:
                    # Preserve Asset ID formatting explicitly
                    key_u = base_val.upper()
                    if key_u in seen_ids:
                        needs_review.append({
                            "source_row": row_num,
                            "field": "Asset ID",
                            "issue": "Duplicate Asset ID",
                            "evidence": f"'{base_val}' also at row {seen_ids[key_u]}",
                        })
                    else:
                        seen_ids[key_u] = row_num
                    if "," in base_val or ";" in base_val:
                        needs_review.append({
                            "source_row": row_num,
                            "field": "Asset ID",
                            "issue": "Composite multi-asset cell",
                            "evidence": base_val,
                        })
                if ws_cleaned == orig:
                    # Record preserved meaningful leading zeros if applicable
                    if re.match(r"^[A-Z-]+0\d+$", base_val, re.I) or re.match(r"^0\d+$", base_val):
                        proposals.append(
                            CleaningProposal(
                                source_row=row_num,
                                column_index=col_idx,
                                field_name="Asset ID",
                                original_value=orig,
                                proposed_value=orig,
                                result="Preserved",
                                reason="Leading-zero identifier preserved verbatim",
                                safe_auto=False,
                                accepted=True,
                            )
                        )

            elif target == "serial_number":
                if base_val:
                    su = base_val.upper()
                    if su in ("NO ASSET", "ALL IN ONE PC", "NO SERIAL NUMBER", "NO MONITOR", "SERVER", "NO MON - SERVER"):
                        needs_review.append({
                            "source_row": row_num,
                            "field": "Serial Number",
                            "issue": "Non-serial placeholder text",
                            "evidence": base_val,
                        })
                    elif su in seen_serials:
                        needs_review.append({
                            "source_row": row_num,
                            "field": "Serial Number",
                            "issue": "Duplicate Serial Number",
                            "evidence": f"'{base_val}' also at row {seen_serials[su]}",
                        })
                    else:
                        seen_serials[su] = row_num

            elif target == "manufacturer":
                canon = MANUFACTURER_MAP.get(base_val.lower())
                if canon and canon != base_val:
                    proposals.append(
                        CleaningProposal(
                            source_row=row_num,
                            column_index=col_idx,
                            field_name="Manufacturer",
                            original_value=orig,
                            proposed_value=canon,
                            result="Proposed",
                            reason="Standardise manufacturer spelling/casing",
                            safe_auto=True,
                        )
                    )

            elif target == "department":
                canon = DEPARTMENT_MAP.get(base_val.lower())
                if canon and canon != base_val:
                    proposals.append(
                        CleaningProposal(
                            source_row=row_num,
                            column_index=col_idx,
                            field_name="Department",
                            original_value=orig,
                            proposed_value=canon,
                            result="Review",
                            reason="Department standardisation suggestion",
                            safe_auto=False,
                        )
                    )

            elif target == "category":
                canon = CATEGORY_MAP.get(base_val.lower())
                if canon and canon != base_val:
                    proposals.append(
                        CleaningProposal(
                            source_row=row_num,
                            column_index=col_idx,
                            field_name="Category",
                            original_value=orig,
                            proposed_value=canon,
                            result="Proposed",
                            reason="Standardise category label",
                            safe_auto=True,
                        )
                    )

            elif target == "status":
                canon = RECOGNISED_STATUSES.get(base_val.lower())
                if canon and canon != base_val:
                    proposals.append(
                        CleaningProposal(
                            source_row=row_num,
                            column_index=col_idx,
                            field_name="Status",
                            original_value=orig,
                            proposed_value=canon,
                            result="Proposed",
                            reason="Standardise recognised status label",
                            safe_auto=True,
                        )
                    )
                elif not canon:
                    needs_review.append({
                        "source_row": row_num,
                        "field": "Status",
                        "issue": "Unrecognised status value",
                        "evidence": base_val,
                    })

            elif target in ("purchase_date", "install_date", "warranty_start_date", "warranty_expiry_date"):
                iso, err = parse_date_strict(base_val, date_rule=date_rule)
                if err:
                    needs_review.append({
                        "source_row": row_num,
                        "field": hname,
                        "issue": "Date requires manual verification",
                        "evidence": f"{base_val} ({err})",
                    })
                elif iso and iso != base_val:
                    proposals.append(
                        CleaningProposal(
                            source_row=row_num,
                            column_index=col_idx,
                            field_name=hname,
                            original_value=orig,
                            proposed_value=iso,
                            result="Proposed",
                            reason="Convert confirmed date to ISO YYYY-MM-DD",
                            safe_auto=True,
                        )
                    )

            elif target == "purchase_value":
                # Clean currency text formatting e.g. '₹ 45,000.00' -> '45000.00'
                num_str = re.sub(r"[₹$,\s]|INR|USD", "", base_val, flags=re.I)
                if re.match(r"^\d+(?:\.\d+)?$", num_str) and num_str != base_val:
                    proposals.append(
                        CleaningProposal(
                            source_row=row_num,
                            column_index=col_idx,
                            field_name=hname,
                            original_value=orig,
                            proposed_value=num_str,
                            result="Proposed",
                            reason="Normalise currency / number stored as text",
                            safe_auto=True,
                        )
                    )

        cleaned_rows.append((row_num, row_out))

    return CleaningReport(
        headers=headers,
        original_rows=rows,
        cleaned_rows=cleaned_rows,
        proposals=proposals,
        needs_review_rows=needs_review,
    )


def apply_accepted_proposals(report: CleaningReport) -> list[tuple[int, list[str]]]:
    """Apply only accepted proposals onto cleaned_rows cleanly while leaving original_rows untouched."""
    by_row_col: dict[tuple[int, int], str] = {}
    for p in report.proposals:
        if p.accepted is True and p.proposed_value != p.original_value:
            by_row_col[(p.source_row, p.column_index)] = p.proposed_value

    updated: list[tuple[int, list[str]]] = []
    for row_num, cells in report.original_rows:
        new_cells = list(cells)
        for c_idx in range(len(new_cells)):
            if (row_num, c_idx) in by_row_col:
                new_cells[c_idx] = by_row_col[(row_num, c_idx)]
        updated.append((row_num, new_cells))
    report.cleaned_rows = updated
    return updated


def export_cleaned_workbook(output_path: Path, report: CleaningReport, sheet_title: str = "Inventory") -> Path:
    """Export Original_Data, Cleaned_Data, Change_Log, Needs_Review, and Summary worksheets."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()

    hdr_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    hdr_font = Font(bold=True, color="FFFFFF")

    def write_table(ws: Any, cols: list[str], data: list[list[Any]]) -> None:
        for ci, h in enumerate(cols, 1):
            cell = ws.cell(row=1, column=ci, value=str(h))
            cell.fill = hdr_fill
            cell.font = hdr_font
        for ri, row in enumerate(data, 2):
            for ci, val in enumerate(row, 1):
                c = ws.cell(row=ri, column=ci, value="" if val is None else str(val))
                c.number_format = "@"
        ws.freeze_panes = "A2"

    # 1. Summary
    ws_sum = wb.active
    ws_sum.title = "Summary"
    accepted_cnt = sum(1 for p in report.proposals if p.accepted is True and p.original_value != p.proposed_value)
    rejected_cnt = sum(1 for p in report.proposals if p.accepted is False)
    pending_cnt = sum(1 for p in report.proposals if p.accepted is None)
    write_table(
        ws_sum,
        ["Metric", "Value"],
        [
            ["Source Sheet", sheet_title],
            ["Original Rows", len(report.original_rows)],
            ["Total Cleaning Proposals", len(report.proposals)],
            ["Accepted Changes", accepted_cnt],
            ["Rejected Proposals", rejected_cnt],
            ["Pending Proposals", pending_cnt],
            ["Rows Flagged Needs Review", len(report.needs_review_rows)],
        ],
    )

    # 2. Original_Data
    ws_orig = wb.create_sheet("Original_Data")
    write_table(ws_orig, ["Source_Row"] + report.headers, [[r_num] + cells for r_num, cells in report.original_rows])

    # 3. Cleaned_Data
    ws_clean = wb.create_sheet("Cleaned_Data")
    write_table(ws_clean, ["Source_Row"] + report.headers, [[r_num] + cells for r_num, cells in report.cleaned_rows])

    # 4. Change_Log
    ws_chg = wb.create_sheet("Change_Log")
    write_table(
        ws_chg,
        ["Source_Row", "Field", "Original", "Proposed", "Decision", "Reason"],
        [
            [
                p.source_row,
                p.field_name,
                p.original_value,
                p.proposed_value,
                "Accepted" if p.accepted is True else ("Rejected" if p.accepted is False else "Pending"),
                p.reason,
            ]
            for p in report.proposals
        ],
    )

    # 5. Needs_Review
    ws_rev = wb.create_sheet("Needs_Review")
    write_table(
        ws_rev,
        ["Source_Row", "Field", "Issue", "Evidence"],
        [[nr["source_row"], nr["field"], nr["issue"], nr["evidence"]] for nr in report.needs_review_rows],
    )

    wb.save(output_path)
    return output_path
