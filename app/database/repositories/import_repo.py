"""Repository for import profiles, import batches, and row-level import logs."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.database.connection import DatabaseManager


class ImportRepository:
    """Data-access layer for reusable import profiles and batch history."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def list_profiles(self) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM import_profiles ORDER BY name COLLATE NOCASE").fetchall()]

    def save_profile(
        self,
        *,
        name: str,
        description: str = "",
        worksheet_name: str = "",
        header_row: int = 1,
        category_slug: str = "",
        subcategory_name: str = "",
        column_mapping: dict[str, str],
        transforms: dict[str, Any] | None = None,
        date_format_rule: str = "AUTO",
        header_fingerprint: str = "",
    ) -> int:
        clean = name.strip()
        if not clean:
            raise ValueError("Profile name is required.")
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT id FROM import_profiles WHERE name = ?", (clean,)).fetchone()
            if existing:
                pid = int(existing["id"])
                conn.execute(
                    """
                    UPDATE import_profiles
                    SET description = ?, worksheet_name = ?, header_row = ?, category_slug = ?,
                        subcategory_name = ?, column_mapping_json = ?, transforms_json = ?,
                        date_format_rule = ?, header_fingerprint = ?, updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (
                        description,
                        worksheet_name,
                        header_row,
                        category_slug,
                        subcategory_name,
                        json.dumps(column_mapping),
                        json.dumps(transforms or {}),
                        date_format_rule,
                        header_fingerprint,
                        pid,
                    ),
                )
                return pid
            cur = conn.execute(
                """
                INSERT INTO import_profiles
                (name, description, worksheet_name, header_row, category_slug, subcategory_name,
                 column_mapping_json, transforms_json, date_format_rule, header_fingerprint)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean,
                    description,
                    worksheet_name,
                    header_row,
                    category_slug,
                    subcategory_name,
                    json.dumps(column_mapping),
                    json.dumps(transforms or {}),
                    date_format_rule,
                    header_fingerprint,
                ),
            )
            return int(cur.lastrowid)

    def create_batch(
        self,
        conn: sqlite3.Connection,
        *,
        original_filename: str,
        copied_source_path: str,
        file_sha256: str,
        worksheet_name: str,
        profile_id: int | None,
        profile_name: str,
        category_slug: str,
        total_rows: int,
        imported_rows: int,
        skipped_rows: int,
        failed_rows: int,
        status: str,
        error_report_path: str = "",
        cleaning_report_path: str = "",
        import_mode: str = "Full Import",
        new_assets_count: int = 0,
        updated_assets_count: int = 0,
        assignments_changed_count: int = 0,
        incomplete_count: int = 0,
        content_fingerprint: str = "",
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO import_batches (
                original_filename, copied_source_path, file_sha256, content_fingerprint,
                worksheet_name, profile_id, profile_name, category_slug, total_rows,
                imported_rows, skipped_rows, failed_rows, status, error_report_path,
                cleaning_report_path, import_mode, new_assets_count, updated_assets_count,
                assignments_changed_count, incomplete_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                original_filename,
                copied_source_path,
                file_sha256,
                content_fingerprint,
                worksheet_name,
                profile_id,
                profile_name,
                category_slug,
                total_rows,
                imported_rows,
                skipped_rows,
                failed_rows,
                status,
                error_report_path,
                cleaning_report_path,
                import_mode,
                new_assets_count,
                updated_assets_count,
                assignments_changed_count,
                incomplete_count,
            ),
        )
        return int(cur.lastrowid)

    def record_import_rows(self, conn: sqlite3.Connection, batch_id: int, rows: list[dict[str, Any]]) -> None:
        conn.executemany(
            """
            INSERT INTO import_rows (batch_id, source_row_number, asset_tag, serial_number, action_taken, status, message, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    batch_id,
                    int(r.get("source_row_number", 0)),
                    str(r.get("asset_tag", "")),
                    str(r.get("serial_number", "")),
                    str(r.get("action_taken", "")),
                    str(r.get("status", "")),
                    str(r.get("message", "")),
                    json.dumps(r.get("raw", {}), default=str),
                )
                for r in rows
            ],
        )

    def list_batches(self) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT b.*,
                           (SELECT COUNT(*) FROM import_change_journal j WHERE j.batch_id = b.id) AS journal_count
                    FROM import_batches b
                    ORDER BY b.id DESC
                    """
                ).fetchall()
            ]

    def get_batch(self, batch_id: int) -> dict[str, Any] | None:
        with self.db.read_conn() as conn:
            row = conn.execute(
                """
                SELECT b.*,
                       (SELECT COUNT(*) FROM import_change_journal j WHERE j.batch_id = b.id) AS journal_count
                FROM import_batches b
                WHERE b.id = ?
                """,
                (batch_id,),
            ).fetchone()
            return dict(row) if row else None

    @staticmethod
    def classify_batch_action(batch: dict[str, Any]) -> dict[str, Any]:
        """
        Determine the safe context-appropriate per-row action for an Import History batch.
        Never permits destructive history deletion of Completed or legacy batches.
        """
        bid = int(batch["id"])
        status = str(batch.get("status") or "")
        j_cnt = int(batch.get("journal_count") or 0)
        committed = int(batch.get("new_assets_count") or 0) + int(batch.get("updated_assets_count") or 0) + int(
            batch.get("imported_rows") or 0
        )

        if status == "Undone":
            return {
                "action": "disabled",
                "label": "Already Undone",
                "enabled": False,
                "danger": False,
                "tooltip": "This import has already been undone. Audit trail and Undo Report are preserved.",
            }
        if status == "Partially Undone":
            return {
                "action": "disabled",
                "label": "Partially Undone",
                "enabled": False,
                "danger": False,
                "tooltip": "Safe records were already undone. Click 'View Undo Report' to inspect conflict details.",
            }
        if status == "Undo In Progress":
            return {
                "action": "disabled",
                "label": "In Progress",
                "enabled": False,
                "danger": False,
                "tooltip": "An Undo operation is currently in progress for this batch.",
            }
        if status in ("Rejected", "Failed"):
            if j_cnt == 0 and committed == 0:
                return {
                    "action": "delete",
                    "label": "Delete",
                    "enabled": True,
                    "danger": True,
                    "tooltip": (
                        f"Remove {status} Batch #{bid} from Import History "
                        "(zero inventory, employee, or assignment records were committed)."
                    ),
                }
            if j_cnt > 0:
                return {
                    "action": "undo",
                    "label": "Undo Import",
                    "enabled": True,
                    "danger": True,
                    "tooltip": f"Safely reverse Batch #{bid} tracked changes using Change Journal.",
                }
            return {
                "action": "disabled",
                "label": "Protected",
                "enabled": False,
                "danger": False,
                "tooltip": "Batch recorded committed rows without a Change Journal and cannot be safely deleted.",
            }
        if status in ("Completed", "Completed with Warnings", "Undo Blocked"):
            if j_cnt > 0:
                return {
                    "action": "undo",
                    "label": "Undo Import",
                    "enabled": True,
                    "danger": True,
                    "tooltip": (
                        f"Undo Batch #{bid} ('{batch.get('original_filename', '')}'): "
                        "preview changes, detect conflicts, create a verified backup, and safely reverse."
                    ),
                }
            return {
                "action": "disabled",
                "label": "Undo Unavailable",
                "enabled": False,
                "danger": False,
                "tooltip": (
                    f"Safe Undo is unavailable for Batch #{bid} because its original database changes "
                    "were not recorded in a Change Journal (legacy or zero-write batch). "
                    "Existing inventory records cannot be deleted from Import History."
                ),
            }
        return {
            "action": "disabled",
            "label": "Unavailable",
            "enabled": False,
            "danger": False,
            "tooltip": f"No row action is available for status '{status}'.",
        }

    def delete_non_committed_batch(self, batch_id: int, actor: str = "Local Operator") -> dict[str, Any]:
        """
        Safely remove a Rejected or Failed import batch that committed zero database changes.
        Preserves an audit_log entry and refuses any batch with committed assets or a Change Journal.
        """
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT b.*,
                       (SELECT COUNT(*) FROM import_change_journal j WHERE j.batch_id = b.id) AS journal_count
                FROM import_batches b
                WHERE b.id = ?
                """,
                (batch_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Import batch #{batch_id} was not found.")
            b = dict(row)
            status = str(b.get("status") or "")
            if status not in ("Rejected", "Failed"):
                raise ValueError(
                    f"Cannot delete Batch #{batch_id} with status '{status}'. "
                    "Only Rejected or Failed history entries with zero committed changes can be deleted."
                )
            j_cnt = int(b.get("journal_count") or 0)
            committed = int(b.get("new_assets_count") or 0) + int(b.get("updated_assets_count") or 0) + int(
                b.get("imported_rows") or 0
            )
            if j_cnt > 0 or committed > 0:
                raise ValueError(
                    f"Cannot delete Batch #{batch_id} because it recorded database changes "
                    f"(journal={j_cnt}, committed={committed}). Use Undo Import instead."
                )

            conn.execute("DELETE FROM import_batches WHERE id = ?", (batch_id,))
            details = {
                "original_filename": b.get("original_filename", ""),
                "imported_at": b.get("imported_at", ""),
                "status": status,
                "total_rows": b.get("total_rows", 0),
                "failed_rows": b.get("failed_rows", 0),
                "reason": "Deleted non-committed Rejected/Failed history entry",
            }
            conn.execute(
                "INSERT INTO audit_log (entity_type, entity_id, action, actor, details_json) VALUES (?, ?, ?, ?, ?)",
                ("import_batch", str(batch_id), "DELETE_IMPORT_HISTORY", actor, json.dumps(details, default=str)),
            )
            return {
                "batch_id": batch_id,
                "original_filename": b.get("original_filename", ""),
                "status": status,
            }

    def find_previous_uploads(self, file_sha256: str, content_fingerprint: str = "") -> dict[str, Any]:
        """
        Check import history for exact SHA-256 duplicates (including renamed files)
        or normalized workbook content fingerprint matches.
        """
        with self.db.read_conn() as conn:
            exact = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM import_batches
                    WHERE file_sha256 = ? AND status != 'Failed'
                    ORDER BY id DESC
                    """,
                    (file_sha256,),
                ).fetchall()
            ]
            content: list[dict[str, Any]] = []
            if content_fingerprint:
                content = [
                    dict(r)
                    for r in conn.execute(
                        """
                        SELECT * FROM import_batches
                        WHERE content_fingerprint = ? AND file_sha256 != ? AND status != 'Failed'
                        ORDER BY id DESC
                        """,
                        (content_fingerprint, file_sha256),
                    ).fetchall()
                ]
        return {"exact_matches": exact, "content_matches": content}

    def list_batch_journal(self, batch_id: int) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM import_change_journal WHERE batch_id = ? ORDER BY seq ASC, id ASC",
                    (batch_id,),
                ).fetchall()
            ]

    def list_batch_rows(self, batch_id: int) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM import_rows WHERE batch_id = ? ORDER BY source_row_number, id",
                    (batch_id,),
                ).fetchall()
            ]
