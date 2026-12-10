"""Repository for persistent app settings, saved table views, and audit logging."""

from __future__ import annotations

import json
from typing import Any

from app.database.connection import DatabaseManager


class SettingsRepository:
    """Persist user preferences, saved table layouts, and audit trail."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def get(self, key: str, default: str = "") -> str:
        with self.db.read_conn() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def get_all(self) -> dict[str, str]:
        with self.db.read_conn() as conn:
            return {str(r["key"]): str(r["value"]) for r in conn.execute("SELECT key, value FROM app_settings").fetchall()}

    def set(self, key: str, value: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, datetime('now'))
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = datetime('now')
                """,
                (key, str(value)),
            )

    def save_view(self, view_name: str, page_key: str, config: dict[str, Any]) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO saved_views (view_name, page_key, config_json)
                VALUES (?, ?, ?)
                ON CONFLICT(view_name, page_key) DO UPDATE SET config_json = excluded.config_json
                """,
                (view_name.strip(), page_key.strip(), json.dumps(config)),
            )

    def get_view(self, view_name: str, page_key: str) -> dict[str, Any] | None:
        with self.db.read_conn() as conn:
            row = conn.execute(
                "SELECT config_json FROM saved_views WHERE view_name = ? AND page_key = ?",
                (view_name.strip(), page_key.strip()),
            ).fetchone()
            if not row:
                return None
            return json.loads(row["config_json"])

    def list_views(self, page_key: str) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM saved_views WHERE page_key = ? ORDER BY view_name",
                    (page_key.strip(),),
                ).fetchall()
            ]

    def log_audit(self, entity_type: str, entity_id: str, action: str, details: dict[str, Any] | None = None, actor: str = "Local Operator") -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO audit_log (entity_type, entity_id, action, actor, details_json) VALUES (?, ?, ?, ?, ?)",
                (entity_type, str(entity_id), action, actor, json.dumps(details or {}, default=str)),
            )

    def list_audit_log(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            ]
