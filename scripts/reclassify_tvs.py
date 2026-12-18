"""Preview and safely reclassify confirmed Television assets into Peripherals -> TVs."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.paths import AppPaths, resolve_app_paths
from app.database.connection import DatabaseManager
from app.services.backup_service import BackupService

TV_TAG_RE = re.compile(r"^(?:AAI[-_ ]?SR[-_ ]?)?(?:IT[-_ ]?)?TV[-_ ]?\d+", re.I)
TV_TEXT_RE = re.compile(r"\b(?:smart\s*tv|led\s*tv|qled\s*tv|oled\s*tv|android\s*tv|television|bravia)\b", re.I)
EXCLUDED_TV_VENDORS = {"TVSE", "TVS"}


def classify_tv_candidate(row: dict[str, Any]) -> tuple[str, str]:
    """
    Classify an asset dict as ('confirmed', reason), ('uncertain', reason), or ('no', '').
    Strictly avoids misclassifying ordinary monitors, TVS keyboards, TVSE printers, projectors, or biometrics.
    """
    tag = str(row.get("asset_tag") or "").strip()
    mfr = str(row.get("manufacturer") or "").strip()
    mdl = str(row.get("model") or "").strip()
    sn_sheet = str(row.get("source_sheet") or "").strip().lower()
    rem = str(row.get("remarks") or "").strip()
    specs = str(row.get("specs_json") or "").strip()
    cat_slug = str(row.get("cat_slug") or "").strip().lower()
    sub_slug = str(row.get("sub_slug") or "").strip().lower()

    if cat_slug == "peripherals" and sub_slug == "tvs":
        return ("no", "")
    if mfr.upper() in EXCLUDED_TV_VENDORS or sn_sheet in ("ptr", "kbd", "mon", "cpu", "laptop", "scr", "ups", "hdd"):
        return ("no", "")

    if TV_TAG_RE.match(tag):
        return ("confirmed", f"Explicit TV Asset ID '{tag}'")

    combined = f"{mfr} {mdl} {rem} {specs}"
    if TV_TEXT_RE.search(combined):
        return ("confirmed", "Explicit television/Smart TV model or description")

    # Flag weak/ambiguous signals in Other Equipment if not clearly TV
    if sn_sheet == "tv & server":
        return ("uncertain", f"Present in '{row.get('source_sheet')}' sheet without explicit TV Asset ID or TV model")

    return ("no", "")


def preview_tv_reclassification(db_path: Path) -> dict[str, Any]:
    """Scan the entire database read-only and build a full preview without modifying records."""
    db = DatabaseManager(db_path)
    with db.read_conn() as conn:
        total_assets = int(conn.execute("SELECT COUNT(*) FROM assets WHERE is_deleted = 0").fetchone()[0])
        cat_counts = {
            str(r["slug"]): int(r["cnt"])
            for r in conn.execute(
                """
                SELECT c.slug, COUNT(a.id) AS cnt
                FROM asset_categories c
                LEFT JOIN assets a ON a.category_id = c.id AND a.is_deleted = 0
                WHERE c.active = 1
                GROUP BY c.id
                """
            ).fetchall()
        }
        mon_cnt = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM assets a
                JOIN asset_subcategories sc ON sc.id = a.subcategory_id
                WHERE a.is_deleted = 0 AND sc.slug = 'monitors'
                """
            ).fetchone()[0]
        )
        tvs_sub_exists = conn.execute(
            """
            SELECT sc.id, sc.slug, sc.name
            FROM asset_subcategories sc
            JOIN asset_categories c ON c.id = sc.category_id
            WHERE c.slug = 'peripherals' AND (sc.slug = 'tvs' OR LOWER(sc.name) IN ('tvs', 'tv'))
            """
        ).fetchone()

        rows = conn.execute(
            """
            SELECT a.id, a.asset_tag, a.serial_number, a.manufacturer, a.model, a.status,
                   a.source_sheet, a.specs_json, a.remarks,
                   c.slug AS cat_slug, c.name AS cat_name,
                   COALESCE(sc.slug, '') AS sub_slug, COALESCE(sc.name, '') AS sub_name,
                   COALESCE(e.full_name, '') AS employee_name,
                   COALESCE(d.name, '') AS department_name,
                   COALESCE(l.name, '') AS location_name
            FROM assets a
            JOIN asset_categories c ON c.id = a.category_id
            LEFT JOIN asset_subcategories sc ON sc.id = a.subcategory_id
            LEFT JOIN employees e ON e.id = a.assigned_employee_id
            LEFT JOIN departments d ON d.id = a.department_id
            LEFT JOIN locations l ON l.id = a.location_id
            WHERE a.is_deleted = 0
            ORDER BY a.id
            """
        ).fetchall()

    confirmed: list[dict[str, Any]] = []
    uncertain: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        kind, reason = classify_tv_candidate(d)
        if kind == "confirmed":
            d["reason"] = reason
            d["current_category"] = f"{d['cat_name']} -> {d['sub_name']}" if d["sub_name"] else d["cat_name"]
            d["proposed_category"] = "Peripherals -> TVs"
            confirmed.append(d)
        elif kind == "uncertain":
            d["reason"] = reason
            uncertain.append(d)

    from collections import Counter

    src_breakdown = Counter(x["current_category"] for x in confirmed)
    return {
        "db_path": str(db_path),
        "total_assets": total_assets,
        "tvs_subcategory_exists": bool(tvs_sub_exists),
        "confirmed_count": len(confirmed),
        "uncertain_count": len(uncertain),
        "source_breakdown": dict(src_breakdown),
        "current_counts": {
            "peripherals": cat_counts.get("peripherals", 0),
            "other_equipment": cat_counts.get("other_equipment", 0),
            "monitors_subcategory": mon_cnt,
        },
        "projected_counts": {
            "peripherals": cat_counts.get("peripherals", 0) + sum(1 for x in confirmed if x["cat_slug"] != "peripherals"),
            "other_equipment": cat_counts.get("other_equipment", 0) - sum(1 for x in confirmed if x["cat_slug"] == "other_equipment"),
            "monitors_subcategory": mon_cnt,
            "tvs_subcategory": len(confirmed),
        },
        "confirmed_assets": confirmed,
        "uncertain_assets": uncertain,
    }


def apply_tv_reclassification(
    db_path: Path,
    *,
    paths: AppPaths | None = None,
    create_backup: bool = True,
) -> dict[str, Any]:
    """Ensure Peripherals -> TVs exists and update confirmed TV asset category/subcategory inside one transaction."""
    db = DatabaseManager(db_path)
    backup_info: dict[str, Any] | None = None
    if create_backup:
        eff_paths = paths or resolve_app_paths()
        backup_info = BackupService(db, eff_paths).create_backup(
            label="pre_tv_reclassification",
            apply_retention=False,
            reason="Verified SQLite backup before moving TV assets to Peripherals -> TVs",
        )

    plan = preview_tv_reclassification(db_path)
    targets = plan["confirmed_assets"]

    with db.transaction() as conn:
        periph_row = conn.execute("SELECT id FROM asset_categories WHERE slug = 'peripherals'").fetchone()
        if not periph_row:
            raise RuntimeError("Parent category 'peripherals' not found in database.")
        periph_id = int(periph_row["id"])

        tv_sub = conn.execute(
            "SELECT id, slug, name FROM asset_subcategories WHERE category_id = ? AND (slug = 'tvs' OR LOWER(name) IN ('tvs', 'tv'))",
            (periph_id,),
        ).fetchone()
        if tv_sub:
            tv_sub_id = int(tv_sub["id"])
        else:
            cur = conn.execute(
                "INSERT INTO asset_subcategories (category_id, slug, name, active) VALUES (?, 'tvs', 'TVs', 1)",
                (periph_id,),
            )
            tv_sub_id = int(cur.lastrowid)

        moved_ids: list[int] = []
        for item in targets:
            aid = int(item["id"])
            conn.execute(
                """
                UPDATE assets
                SET category_id = ?, subcategory_id = ?, updated_at = datetime('now')
                WHERE id = ? AND is_deleted = 0
                """,
                (periph_id, tv_sub_id, aid),
            )
            conn.execute(
                """
                INSERT INTO asset_history (asset_id, event_type, summary, old_value, new_value, actor, details_json)
                VALUES (?, 'RECLASSIFY_CATEGORY', ?, ?, ?, 'System Operator', ?)
                """,
                (
                    aid,
                    f"Reclassified {item['asset_tag']} from {item['current_category']} to Peripherals -> TVs",
                    item["current_category"],
                    "Peripherals -> TVs",
                    json.dumps(
                        {
                            "asset_tag": item["asset_tag"],
                            "from": item["current_category"],
                            "to": "Peripherals -> TVs",
                            "reason": item["reason"],
                        }
                    ),
                ),
            )
            moved_ids.append(aid)

        after_total = int(conn.execute("SELECT COUNT(*) FROM assets WHERE is_deleted = 0").fetchone()[0])
        tv_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM assets WHERE is_deleted = 0 AND category_id = ? AND subcategory_id = ?",
                (periph_id, tv_sub_id),
            ).fetchone()[0]
        )
        periph_count = int(
            conn.execute("SELECT COUNT(*) FROM assets WHERE is_deleted = 0 AND category_id = ?", (periph_id,)).fetchone()[0]
        )
        other_count = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM assets a
                JOIN asset_categories c ON c.id = a.category_id
                WHERE a.is_deleted = 0 AND c.slug = 'other_equipment'
                """
            ).fetchone()[0]
        )
        mon_count = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM assets a
                JOIN asset_subcategories sc ON sc.id = a.subcategory_id
                WHERE a.is_deleted = 0 AND sc.slug = 'monitors'
                """
            ).fetchone()[0]
        )
        integ = conn.execute("PRAGMA integrity_check;").fetchone()[0]
        fk = len(conn.execute("PRAGMA foreign_key_check;").fetchall())

    return {
        "backup": backup_info,
        "moved_count": len(moved_ids),
        "uncertain_count": plan["uncertain_count"],
        "before": {
            "total_assets": plan["total_assets"],
            **plan["current_counts"],
        },
        "after": {
            "total_assets": after_total,
            "peripherals": periph_count,
            "other_equipment": other_count,
            "monitors_subcategory": mon_count,
            "tvs_subcategory": tv_count,
        },
        "integrity_check": integ,
        "fk_violations": fk,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Preview or apply TV asset reclassification into Peripherals -> TVs.")
    parser.add_argument("--db-path", default="")
    parser.add_argument("--preview", action="store_true", help="Inspect and print preview without changing DB.")
    parser.add_argument("--backup-only", action="store_true", help="Create verified SQLite backup only.")
    parser.add_argument("--apply", action="store_true", help="Apply transactional TV reclassification.")
    args = parser.parse_args()

    paths = resolve_app_paths()
    db_path = Path(args.db_path) if args.db_path else paths.db_path

    if args.backup_only:
        bkp = BackupService(DatabaseManager(db_path), paths).create_backup(
            label="pre_tv_reclassification",
            apply_retention=False,
            reason="Verified SQLite backup before moving TV assets to Peripherals -> TVs",
        )
        print(json.dumps(bkp, indent=2))
        return 0

    if args.apply:
        res = apply_tv_reclassification(db_path, paths=paths, create_backup=True)
        print(json.dumps(res, indent=2))
        return 0

    plan = preview_tv_reclassification(db_path)
    summary = {k: v for k, v in plan.items() if k not in ("confirmed_assets", "uncertain_assets")}
    summary["confirmed_preview_rows"] = [
        {
            "id": x["id"],
            "asset_tag": x["asset_tag"],
            "manufacturer": x["manufacturer"],
            "model": x["model"],
            "serial_number": x["serial_number"],
            "status": x["status"],
            "current": x["current_category"],
            "proposed": x["proposed_category"],
            "reason": x["reason"],
        }
        for x in plan["confirmed_assets"]
    ]
    summary["uncertain_rows"] = plan["uncertain_assets"]
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
