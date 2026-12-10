"""Workbook and CSV analyser handling Chartsheets, multi-row headers, and bloated empty columns."""

from __future__ import annotations

import csv
import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.packaging.relationship import RelationshipList
from openpyxl.reader.excel import ExcelReader

from app.security.validators import sha256_file, validate_import_file

MAX_SCAN_COLS = 80  # Caps bloated sheets like LAPTOP (A1:VAP224 = 14,914 cols) cleanly

HEADER_KEYWORDS = (
    "asset id", "laptop", "ptr", "scanner", "ups", "mon", "kbd", "mse", "hdd",
    "podium", "access", "serial", "sl no", "sl. no", "make", "model",
    "install date", "warranty", "supplied by", "supply order", "location",
    "dept", "department", "remarks", "remakrs", "switch description", "s.no",
)


@dataclass
class SheetMetadata:
    """Metadata and extracted table rows for a single worksheet or CSV."""

    name: str
    dimensions: str
    suggested_header_row: int
    total_non_empty_rows: int
    hidden_rows: int
    merged_cells: int
    is_mixed_assignment_sheet: bool
    warning: str = ""
    raw_rows: list[tuple[int, list[str]]] = field(default_factory=list)  # (1-based excel_row, string cells)


@dataclass
class WorkbookAnalysis:
    """Complete workbook inspection summary."""

    file_path: Path
    filename: str
    file_sha256: str
    file_type: str  # 'xlsx' or 'csv'
    skipped_non_worksheets: list[str]
    sheets: list[SheetMetadata]


def cell_to_clean_str(val: Any) -> str:
    """Convert an openpyxl/CSV cell value into string while preserving leading zeros and ISO dates."""
    if val is None:
        return ""
    if isinstance(val, dt.datetime):
        if val.hour == 0 and val.minute == 0 and val.second == 0:
            return val.strftime("%Y-%m-%d")
        return val.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(val, dt.date):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return str(val)
    return str(val)


def _trim_row_right(cells: list[str]) -> list[str]:
    end = len(cells)
    while end > 0 and cells[end - 1].strip() == "":
        end -= 1
    return cells[:end]


def _score_header_row(cells: list[str]) -> int:
    score = 0
    non_empty = [c.strip() for c in cells if c.strip()]
    if len(non_empty) < 2:
        return 0
    for c in non_empty:
        cl = c.lower()
        if any(kw in cl for kw in HEADER_KEYWORDS):
            score += 3
        elif not re.match(r"^\d+(\.\d+)?$", cl):
            score += 1
    # Penalize banner titles like ['TABLET DETAILS'] or ['TV -LIST']
    if len(non_empty) == 1:
        score = 0
    return score


def detect_header_row(raw_rows: list[tuple[int, list[str]]], sheet_name: str = "") -> int:
    """Pick the most likely header row among the first 5 non-empty rows."""
    best_row = raw_rows[0][0] if raw_rows else 1
    best_score = -1
    sn = sheet_name.strip().lower()
    for r_num, cells in raw_rows[:5]:
        sc = _score_header_row(cells)
        joined = " ".join(c.strip().lower() for c in cells if c.strip())
        # Ignore stale copy-pasted MON headers on NETWORK SWITCHS sheets
        if "switch" in sn and "mon - id" in joined:
            continue
        if r_num == 2 and ("s.no" in joined or "s no" in joined or "asset id" in joined) and sc >= best_score:
            sc += 1
        if sc > best_score:
            best_score = sc
            best_row = r_num
    return best_row


def _is_mixed_assignment_sheet(sheet_name: str, headers: list[str]) -> bool:
    sn = sheet_name.strip().lower()
    if sn in ("user detail", "with it"):
        return True
    hl = [h.strip().lower() for h in headers if h.strip()]
    signals = sum(
        1
        for kw in ("monitor", "keyboard", "mouse", "ups", "ptr", "printer", "scanner", "laptop")
        if any(kw in h and "id" in h for h in hl)
    )
    return signals >= 3


def analyse_file(path: Path) -> WorkbookAnalysis:
    """Analyse an XLSX or CSV file cleanly without executing macros."""
    validate_import_file(path)
    digest = sha256_file(path)
    ext = path.suffix.lower()

    if ext == ".csv":
        raw_rows: list[tuple[int, list[str]]] = []
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            for idx, row in enumerate(reader, start=1):
                cells = _trim_row_right([str(c) for c in row[:MAX_SCAN_COLS]])
                if any(c.strip() for c in cells):
                    raw_rows.append((idx, cells))
        hdr_row = detect_header_row(raw_rows)
        hdr_cells = next((c for r, c in raw_rows if r == hdr_row), [])
        mixed = _is_mixed_assignment_sheet(path.stem, hdr_cells)
        meta = SheetMetadata(
            name=path.stem,
            dimensions=f"CSV ({len(raw_rows)} non-empty rows)",
            suggested_header_row=hdr_row,
            total_non_empty_rows=max(0, len(raw_rows) - 1),
            hidden_rows=0,
            merged_cells=0,
            is_mixed_assignment_sheet=mixed,
            warning="Detected mixed staff-assignment structure; use hardware master sheets for asset creation." if mixed else "",
            raw_rows=raw_rows,
        )
        return WorkbookAnalysis(
            file_path=path,
            filename=path.name,
            file_sha256=digest,
            file_type="csv",
            skipped_non_worksheets=[],
            sheets=[meta],
        )

    # Guard against openpyxl bug in read_chartsheet() when a Chartsheet has no rels XML (`rels = []`)
    _orig_read_cs = ExcelReader.read_chartsheet
    def _safe_read_chartsheet(self_reader, sheet, rel):  # type: ignore[no-untyped-def]
        try:
            return _orig_read_cs(self_reader, sheet, rel)
        except AttributeError:
            if sheet.name not in self_reader.wb.sheetnames:
                cs = openpyxl.chartsheet.Chartsheet()
                cs._parent = self_reader.wb
                cs.title = sheet.name
                self_reader.wb._add_sheet(cs)
            return None

    ExcelReader.read_chartsheet = _safe_read_chartsheet  # type: ignore[method-assign]
    try:
        # XLSX loading: read_only=True streams bloated sheets cleanly without loading styles/drawings
        wb_ro = openpyxl.load_workbook(path, read_only=True, data_only=True)
        hidden_by_sheet: dict[str, int] = {}
        merged_by_sheet: dict[str, int] = {}
        try:
            wb_full = openpyxl.load_workbook(path, read_only=False, data_only=True)
            try:
                for sname in wb_full.sheetnames:
                    ws_f = wb_full[sname]
                    if hasattr(ws_f, "row_dimensions"):
                        hidden_by_sheet[sname] = sum(1 for _, dim in ws_f.row_dimensions.items() if dim.hidden)
                    if hasattr(ws_f, "merged_cells"):
                        merged_by_sheet[sname] = len(ws_f.merged_cells.ranges)
            finally:
                wb_full.close()
        except Exception:
            pass

        skipped: list[str] = []
        sheets: list[SheetMetadata] = []
        try:
            for sname in wb_ro.sheetnames:
                ws = wb_ro[sname]
                if not hasattr(ws, "iter_rows"):
                    skipped.append(sname)
                    continue

                hidden_rows = hidden_by_sheet.get(sname, 0)
                merged_cnt = merged_by_sheet.get(sname, 0)
                dims = str(getattr(ws, "dimensions", "") or "")

                # Determine active column width safely (avoids 14,914 empty columns in LAPTOP)
                raw_rows_list: list[tuple[int, list[str]]] = []
                max_col_cap = min(ws.max_column or MAX_SCAN_COLS, MAX_SCAN_COLS)
                for r_idx, row in enumerate(
                    ws.iter_rows(min_row=1, max_row=ws.max_row, min_col=1, max_col=max_col_cap, values_only=True),
                    start=1,
                ):
                    str_cells = _trim_row_right([cell_to_clean_str(v) for v in row])
                    if any(c.strip() for c in str_cells):
                        raw_rows_list.append((r_idx, str_cells))

                hdr_row = detect_header_row(raw_rows_list, sname)
                hdr_cells = next((c for r, c in raw_rows_list if r == hdr_row), [])
                mixed = _is_mixed_assignment_sheet(sname, hdr_cells)
                warn_parts = []
                if mixed:
                    warn_parts.append("Mixed staff/multi-asset assignment sheet — avoid importing as one hardware category.")
                if (ws.max_column or 0) > MAX_SCAN_COLS:
                    warn_parts.append(f"Trimmed bloated blank columns beyond col {MAX_SCAN_COLS} (sheet reported {ws.max_column}).")
                if hidden_rows > 0:
                    warn_parts.append(f"Contains {hidden_rows} hidden row(s).")
                if merged_cnt > 0:
                    warn_parts.append(f"Contains {merged_cnt} merged cell range(s).")

                data_count = sum(1 for r_num, _ in raw_rows_list if r_num > hdr_row)
                sheets.append(
                    SheetMetadata(
                        name=sname,
                        dimensions=dims,
                        suggested_header_row=hdr_row,
                        total_non_empty_rows=data_count,
                        hidden_rows=hidden_rows,
                        merged_cells=merged_cnt,
                        is_mixed_assignment_sheet=mixed,
                        warning=" ".join(warn_parts),
                        raw_rows=raw_rows_list,
                    )
                )
        finally:
            wb_ro.close()
    finally:
        ExcelReader.read_chartsheet = _orig_read_cs  # type: ignore[method-assign]

    return WorkbookAnalysis(
        file_path=path,
        filename=path.name,
        file_sha256=digest,
        file_type="xlsx",
        skipped_non_worksheets=skipped,
        sheets=sheets,
    )


def extract_sheet_table(sheet: SheetMetadata, header_row: int | None = None) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """Return normalized header list and data rows strictly after header_row."""
    h_row = header_row or sheet.suggested_header_row
    raw_hdr = next((cells for r_num, cells in sheet.raw_rows if r_num == h_row), [])
    max_len = len(raw_hdr)
    data_rows: list[tuple[int, list[str]]] = []
    for r_num, cells in sheet.raw_rows:
        if r_num > h_row:
            max_len = max(max_len, len(cells))
            data_rows.append((r_num, cells))
    headers = [raw_hdr[i].strip() if i < len(raw_hdr) else "" for i in range(max_len)]
    # Pad data rows uniformly
    padded = [(r_num, [cells[i] if i < len(cells) else "" for i in range(max_len)]) for r_num, cells in data_rows]
    return headers, padded
