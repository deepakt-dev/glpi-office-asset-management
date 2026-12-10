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
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO import_batches (
                original_filename, copied_source_path, file_sha256, worksheet_name,
                profile_id, profile_name, category_slug, total_rows, imported_rows,
                skipped_rows, failed_rows, status, error_report_path, cleaning_report_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                original_filename,
                copied_source_path,
                file_sha256,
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
            return [dict(r) for r in conn.execute("SELECT * FROM import_batches ORDER BY id DESC").fetchall()]

    def list_batch_rows(self, batch_id: int) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM import_rows WHERE batch_id = ? ORDER BY source_row_number, id",
                    (batch_id,),
                ).fetchall()
            ]
