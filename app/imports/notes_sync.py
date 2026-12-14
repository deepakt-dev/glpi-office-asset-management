"""Excel Notes & Threaded Comments synchronisation into existing SQLite asset records."""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl.utils import get_column_letter

from app.core.paths import AppPaths
from app.database.connection import DatabaseManager
from app.database.repositories.settings_repo import SettingsRepository
from app.imports.column_mapper import guess_column_mapping
from app.imports.workbook_analyser import SheetMetadata, WorkbookAnalysis, analyse_file


class NotesSyncUnsupportedFileError(ValueError):
    """Raised when attempting Excel Notes sync on a file format without cell notes (e.g. CSV)."""


def compute_note_fingerprint(note_text: str, note_author: str = "") -> str:
    """Compute a deterministic SHA-256 fingerprint for a normalised Excel Note."""
    norm_text = " ".join((note_text or "").strip().split())
    norm_author = (note_author or "").strip().lower()
    return hashlib.sha256(f"{norm_text}|{norm_author}".encode("utf-8")).hexdigest()[:24]


def build_source_identity(sheet_name: str, cell_ref: str, note_type: str) -> str:
    """Build stable source identity key ``sheet|cell|note_type`` for safe re-sync updates."""
    return f"{(sheet_name or '').strip()}|{(cell_ref or '').strip().upper()}|{(note_type or 'cell_comment').strip()}"


@dataclass
class NotesSyncItem:
    """Single Excel cell Note or Threaded Comment inspected for synchronisation."""

    note_id: int
    source_workbook: str
    source_sheet: str
    source_row: int
    source_cell: str
    cell_value: str
    note_type: str  # 'cell_comment' | 'threaded_comment'
    note_author: str
    note_text: str
    note_color: str
    note_fingerprint: str
    source_identity: str
    matched_asset_id: int | None = None
    matched_asset_tag: str = ""
    matched_asset_label: str = ""
    match_method: str = ""  # cell_value | row_asset_tag | row_serial | source_row | ""
    sync_status: str = "UNMATCHED"  # NEW | UPDATED | ALREADY_SYNCED | DUPLICATE | UNMATCHED
    existing_remark_id: int | None = None
    existing_note_text: str = ""
    reason: str = ""


@dataclass
class NotesSyncPlan:
    """Dry-run inspection summary prior to modifying SQLite."""

    workbook_path: Path
    filename: str
    file_sha256: str
    total_notes_found: int = 0
    matched_notes: int = 0
    new_notes: int = 0
    updated_notes: int = 0
    already_synced_notes: int = 0
    duplicate_notes: int = 0
    unmatched_notes: int = 0
    unsupported_notes: int = 0
    sheets_scanned: list[str] = field(default_factory=list)
    items: list[NotesSyncItem] = field(default_factory=list)

    @property
    def actionable_count(self) -> int:
        return self.new_notes + self.updated_notes


def _load_existing_assets_and_remarks(
    db: DatabaseManager,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, list[dict[str, Any]]],
    dict[tuple[str, int], list[dict[str, Any]]],
    dict[int, dict[str, Any]],
    dict[int, list[dict[str, Any]]],
]:
    with db.read_conn() as conn:
        asset_rows = conn.execute(
            """
            SELECT a.id, a.asset_tag, a.serial_number, a.manufacturer, a.model,
                   a.status, a.source_sheet, a.source_row,
                   COALESCE(c.name, '') AS category_name
            FROM assets a
            LEFT JOIN asset_categories c ON c.id = a.category_id
            WHERE a.is_deleted = 0
            ORDER BY a.id ASC
            """
        ).fetchall()

        remark_rows = conn.execute(
            """
            SELECT id, asset_id, note_text, note_author, note_type,
                   source_workbook, source_sheet, source_cell, source_row,
                   note_fingerprint, source_identity
            FROM asset_remarks
            ORDER BY id ASC
            """
        ).fetchall()

    by_id: dict[int, dict[str, Any]] = {}
    by_tag: dict[str, dict[str, Any]] = {}
    by_serial: dict[str, list[dict[str, Any]]] = {}
    by_src_row: dict[tuple[str, int], list[dict[str, Any]]] = {}

    for r in asset_rows:
        d = dict(r)
        aid = int(d["id"])
        by_id[aid] = d
        tag_u = str(d.get("asset_tag") or "").strip().upper()
        if tag_u:
            by_tag[tag_u] = d
        ser_u = str(d.get("serial_number") or "").strip().upper()
        if ser_u:
            by_serial.setdefault(ser_u, []).append(d)
        ss = str(d.get("source_sheet") or "").strip().lower()
        sr = d.get("source_row")
        if ss and sr is not None:
            by_src_row.setdefault((ss, int(sr)), []).append(d)

    remarks_by_asset: dict[int, list[dict[str, Any]]] = {}
    for r in remark_rows:
        d = dict(r)
        remarks_by_asset.setdefault(int(d["asset_id"]), []).append(d)

    return by_tag, by_serial, by_src_row, by_id, remarks_by_asset


def _collect_sheet_cell_notes(sheet: SheetMetadata) -> list[tuple[int, int, dict[str, str]]]:
    """Return sorted (row_1based, col_0based, note_dict) entries across a worksheet."""
    collected: list[tuple[int, int, dict[str, str]]] = []
    positions = sorted(set(sheet.cell_notes_map.keys()) | {k for k, v in sheet.cell_styles.items() if v[1]})
    for r_num, c_idx in positions:
        rich = sheet.cell_notes_map.get((r_num, c_idx))
        if not rich:
            col_c, col_t = sheet.cell_styles.get((r_num, c_idx), ("", ""))
            if col_t:
                rich = [{
                    "note_text": col_t,
                    "note_author": "",
                    "note_color": col_c or "neutral",
                    "note_type": "cell_comment",
                }]
            else:
                rich = []
        for n in rich:
            txt = str(n.get("note_text") or "").strip()
            if not txt:
                continue
            collected.append((r_num, c_idx, n))
    return collected


def _match_note_to_asset(
    sheet: SheetMetadata,
    r_num: int,
    c_idx: int,
    cell_val: str,
    row_cells: list[str],
    tag_col_idx: int | None,
    serial_col_idx: int | None,
    *,
    by_tag: dict[str, dict[str, Any]],
    by_serial: dict[str, list[dict[str, Any]]],
    by_src_row: dict[tuple[str, int], list[dict[str, Any]]],
) -> tuple[dict[str, Any] | None, str, str]:
    """
    Resolve a note cell to a unique existing active SQLite asset without guessing.
    Returns (asset_dict | None, match_method, unmatched_reason).
    """
    cell_u = cell_val.strip().upper()
    if cell_u and cell_u in by_tag:
        return by_tag[cell_u], "cell_value", ""

    if sheet.is_mixed_assignment_sheet:
        # On wide mixed staff/asset matrices (e.g. USER DETAIL), never infer a single asset from
        # employee/department cells because multiple devices can share one staff row.
        return (
            None,
            "",
            "Mixed employee/assignment sheet cell does not identify a single Asset ID directly",
        )

    row_tag = (
        row_cells[tag_col_idx].strip().upper()
        if tag_col_idx is not None and tag_col_idx < len(row_cells)
        else ""
    )
    if row_tag:
        if row_tag in by_tag:
            return by_tag[row_tag], "row_asset_tag", ""
        # Row carries an explicit Asset ID that does not exist in inventory yet: do NOT fall back to source_row!
        row_ser = (
            row_cells[serial_col_idx].strip().upper()
            if serial_col_idx is not None and serial_col_idx < len(row_cells)
            else ""
        )
        if row_ser:
            ser_hits = by_serial.get(row_ser, [])
            if len(ser_hits) == 1:
                return ser_hits[0], "row_serial", ""
            if len(ser_hits) > 1:
                return None, "", f"Serial number '{row_ser}' matches multiple assets in inventory"
        return None, "", f"Asset ID '{row_tag}' was not found in active inventory"

    row_ser = (
        row_cells[serial_col_idx].strip().upper()
        if serial_col_idx is not None and serial_col_idx < len(row_cells)
        else ""
    )
    if row_ser:
        ser_hits = by_serial.get(row_ser, [])
        if len(ser_hits) == 1:
            return ser_hits[0], "row_serial", ""
        if len(ser_hits) > 1:
            return None, "", f"Serial number '{row_ser}' matches multiple assets in inventory"

    src_hits = by_src_row.get((sheet.name.strip().lower(), r_num), [])
    if len(src_hits) == 1:
        return src_hits[0], "source_row", ""
    if len(src_hits) > 1:
        return None, "", f"Multiple assets match {sheet.name} row {r_num}"

    return None, "", f"No existing asset matched row {r_num} ({sheet.name})"


def analyse_notes_sync(
    workbook_path: Path,
    db: DatabaseManager,
    *,
    password: str | None = None,
) -> NotesSyncPlan:
    """
    Inspect an Excel (.xlsx) workbook and prepare a safe Notes-Only synchronisation plan
    against existing active assets in SQLite without writing anything.
    """
    path = Path(workbook_path)
    if path.suffix.lower() == ".csv":
        raise NotesSyncUnsupportedFileError(
            "CSV files do not support Excel cell Notes or threaded comments. Please select an .xlsx workbook."
        )

    analysis: WorkbookAnalysis = analyse_file(path, password=password)
    if analysis.file_type != "xlsx":
        raise NotesSyncUnsupportedFileError(
            "Only Excel (.xlsx) workbooks support Excel cell Notes and threaded comments."
        )

    by_tag, by_serial, by_src_row, _by_id, remarks_by_asset = _load_existing_assets_and_remarks(db)

    plan = NotesSyncPlan(
        workbook_path=path,
        filename=analysis.filename,
        file_sha256=analysis.file_sha256,
        unsupported_notes=len(analysis.skipped_non_worksheets),
        sheets_scanned=[s.name for s in analysis.sheets],
    )

    seen_in_workbook: set[tuple[int, str, str]] = set()
    seen_text_in_workbook: set[tuple[int, str, str]] = set()
    seq = 0

    for sheet in analysis.sheets:
        raw_lookup = {r_num: cells for r_num, cells in sheet.raw_rows}
        hdr_cells = raw_lookup.get(sheet.suggested_header_row, [])
        mapping = guess_column_mapping(hdr_cells) if hdr_cells and not sheet.is_mixed_assignment_sheet else {}
        tag_col_idx: int | None = next((idx for idx, fld in mapping.items() if fld == "asset_tag"), None)
        serial_col_idx: int | None = next((idx for idx, fld in mapping.items() if fld == "serial_number"), None)

        for r_num, c_idx, n in _collect_sheet_cell_notes(sheet):
            row_cells = raw_lookup.get(r_num, [])
            cell_val = row_cells[c_idx].strip() if c_idx < len(row_cells) else ""

            asset_hit, match_method, unmatch_reason = _match_note_to_asset(
                sheet,
                r_num,
                c_idx,
                cell_val,
                row_cells,
                tag_col_idx,
                serial_col_idx,
                by_tag=by_tag,
                by_serial=by_serial,
                by_src_row=by_src_row,
            )

            # Skip instructional comments placed on column header rows when they don't point to an asset
            if r_num <= sheet.suggested_header_row and asset_hit is None:
                continue

            seq += 1
            note_text = str(n.get("note_text") or "").strip()
            note_author = str(n.get("note_author") or "").strip()
            note_type = str(n.get("note_type") or "cell_comment").strip() or "cell_comment"
            note_color = str(n.get("note_color") or "neutral").strip() or "neutral"
            cell_ref = f"{get_column_letter(c_idx + 1)}{r_num}"
            fp = compute_note_fingerprint(note_text, note_author)
            src_id = build_source_identity(sheet.name, cell_ref, note_type)

            item = NotesSyncItem(
                note_id=seq,
                source_workbook=analysis.filename,
                source_sheet=sheet.name,
                source_row=r_num,
                source_cell=cell_ref,
                cell_value=cell_val,
                note_type=note_type,
                note_author=note_author,
                note_text=note_text,
                note_color=note_color,
                note_fingerprint=fp,
                source_identity=src_id,
            )

            if asset_hit is None:
                item.sync_status = "UNMATCHED"
                item.reason = unmatch_reason
                plan.unmatched_notes += 1
                plan.items.append(item)
                continue

            aid = int(asset_hit["id"])
            item.matched_asset_id = aid
            item.matched_asset_tag = str(asset_hit.get("asset_tag") or "")
            label_parts = [p for p in [asset_hit.get("category_name"), asset_hit.get("manufacturer"), asset_hit.get("model")] if p]
            item.matched_asset_label = " · ".join(str(p) for p in label_parts)
            item.match_method = match_method
            plan.matched_notes += 1

            norm_text = " ".join(note_text.split())
            wb_key = (aid, src_id, fp)
            wb_text_key = (aid, sheet.name.strip().lower(), norm_text)
            if wb_key in seen_in_workbook or wb_text_key in seen_text_in_workbook:
                item.sync_status = "DUPLICATE"
                item.reason = "Duplicate of another note already queued in this workbook"
                plan.duplicate_notes += 1
                plan.items.append(item)
                continue
            seen_in_workbook.add(wb_key)
            seen_text_in_workbook.add(wb_text_key)

            existing_list = remarks_by_asset.get(aid, [])
            exact_match = None
            same_source_match = None
            for ex in existing_list:
                ex_text = " ".join(str(ex.get("note_text") or "").strip().split())
                ex_author = str(ex.get("note_author") or "").strip().lower()
                ex_fp = str(ex.get("note_fingerprint") or "").strip() or compute_note_fingerprint(ex_text, ex_author)
                ex_sheet = str(ex.get("source_sheet") or "").strip()
                ex_cell = str(ex.get("source_cell") or "").strip().upper()
                ex_type = str(ex.get("note_type") or "remark").strip()
                ex_src_id = str(ex.get("source_identity") or "").strip() or build_source_identity(ex_sheet, ex_cell, ex_type)

                if (ex_fp == fp and ex_src_id == src_id) or (
                    ex_text == norm_text and ex_sheet.lower() == sheet.name.strip().lower() and (not ex_cell or ex_cell == cell_ref.upper())
                ):
                    exact_match = ex
                    break
                if ex_src_id == src_id and same_source_match is None:
                    same_source_match = ex

            if exact_match is not None:
                item.sync_status = "ALREADY_SYNCED"
                item.existing_remark_id = int(exact_match["id"])
                item.existing_note_text = str(exact_match.get("note_text") or "")
                item.reason = "Already synchronised with identical wording"
                plan.already_synced_notes += 1
            elif same_source_match is not None:
                # Check if target new text already exists on the same (asset, sheet, cell)
                conflict = any(
                    " ".join(str(x.get("note_text") or "").strip().split()) == norm_text
                    and str(x.get("source_sheet") or "").strip().lower() == sheet.name.strip().lower()
                    and str(x.get("source_cell") or "").strip().upper() == cell_ref.upper()
                    for x in existing_list
                )
                if conflict:
                    item.sync_status = "ALREADY_SYNCED"
                    item.reason = "Identical note already exists for this cell"
                    plan.already_synced_notes += 1
                else:
                    item.sync_status = "UPDATED"
                    item.existing_remark_id = int(same_source_match["id"])
                    item.existing_note_text = str(same_source_match.get("note_text") or "")
                    item.reason = "Existing cell note text updated in workbook"
                    plan.updated_notes += 1
            else:
                item.sync_status = "NEW"
                item.reason = "Ready to synchronise"
                plan.new_notes += 1

            plan.items.append(item)

    plan.total_notes_found = len(plan.items)
    return plan


def execute_notes_sync(
    db: DatabaseManager,
    paths: AppPaths,
    plan: NotesSyncPlan,
    *,
    unmatched_resolutions: dict[int, int] | None = None,
    create_auto_backup: bool = True,
    retain_source_copy: bool = False,
) -> dict[str, Any]:
    """
    Commit planned Excel Notes / Threaded Comments into ``asset_remarks`` inside a single
    SQLite transaction after creating & verifying an automatic safety backup.

    NEVER modifies ``assets``, ``employees``, ``assignments``, or asset statuses.
    """
    resolutions = {int(k): int(v) for k, v in (unmatched_resolutions or {}).items() if v}

    write_queue: list[tuple[NotesSyncItem, int, str]] = []
    skipped_unmatched = 0
    skipped_duplicates = plan.already_synced_notes + plan.duplicate_notes

    for item in plan.items:
        if item.sync_status in ("NEW", "UPDATED") and item.matched_asset_id:
            write_queue.append((item, int(item.matched_asset_id), item.sync_status))
        elif item.sync_status == "UNMATCHED":
            resolved_aid = resolutions.get(item.note_id)
            if resolved_aid:
                write_queue.append((item, resolved_aid, "RESOLVED_NEW"))
            else:
                skipped_unmatched += 1

    backup_info: dict[str, Any] | None = None
    if write_queue and create_auto_backup and paths.db_path.exists():
        from app.services.backup_service import BackupError, BackupService

        try:
            backup_info = BackupService(db, paths).create_backup(
                label="pre_notes_sync",
                apply_retention=True,
                reason=f"Automatic pre-sync backup (Excel Notes Sync: {plan.filename})",
            )
        except Exception as exc:
            if isinstance(exc, BackupError):
                raise
            raise BackupError(
                f"Excel Notes sync aborted because its automatic safety backup could not be created/verified: {exc}"
            ) from exc

    copied_path = ""
    if write_queue and retain_source_copy and plan.workbook_path.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = paths.import_copies_dir / f"{stamp}_{uuid.uuid4().hex[:6]}_{plan.workbook_path.name}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(plan.workbook_path, dest)
        copied_path = str(dest)

    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    inserted_cnt = 0
    updated_cnt = 0

    with db.transaction() as conn:
        for item, aid, action in write_queue:
            arow = conn.execute(
                "SELECT id, asset_tag FROM assets WHERE id = ? AND is_deleted = 0",
                (aid,),
            ).fetchone()
            if arow is None:
                skipped_unmatched += 1
                continue
            tag = str(arow["asset_tag"])

            if action == "UPDATED" and item.existing_remark_id is not None:
                cur_row = conn.execute(
                    "SELECT id, note_text, note_fingerprint FROM asset_remarks WHERE id = ? AND asset_id = ?",
                    (item.existing_remark_id, aid),
                ).fetchone()
                if cur_row is not None:
                    prev_text = str(cur_row["note_text"] or "")
                    if " ".join(prev_text.split()) == " ".join(item.note_text.split()):
                        skipped_duplicates += 1
                        continue
                    dup_check = conn.execute(
                        """
                        SELECT id FROM asset_remarks
                        WHERE asset_id = ? AND note_text = ? AND source_sheet = ? AND source_cell = ?
                        """,
                        (aid, item.note_text, item.source_sheet, item.source_cell),
                    ).fetchone()
                    if dup_check is not None:
                        skipped_duplicates += 1
                        continue
                    conn.execute(
                        """
                        UPDATE asset_remarks
                        SET note_text = ?, note_author = ?, note_color = ?, source_workbook = ?,
                            source_row = ?, note_fingerprint = ?, source_identity = ?,
                            previous_note_text = ?, synced_at = ?
                        WHERE id = ?
                        """,
                        (
                            item.note_text,
                            item.note_author,
                            item.note_color or "neutral",
                            item.source_workbook,
                            item.source_row,
                            item.note_fingerprint,
                            item.source_identity,
                            prev_text,
                            now_iso,
                            int(cur_row["id"]),
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO asset_history (asset_id, event_type, summary, old_value, new_value, actor)
                        VALUES (?, 'NOTE_UPDATED', ?, ?, ?, 'Local Operator')
                        """,
                        (
                            aid,
                            f"Excel Note updated from {item.source_sheet} cell {item.source_cell}",
                            prev_text[:200],
                            item.note_text[:200],
                        ),
                    )
                    updated_cnt += 1
                    continue

            # NEW or RESOLVED_NEW: double-check duplicate safety inside transaction
            existing_rows = conn.execute(
                """
                SELECT id, note_text, note_fingerprint, source_sheet, source_cell, note_type, source_identity
                FROM asset_remarks
                WHERE asset_id = ?
                """,
                (aid,),
            ).fetchall()
            norm_new = " ".join(item.note_text.split())
            already = False
            for ex in existing_rows:
                ex_text = " ".join(str(ex["note_text"] or "").strip().split())
                ex_sheet = str(ex["source_sheet"] or "").strip()
                ex_cell = str(ex["source_cell"] or "").strip().upper()
                ex_fp = str(ex["note_fingerprint"] or "").strip()
                ex_src = str(ex["source_identity"] or "").strip()
                if (ex_fp and ex_fp == item.note_fingerprint and ex_src == item.source_identity) or (
                    ex_text == norm_new
                    and ex_sheet.lower() == item.source_sheet.strip().lower()
                    and (not ex_cell or ex_cell == item.source_cell.upper())
                ):
                    already = True
                    break
            if already:
                skipped_duplicates += 1
                continue

            conn.execute(
                """
                INSERT OR IGNORE INTO asset_remarks (
                    asset_id, note_text, note_color, note_type, note_author,
                    source_workbook, source_sheet, source_cell, source_row,
                    note_fingerprint, source_identity, synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    item.note_text,
                    item.note_color or "neutral",
                    item.note_type,
                    item.note_author,
                    item.source_workbook,
                    item.source_sheet,
                    item.source_cell,
                    item.source_row,
                    item.note_fingerprint,
                    item.source_identity,
                    now_iso,
                ),
            )
            if conn.execute("SELECT changes()").fetchone()[0] > 0:
                conn.execute(
                    """
                    INSERT INTO asset_history (asset_id, event_type, summary, new_value, actor)
                    VALUES (?, 'NOTE_SYNCED', ?, ?, 'Local Operator')
                    """,
                    (
                        aid,
                        f"Excel Note synced from {item.source_sheet} cell {item.source_cell} ({tag})",
                        item.note_text[:200],
                    ),
                )
                inserted_cnt += 1
            else:
                skipped_duplicates += 1

    SettingsRepository(db).log_audit(
        "asset_remarks",
        plan.filename,
        "SYNC_EXCEL_NOTES",
        {
            "notes_inserted": inserted_cnt,
            "notes_updated": updated_cnt,
            "notes_skipped_duplicates": skipped_duplicates,
            "notes_unmatched_skipped": skipped_unmatched,
        },
    )

    return {
        "filename": plan.filename,
        "file_sha256": plan.file_sha256,
        "total_notes_found": plan.total_notes_found,
        "notes_inserted": inserted_cnt,
        "notes_updated": updated_cnt,
        "notes_skipped_duplicates": skipped_duplicates,
        "notes_unmatched_skipped": skipped_unmatched,
        "unsupported_notes": plan.unsupported_notes,
        "backup_file": backup_info.get("path", "") if backup_info else "",
        "copied_source_path": copied_path,
    }
