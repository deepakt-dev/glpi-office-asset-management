"""Workbook and CSV analyser handling Chartsheets, multi-row headers, and bloated empty columns."""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import logging
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import msoffcrypto
import openpyxl
from openpyxl.packaging.relationship import RelationshipList
from openpyxl.reader.excel import ExcelReader
from openpyxl.utils.cell import coordinate_to_tuple

from app.imports.excel_colors import extract_cell_fill_color, extract_theme_palette
from app.security.validators import sha256_file, validate_import_file

logger = logging.getLogger(__name__)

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
    cell_styles: dict[tuple[int, int], tuple[str, str]] = field(default_factory=dict)  # (row, col0) -> (color, comment)
    cell_notes_map: dict[tuple[int, int], list[dict[str, str]]] = field(default_factory=dict)


@dataclass
class WorkbookAnalysis:
    """Complete workbook inspection summary."""

    file_path: Path
    filename: str
    file_sha256: str
    file_type: str  # 'xlsx' or 'csv'
    skipped_non_worksheets: list[str]
    sheets: list[SheetMetadata]
    content_fingerprint: str = ""


def compute_content_fingerprint(sheets: list[SheetMetadata], *, is_csv: bool = False) -> str:
    """
    Compute a deterministic SHA-256 fingerprint over normalized cell values,
    ignoring workbook XML metadata, formatting, author timestamps, and filenames.
    """
    h = hashlib.sha256()
    for sheet in sheets:
        if not is_csv:
            h.update(f"S:{sheet.name.strip().lower()}\n".encode("utf-8"))
        for _, cells in sheet.raw_rows:
            norm = [re.sub(r"\s+", " ", c.strip()) for c in cells]
            while norm and norm[-1] == "":
                norm.pop()
            if any(norm):
                h.update(("R:" + "\x1f".join(norm) + "\n").encode("utf-8"))
    return h.hexdigest()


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


class EncryptedWorkbookError(Exception):
    """Raised when an Excel workbook requires a file-opening password."""


class InvalidWorkbookPasswordError(Exception):
    """Raised when the supplied Excel file-opening password is incorrect or decryption yields invalid data."""


def clean_excel_comment_text(raw_text: str, author: str = "") -> str:
    """
    Preserve the full Excel Note text while removing the redundant '<author>:\n'
    prefix that Excel auto-prepends when storing legacy Notes.
    """
    txt = (raw_text or "").replace("\r\n", "\n").strip()
    if not txt:
        return ""
    auth = (author or "").strip()
    if auth:
        m = re.match(rf"^{re.escape(auth)}\s*:\s*\n?(.*)$", txt, flags=re.IGNORECASE | re.DOTALL)
        if m:
            txt = m.group(1).strip()
        else:
            m2 = re.match(rf"^{re.escape(auth)}\s*\n+(.*)$", txt, flags=re.IGNORECASE | re.DOTALL)
            if m2:
                txt = m2.group(1).strip()
    return txt


def _resolve_zip_rel_target(base_dir: str, target: str) -> str:
    t = target.replace("\\", "/").lstrip("/")
    if target.startswith("/"):
        return t
    return posixpath.normpath(posixpath.join(base_dir, t))


def _extract_excel_zip_comments(
    zip_src: Path | io.BytesIO,
) -> tuple[dict[str, dict[tuple[int, int], list[dict[str, str]]]], dict[str, dict[tuple[int, int], list[dict[str, str]]]]]:
    """
    Parse modern Excel Threaded Comments (`xl/threadedComments/*.xml`) and
    legacy Excel Notes XML (`xl/comments*.xml`) directly from the .xlsx ZIP archive.
    Returns (threaded_by_sheet, legacy_by_sheet).
    """
    threaded_by_sheet: dict[str, dict[tuple[int, int], list[dict[str, str]]]] = {}
    legacy_by_sheet: dict[str, dict[tuple[int, int], list[dict[str, str]]]] = {}
    try:
        if isinstance(zip_src, io.BytesIO):
            zip_src.seek(0)
        with zipfile.ZipFile(zip_src) as zf:
            names = set(zf.namelist())
            persons: dict[str, str] = {}
            for pname in sorted(n for n in names if n.startswith("xl/persons/") and n.endswith(".xml")):
                root = ET.fromstring(zf.read(pname))
                for p in root.iter():
                    if p.tag.endswith("}person") or p.tag == "person":
                        pid = p.attrib.get("id", "")
                        dname = p.attrib.get("displayName", "") or p.attrib.get("userId", "")
                        if pid:
                            persons[pid] = dname

            # Map workbook sheet name -> worksheet xml path
            sheet_paths: dict[str, str] = {}
            if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
                wb_rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
                rel_map = {
                    el.attrib.get("Id", ""): _resolve_zip_rel_target("xl", el.attrib.get("Target", ""))
                    for el in wb_rels_root
                    if el.attrib.get("Id")
                }
                wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
                for sh in wb_root.iter():
                    if sh.tag.endswith("}sheet") or sh.tag == "sheet":
                        sname = sh.attrib.get("name", "")
                        rid = ""
                        for ak, av in sh.attrib.items():
                            if ak == "id" or ak.endswith("}id"):
                                rid = av
                                break
                        if sname and rid in rel_map:
                            sheet_paths[sname] = rel_map[rid]

            for sname, spath in sheet_paths.items():
                s_dir, s_file = posixpath.split(spath)
                rels_path = posixpath.join(s_dir, "_rels", f"{s_file}.rels")
                if rels_path not in names:
                    continue
                srels = ET.fromstring(zf.read(rels_path))
                for rel in srels:
                    rtype = rel.attrib.get("Type", "").lower()
                    target = rel.attrib.get("Target", "")
                    if not target:
                        continue
                    resolved = _resolve_zip_rel_target(s_dir, target)
                    if resolved not in names:
                        continue
                    if "threadedcomment" in rtype:
                        tc_root = ET.fromstring(zf.read(resolved))
                        s_tc = threaded_by_sheet.setdefault(sname, {})
                        for tc in tc_root.iter():
                            if not (tc.tag.endswith("}threadedComment") or tc.tag == "threadedComment"):
                                continue
                            ref = tc.attrib.get("ref", "")
                            if not ref:
                                continue
                            pid = tc.attrib.get("personId", "")
                            author = persons.get(pid, "").strip()
                            txt_el = next((ch for ch in tc if ch.tag.endswith("}text") or ch.tag == "text"), None)
                            txt = "".join(txt_el.itertext()).strip() if txt_el is not None else ""
                            if not txt:
                                continue
                            r_1, c_1 = coordinate_to_tuple(ref)
                            s_tc.setdefault((r_1, c_1 - 1), []).append({
                                "note_text": txt,
                                "note_author": author,
                                "note_color": "neutral",
                                "note_type": "threaded_comment",
                            })
                    elif rtype.endswith("/comments") or resolved.startswith("xl/comments"):
                        c_root = ET.fromstring(zf.read(resolved))
                        authors: list[str] = []
                        for auth_el in c_root.iter():
                            if auth_el.tag.endswith("}author") or auth_el.tag == "author":
                                authors.append((auth_el.text or "").strip())
                        s_leg = legacy_by_sheet.setdefault(sname, {})
                        for c_el in c_root.iter():
                            if not (c_el.tag.endswith("}comment") or c_el.tag == "comment"):
                                continue
                            ref = c_el.attrib.get("ref", "")
                            if not ref:
                                continue
                            aidx = int(c_el.attrib.get("authorId", "0") or 0)
                            author = authors[aidx] if 0 <= aidx < len(authors) else ""
                            t_parts: list[str] = []
                            for t_el in c_el.iter():
                                if t_el.tag.endswith("}t") or t_el.tag == "t":
                                    if t_el.text:
                                        t_parts.append(t_el.text)
                            clean_txt = clean_excel_comment_text("".join(t_parts), author)
                            if not clean_txt:
                                continue
                            r_1, c_1 = coordinate_to_tuple(ref)
                            s_leg.setdefault((r_1, c_1 - 1), []).append({
                                "note_text": clean_txt,
                                "note_author": author,
                                "note_color": "neutral",
                                "note_type": "cell_comment",
                            })
    except Exception as exc:
        logger.debug("ZIP comment inspection skipped/partial: %s", exc)
    return threaded_by_sheet, legacy_by_sheet


def _open_excel_source(path: Path, password: str | None = None) -> Path | io.BytesIO:
    """
    Return either `path` (for normal unencrypted .xlsx) or an in-memory decrypted BytesIO
    (for password-encrypted .xlsx). Never writes passwords or decrypted bytes to disk.
    """
    with path.open("rb") as fh:
        try:
            office_file = msoffcrypto.OfficeFile(fh)
            encrypted = bool(office_file.is_encrypted())
        except Exception:
            # Standard unencrypted ZIP-based .xlsx is not an OLE2 container
            return path

        if not encrypted:
            return path
        if password is None or password == "":
            raise EncryptedWorkbookError("This Excel file is encrypted with a file-opening password.")

        buf = io.BytesIO()
        try:
            office_file.load_key(password=password)
            office_file.decrypt(buf)
        except Exception as exc:
            raise InvalidWorkbookPasswordError("Incorrect workbook password or unsupported encryption.") from exc

        if buf.getbuffer().nbytes == 0:
            raise InvalidWorkbookPasswordError("Decryption produced an empty workbook.")
        buf.seek(0)
        return buf


def analyse_file(path: Path, password: str | None = None) -> WorkbookAnalysis:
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
            content_fingerprint=compute_content_fingerprint([meta], is_csv=True),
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
        excel_src = _open_excel_source(path, password=password)
        raw_bytes: bytes | None = excel_src.getvalue() if isinstance(excel_src, io.BytesIO) else None

        def _stream_src() -> Path | io.BytesIO:
            if raw_bytes is not None:
                return io.BytesIO(raw_bytes)
            assert isinstance(excel_src, Path)
            return excel_src

        threaded_by_sheet, legacy_by_sheet = _extract_excel_zip_comments(_stream_src())

        # XLSX loading: read_only=True streams bloated sheets cleanly without loading styles/drawings
        wb_ro = openpyxl.load_workbook(_stream_src(), read_only=True, data_only=True)
        hidden_by_sheet: dict[str, int] = {}
        merged_by_sheet: dict[str, int] = {}
        styles_by_sheet: dict[str, dict[tuple[int, int], tuple[str, str]]] = {}
        notes_by_sheet: dict[str, dict[tuple[int, int], list[dict[str, str]]]] = {}
        wb_full_ok = False
        try:
            wb_full = openpyxl.load_workbook(_stream_src(), read_only=False, data_only=True)
            try:
                theme_pal = extract_theme_palette(wb_full)
                for sname in wb_full.sheetnames:
                    ws_f = wb_full[sname]
                    if hasattr(ws_f, "row_dimensions"):
                        hidden_by_sheet[sname] = sum(1 for _, dim in ws_f.row_dimensions.items() if dim.hidden)
                    if hasattr(ws_f, "merged_cells"):
                        merged_by_sheet[sname] = len(ws_f.merged_cells.ranges)
                    if hasattr(ws_f, "iter_rows"):
                        s_styles: dict[tuple[int, int], tuple[str, str]] = {}
                        s_notes: dict[tuple[int, int], list[dict[str, str]]] = {}
                        s_tc = threaded_by_sheet.get(sname, {})
                        max_c = min(ws_f.max_column or MAX_SCAN_COLS, MAX_SCAN_COLS)
                        for r_i, row_cells in enumerate(
                            ws_f.iter_rows(min_row=1, max_row=ws_f.max_row, min_col=1, max_col=max_c, values_only=False),
                            start=1,
                        ):
                            for c_i, cell in enumerate(row_cells):
                                col_name = extract_cell_fill_color(cell, theme_pal)
                                cell_note_list: list[dict[str, str]] = []
                                tc_list = s_tc.get((r_i, c_i), [])

                                cmt_obj = getattr(cell, "comment", None)
                                if cmt_obj and cmt_obj.text:
                                    raw_cmt = str(cmt_obj.text)
                                    author = str(getattr(cmt_obj, "author", "") or "").strip()
                                    is_tc_fallback = tc_list and raw_cmt.lstrip().startswith("[Threaded comment]")
                                    if not is_tc_fallback:
                                        clean_cmt = clean_excel_comment_text(raw_cmt, author)
                                        if clean_cmt:
                                            cell_note_list.append({
                                                "note_text": clean_cmt,
                                                "note_author": author,
                                                "note_color": col_name or "neutral",
                                                "note_type": "cell_comment",
                                            })

                                for tc in tc_list:
                                    cell_note_list.append({
                                        "note_text": tc["note_text"],
                                        "note_author": tc["note_author"],
                                        "note_color": col_name or "neutral",
                                        "note_type": "threaded_comment",
                                    })

                                if cell_note_list:
                                    s_notes[(r_i, c_i)] = cell_note_list
                                    joined_txt = "\n".join(n["note_text"] for n in cell_note_list)
                                    s_styles[(r_i, c_i)] = (col_name, joined_txt)
                                elif col_name:
                                    s_styles[(r_i, c_i)] = (col_name, "")

                        # Include any legacy/threaded notes beyond scanned max_c (unlikely, defensive)
                        for pos, tc_list in s_tc.items():
                            if pos not in s_notes:
                                s_notes[pos] = [dict(t) for t in tc_list]
                                s_styles.setdefault(pos, ("", "\n".join(t["note_text"] for t in tc_list)))

                        styles_by_sheet[sname] = s_styles
                        notes_by_sheet[sname] = s_notes
                wb_full_ok = True
            finally:
                wb_full.close()
        except Exception as exc:
            logger.warning("Full workbook style/comment load failed (%s); falling back to ZIP XML comments", exc)

        if not wb_full_ok:
            for sname in set(legacy_by_sheet) | set(threaded_by_sheet):
                s_styles = styles_by_sheet.setdefault(sname, {})
                s_notes = notes_by_sheet.setdefault(sname, {})
                for pos, leg_list in legacy_by_sheet.get(sname, {}).items():
                    s_notes.setdefault(pos, []).extend(leg_list)
                for pos, tc_list in threaded_by_sheet.get(sname, {}).items():
                    s_notes.setdefault(pos, []).extend(tc_list)
                for pos, nl in s_notes.items():
                    s_styles[pos] = ("", "\n".join(n["note_text"] for n in nl))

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
                        cell_styles=styles_by_sheet.get(sname, {}),
                        cell_notes_map=notes_by_sheet.get(sname, {}),
                    )
                )
        finally:
            wb_ro.close()
    finally:
        ExcelReader.read_chartsheet = _orig_read_cs  # type: ignore[method-assign]
        if "raw_bytes" in locals() and raw_bytes is not None:
            raw_bytes = None

    return WorkbookAnalysis(
        file_path=path,
        filename=path.name,
        file_sha256=digest,
        file_type="xlsx",
        skipped_non_worksheets=skipped,
        sheets=sheets,
        content_fingerprint=compute_content_fingerprint(sheets, is_csv=False),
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
