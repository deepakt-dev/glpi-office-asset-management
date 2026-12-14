"""Database Recovery Center orchestration: Single/Multi Import Undo, Legacy Comparison, and Database Restore."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.paths import AppPaths
from app.database.connection import DatabaseManager
from app.database.repositories.import_repo import ImportRepository
from app.services.backup_service import BackupError, BackupService
from app.services.undo_service import ImportUndoService, UndoPlan


@dataclass
class MultiUndoPlan:
    """Consolidated reverse-chronological recovery preview across multiple selected batches."""

    ordered_batches: list[dict[str, Any]]
    per_batch_plans: list[UndoPlan]
    safe_batch_ids: list[int] = field(default_factory=list)
    blocked_batch_ids: list[int] = field(default_factory=list)
    ineligible_notes: list[str] = field(default_factory=list)
    assets_to_remove: int = 0
    assets_to_restore: int = 0
    employees_to_remove: int = 0
    assignments_to_restore: int = 0
    remarks_to_restore: int = 0
    other_to_restore: int = 0
    total_conflicts: int = 0
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    unaffected_assets_estimate: int = 0

    @property
    def total_safe_changes(self) -> int:
        return (
            self.assets_to_remove
            + self.assets_to_restore
            + self.employees_to_remove
            + self.assignments_to_restore
            + self.remarks_to_restore
            + self.other_to_restore
        )

    @property
    def can_reverse_all(self) -> bool:
        return bool(self.ordered_batches) and len(self.safe_batch_ids) == len(self.ordered_batches) and self.total_conflicts == 0


@dataclass
class LegacyRecoveryReport:
    """Evidence-based analysis report for legacy import batches lacking a Change Journal."""

    batch: dict[str, Any]
    can_targeted_recovery: bool
    summary: str
    pre_import_backups: list[dict[str, Any]] = field(default_factory=list)
    post_import_backups: list[dict[str, Any]] = field(default_factory=list)
    comparison: dict[str, Any] = field(default_factory=dict)
    recommended_backup_name: str = ""
    recommended_backup_path: str = ""


class RecoveryService:
    """Coordinate safe recovery workflows, history logging, and backup validation."""

    def __init__(
        self,
        db: DatabaseManager,
        paths: AppPaths,
        backup_service: BackupService | None = None,
        undo_service: ImportUndoService | None = None,
        import_repo: ImportRepository | None = None,
    ) -> None:
        self.db = db
        self.paths = paths
        self.backup = backup_service or BackupService(db, paths)
        self.undo = undo_service or ImportUndoService(db, paths)
        self.imports = import_repo or ImportRepository(db)

    # ---- Dedicated Recovery History ----
    def record_recovery_event(
        self,
        *,
        recovery_type: str,
        source_summary: str,
        source_batch_ids: list[int] | None = None,
        source_backup_file: str = "",
        safety_backup_path: str = "",
        records_affected: int = 0,
        outcome: str = "",
        conflicts_count: int = 0,
        details: dict[str, Any] | None = None,
        actor: str = "Local Operator",
    ) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO recovery_history (
                    recovery_type, source_summary, source_batch_ids_json,
                    source_backup_file, safety_backup_path, records_affected,
                    outcome, conflicts_count, details_json, actor
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    recovery_type,
                    source_summary,
                    json.dumps(source_batch_ids or []),
                    source_backup_file,
                    safety_backup_path,
                    int(records_affected),
                    outcome,
                    int(conflicts_count),
                    json.dumps(details or {}, default=str),
                    actor,
                ),
            )
            return int(cur.lastrowid)

    def list_recovery_history(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            try:
                return [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM recovery_history ORDER BY id DESC LIMIT ?",
                        (int(limit),),
                    ).fetchall()
                ]
            except sqlite3.OperationalError:
                return []

    # ---- Single Import Undo (with Recovery History logging) ----
    def analyse_single_undo(self, batch_id: int) -> UndoPlan:
        return self.undo.analyse_undo(batch_id)

    def execute_single_undo(
        self,
        batch_id: int,
        *,
        allow_selective: bool = False,
        actor: str = "Local Operator",
    ) -> dict[str, Any]:
        batch = self.imports.get_batch(batch_id)
        fname = str(batch.get("original_filename") or "") if batch else f"Batch #{batch_id}"
        try:
            res = self.undo.execute_undo(batch_id, allow_selective=allow_selective)
            c = res["counts"]
            affected = (
                int(c.get("assets_removed", 0))
                + int(c.get("assets_restored", 0))
                + int(c.get("employees_removed", 0))
                + int(c.get("assignments_restored", 0))
                + int(c.get("remarks_restored", 0))
                + int(c.get("other_restored", 0))
            )
            conf_cnt = len(res.get("conflicts") or [])
            self.record_recovery_event(
                recovery_type="single_undo",
                source_summary=f"Batch #{batch_id} ({fname})",
                source_batch_ids=[batch_id],
                safety_backup_path=str(res.get("backup_path") or ""),
                records_affected=affected,
                outcome=str(res.get("status") or "Undone"),
                conflicts_count=conf_cnt,
                details={"counts": c, "mode": "selective" if allow_selective else "full"},
                actor=actor,
            )
            return res
        except Exception as exc:
            updated_b = self.imports.get_batch(batch_id)
            outcome = "Blocked" if (updated_b and updated_b.get("status") == "Undo Blocked") else "Failed"
            conf_cnt = 0
            try:
                rep = json.loads(str((updated_b or {}).get("undo_report_json") or "{}"))
                conf_cnt = len(rep.get("conflicts") or [])
            except Exception:
                pass
            self.record_recovery_event(
                recovery_type="single_undo",
                source_summary=f"Batch #{batch_id} ({fname})",
                source_batch_ids=[batch_id],
                records_affected=0,
                outcome=outcome,
                conflicts_count=conf_cnt,
                details={"error": str(exc)},
                actor=actor,
            )
            raise

    # ---- Multiple Import Recovery (Reverse Chronological Order) ----
    def analyse_multi_undo(self, batch_ids: list[int]) -> MultiUndoPlan:
        unique_ids = sorted({int(b) for b in batch_ids}, reverse=True)
        if not unique_ids:
            raise ValueError("Select at least one import batch to analyse.")

        batches: list[dict[str, Any]] = []
        for bid in unique_ids:
            b = self.imports.get_batch(bid)
            if b is None:
                raise ValueError(f"Import batch #{bid} not found.")
            batches.append(b)
        # Strict newest-first reverse chronological ordering (imported_at DESC, id DESC)
        batches.sort(key=lambda r: (str(r.get("imported_at") or ""), int(r["id"])), reverse=True)

        sim_cache: dict[tuple[str, int], dict[str, Any] | None] = {}
        ignored_later: set[int] = set()
        ignored_children: dict[str, set[int]] = {
            "asset": set(),
            "employee": set(),
            "assignment": set(),
            "asset_remark": set(),
        }

        per_plans: list[UndoPlan] = []
        safe_ids: list[int] = []
        blocked_ids: list[int] = []
        ineligible_notes: list[str] = []
        all_conflicts: list[dict[str, Any]] = []

        rem_cnt = 0
        rst_cnt = 0
        emp_cnt = 0
        asg_cnt = 0
        rmk_cnt = 0
        oth_cnt = 0
        touched_asset_ids: set[int] = set()

        for b in batches:
            bid = int(b["id"])
            plan = self.undo.analyse_undo(
                bid,
                ignored_later_batch_ids=set(ignored_later),
                sim_cache=sim_cache,
                ignored_created_children=ignored_children,
            )
            per_plans.append(plan)

            for e in plan.safe_entries:
                if e.get("entity_type") == "asset":
                    touched_asset_ids.add(int(e["entity_id"]))

            if not plan.eligible:
                blocked_ids.append(bid)
                ineligible_notes.append(f"Batch #{bid} ({b['original_filename']}): {plan.ineligible_reason}")
                continue

            if plan.conflict_count > 0:
                blocked_ids.append(bid)
                for c in plan.conflicts:
                    all_conflicts.append({
                        "batch_id": bid,
                        "filename": b["original_filename"],
                        "label": c.label,
                        "field": c.field,
                        "expected_value": c.expected_value,
                        "actual_value": c.actual_value,
                        "reason": c.reason,
                    })
                continue

            # Cleanly reversible batch -> advance reverse-chronological simulation state for preceding batches
            safe_ids.append(bid)
            ignored_later.add(bid)
            for e in plan.safe_entries:
                et = e["entity_type"]
                eid = int(e["entity_id"])
                if e["action_type"] == "CREATE" and et in ignored_children:
                    sim_cache[(et, eid)] = None
                    ignored_children[et].add(eid)

            rem_cnt += plan.assets_to_remove
            rst_cnt += plan.assets_to_restore
            emp_cnt += plan.employees_to_remove
            asg_cnt += plan.assignments_to_restore
            rmk_cnt += plan.remarks_to_restore
            oth_cnt += plan.other_to_restore

        with self.db.read_conn() as conn:
            total_active = int(conn.execute("SELECT COUNT(*) FROM assets WHERE is_deleted = 0").fetchone()[0])
        unaffected = max(0, total_active - len(touched_asset_ids))

        return MultiUndoPlan(
            ordered_batches=batches,
            per_batch_plans=per_plans,
            safe_batch_ids=safe_ids,
            blocked_batch_ids=blocked_ids,
            ineligible_notes=ineligible_notes,
            assets_to_remove=rem_cnt,
            assets_to_restore=rst_cnt,
            employees_to_remove=emp_cnt,
            assignments_to_restore=asg_cnt,
            remarks_to_restore=rmk_cnt,
            other_to_restore=oth_cnt,
            total_conflicts=len(all_conflicts),
            conflicts=all_conflicts,
            unaffected_assets_estimate=unaffected,
        )

    def execute_multi_undo(
        self,
        batch_ids: list[int],
        *,
        allow_partial_batches: bool = False,
        actor: str = "Local Operator",
    ) -> dict[str, Any]:
        """
        Execute multi-batch undo in strict reverse chronological order (newest -> oldest).
        Never reports all imports as reversed if any selected batch is blocked or fails.
        """
        plan = self.analyse_multi_undo(batch_ids)
        ordered_ids = [int(b["id"]) for b in plan.ordered_batches]

        if not plan.safe_batch_ids:
            self.record_recovery_event(
                recovery_type="multi_undo",
                source_summary=f"Batches {', '.join(f'#{i}' for i in ordered_ids)}",
                source_batch_ids=ordered_ids,
                records_affected=0,
                outcome="Blocked",
                conflicts_count=plan.total_conflicts,
                details={"blocked_batches": plan.blocked_batch_ids, "notes": plan.ineligible_notes},
                actor=actor,
            )
            raise ValueError(
                "None of the selected import batches can be safely undone automatically "
                f"({len(plan.blocked_batch_ids)} blocked/ineligible)."
            )

        if plan.blocked_batch_ids and not allow_partial_batches:
            self.record_recovery_event(
                recovery_type="multi_undo",
                source_summary=f"Batches {', '.join(f'#{i}' for i in ordered_ids)}",
                source_batch_ids=ordered_ids,
                records_affected=0,
                outcome="Blocked",
                conflicts_count=plan.total_conflicts,
                details={"blocked_batches": plan.blocked_batch_ids},
                actor=actor,
            )
            raise ValueError(
                f"Multi-import undo stopped: {len(plan.blocked_batch_ids)} selected batch(es) "
                f"({', '.join(f'#{i}' for i in plan.blocked_batch_ids)}) cannot be reversed cleanly."
            )

        # Create ONE verified SQLite safety backup before starting sequential reversals
        try:
            safety = self.backup.create_backup(
                label=f"pre_multi_undo_{ordered_ids[0]}_{ordered_ids[-1]}",
                apply_retention=True,
                reason=f"Automatic pre-multi-undo backup (Batches {', '.join(f'#{i}' for i in ordered_ids)})",
            )
        except Exception as exc:
            if isinstance(exc, BackupError):
                raise
            raise BackupError(
                f"Multi-import undo aborted because its automatic safety backup could not be created/verified: {exc}"
            ) from exc

        reversed_batches: list[int] = []
        skipped_or_failed: list[dict[str, Any]] = []
        tot_counts = {
            "assets_removed": 0,
            "assets_restored": 0,
            "employees_removed": 0,
            "assignments_restored": 0,
            "remarks_restored": 0,
            "other_restored": 0,
        }

        for b in plan.ordered_batches:
            bid = int(b["id"])
            if bid not in plan.safe_batch_ids:
                skipped_or_failed.append({"batch_id": bid, "reason": "Blocked or ineligible before execution"})
                continue
            try:
                res = self.undo.execute_undo(
                    bid,
                    allow_selective=False,
                    create_auto_backup=False,
                    _safety_backup_override=safety,
                )
                reversed_batches.append(bid)
                for k in tot_counts:
                    tot_counts[k] += int(res["counts"].get(k, 0))
            except Exception as exc:
                skipped_or_failed.append({"batch_id": bid, "reason": str(exc)})
                # Stop chain if a newer batch fails so older dependent batches do not run out of sequence
                break

        total_affected = sum(tot_counts.values())
        if len(reversed_batches) == len(ordered_ids) and not skipped_or_failed:
            outcome = "Undone"
        elif reversed_batches:
            outcome = "Partially Undone"
        else:
            outcome = "Failed"

        self.record_recovery_event(
            recovery_type="multi_undo",
            source_summary=f"Batches {', '.join(f'#{i}' for i in ordered_ids)}",
            source_batch_ids=ordered_ids,
            safety_backup_path=str(safety.get("path") or ""),
            records_affected=total_affected,
            outcome=outcome,
            conflicts_count=plan.total_conflicts,
            details={
                "ordered_batches": ordered_ids,
                "reversed_batches": reversed_batches,
                "skipped_or_failed": skipped_or_failed,
                "counts": tot_counts,
            },
            actor=actor,
        )
        return {
            "outcome": outcome,
            "ordered_batches": ordered_ids,
            "reversed_batches": reversed_batches,
            "skipped_or_failed": skipped_or_failed,
            "counts": tot_counts,
            "records_affected": total_affected,
            "backup_path": safety.get("path", ""),
        }

    @staticmethod
    def _parse_utc(ts: str, *, naive_is_local: bool) -> datetime | None:
        raw = (ts or "").strip()
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            tz = datetime.now().astimezone().tzinfo if naive_is_local else timezone.utc
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(timezone.utc)

    # ---- Legacy Import Recovery Inspection ----
    def analyse_legacy_batch(self, batch_id: int, *, log_history: bool = True) -> LegacyRecoveryReport:
        """
        Inspect available pre-import and post-import verified backups for a legacy batch
        lacking Change Journal records. Never guesses assets or allows blind deletion.
        """
        batch = self.imports.get_batch(batch_id)
        if batch is None:
            raise ValueError(f"Import batch #{batch_id} not found.")
        journal = self.imports.list_batch_journal(batch_id)
        if journal:
            return LegacyRecoveryReport(
                batch=batch,
                can_targeted_recovery=False,
                summary="This batch has a Change Journal; use standard Undo Import instead of Legacy Recovery.",
            )

        imp_utc = self._parse_utc(str(batch.get("imported_at") or ""), naive_is_local=False)
        backups = self.list_verified_backups()
        pre_bkps: list[dict[str, Any]] = []
        post_bkps: list[dict[str, Any]] = []
        for bkp in backups:
            if not bkp["verified"]:
                continue
            b_utc = self._parse_utc(str(bkp.get("created_at") or ""), naive_is_local=True)
            if b_utc is not None and imp_utc is not None and b_utc <= imp_utc:
                pre_bkps.append(bkp)
            else:
                post_bkps.append(bkp)

        if not pre_bkps:
            msg = (
                f"Targeted reversal is blocked for legacy Batch #{batch_id} ('{batch['original_filename']}'). "
                "This import predates Change Journal tracking and no verified pre-import backup exists "
                "before its import timestamp. Never delete assets based only on filenames or timestamps."
            )
            rep = LegacyRecoveryReport(
                batch=batch,
                can_targeted_recovery=False,
                summary=msg,
                pre_import_backups=[],
                post_import_backups=post_bkps,
            )
            if log_history:
                self.record_recovery_event(
                    recovery_type="legacy_analysis",
                    source_summary=f"Legacy Batch #{batch_id} ({batch['original_filename']})",
                    source_batch_ids=[batch_id],
                    records_affected=0,
                    outcome="Blocked",
                    details={"reason": "No verified pre-import backup available"},
                )
            return rep

        # Compare closest pre-import verified backup against live database cleanly (read-only)
        closest = sorted(pre_bkps, key=lambda x: str(x.get("created_at") or ""), reverse=True)[0]
        comp = self._compare_backup_to_live_db(Path(closest["path"]), str(batch.get("imported_at") or ""))
        has_later_activity = bool(comp["later_manual_edits"] > 0 or comp["later_batches_count"] > 0)

        msg = (
            f"Legacy Batch #{batch_id} lacks a Change Journal, so selective row-level reversal cannot "
            f"safely isolate only this batch's records without risking collateral data loss. "
            f"Pre-import backup '{closest['filename']}' ({closest['created_at']}) shows "
            f"{comp['assets_added_since_backup']} added asset(s) and {comp['assets_modified_since_backup']} modified asset(s) since that snapshot "
            f"(with {comp['later_manual_edits']} manually updated record(s) and {comp['later_batches_count']} later batch(es)). "
            "Use 'Restore Database' on that verified backup only if replacing the full database state (including later changes) is acceptable."
        )
        rep = LegacyRecoveryReport(
            batch=batch,
            can_targeted_recovery=False,
            summary=msg,
            pre_import_backups=pre_bkps,
            post_import_backups=post_bkps,
            comparison=comp,
            recommended_backup_name=closest["filename"],
            recommended_backup_path=closest["path"],
        )
        if log_history:
            self.record_recovery_event(
                recovery_type="legacy_analysis",
                source_summary=f"Legacy Batch #{batch_id} ({batch['original_filename']})",
                source_batch_ids=[batch_id],
                source_backup_file=closest["filename"],
                records_affected=0,
                outcome="Blocked" if has_later_activity else "Comparison Ready",
                conflicts_count=comp["later_manual_edits"],
                details=comp,
            )
        return rep

    def _compare_backup_to_live_db(self, backup_zip: Path, import_ts: str) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(backup_zip, "r") as zf:
                snap_path = Path(tmp) / "snap.db"
                snap_path.write_bytes(zf.read("data/inventory.db"))
            sc = sqlite3.connect(str(snap_path))
            sc.row_factory = sqlite3.Row
            try:
                snap_assets = {
                    str(r["asset_tag"]).upper(): dict(r)
                    for r in sc.execute(
                        "SELECT asset_tag, manufacturer, model, serial_number, status, assigned_employee_id FROM assets WHERE is_deleted = 0"
                    ).fetchall()
                }
                snap_emp_cnt = int(sc.execute("SELECT COUNT(*) FROM employees").fetchone()[0])
            finally:
                sc.close()

        with self.db.read_conn() as conn:
            live_assets = {
                str(r["asset_tag"]).upper(): dict(r)
                for r in conn.execute(
                    "SELECT asset_tag, manufacturer, model, serial_number, status, assigned_employee_id, updated_at FROM assets WHERE is_deleted = 0"
                ).fetchall()
            }
            live_emp_cnt = int(conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0])
            later_batches_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) FROM import_batches WHERE imported_at > ? AND status NOT IN ('Failed', 'Rejected', 'Undone')",
                    (import_ts,),
                ).fetchone()[0]
            )

        added_tags = sorted(t for t in live_assets if t not in snap_assets)
        removed_tags = sorted(t for t in snap_assets if t not in live_assets)
        modified_tags: list[str] = []
        later_manual = 0
        for tag, live_row in live_assets.items():
            snap_row = snap_assets.get(tag)
            if snap_row is None:
                continue
            if any(
                live_row.get(k) != snap_row.get(k)
                for k in ("manufacturer", "model", "serial_number", "status", "assigned_employee_id")
            ):
                modified_tags.append(tag)
                if str(live_row.get("updated_at") or "") > import_ts:
                    later_manual += 1

        return {
            "snapshot_assets": len(snap_assets),
            "live_assets": len(live_assets),
            "snapshot_employees": snap_emp_cnt,
            "live_employees": live_emp_cnt,
            "assets_added_since_backup": len(added_tags),
            "assets_removed_since_backup": len(removed_tags),
            "assets_modified_since_backup": len(modified_tags),
            "sample_added_tags": added_tags[:15],
            "sample_modified_tags": modified_tags[:15],
            "later_manual_edits": later_manual,
            "later_batches_count": later_batches_cnt,
        }

    # ---- Database Backups Listing & Safe Full Restore ----
    def list_verified_backups(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for item in self.backup.list_backups():
            zp = Path(item["path"])
            ver = self.backup.verify_backup(zp)
            out.append({
                "filename": item["filename"],
                "path": item["path"],
                "size_bytes": item["size_bytes"],
                "modified_at": item["modified_at"],
                "created_at": ver.get("created_at") or item["modified_at"],
                "reason": ver.get("reason") or "manual",
                "schema_version": ver.get("schema_version") if ver.get("ok") else None,
                "asset_count": ver.get("asset_count") if ver.get("ok") else None,
                "employee_count": ver.get("employee_count") if ver.get("ok") else None,
                "assignment_count": ver.get("assignment_count") if ver.get("ok") else None,
                "document_count": ver.get("document_count") if ver.get("ok") else None,
                "compatible": ver.get("compatible", False),
                "compatibility_note": ver.get("compatibility_note", ver.get("error", "")),
                "verified": bool(ver.get("ok")),
                "verification_status": "Verified" if ver.get("ok") else f"Invalid ({ver.get('error', 'Error')})",
            })
        return out

    def inspect_backup_details(self, zip_path: Path) -> dict[str, Any]:
        return self.backup.verify_backup(Path(zip_path))

    def restore_database(self, zip_path: Path, *, actor: str = "Local Operator") -> dict[str, Any]:
        zp = Path(zip_path)
        try:
            res = self.backup.restore_backup(zp, actor=actor)
            self.record_recovery_event(
                recovery_type="database_restore",
                source_summary=f"Full restore from {zp.name}",
                source_backup_file=zp.name,
                safety_backup_path=str(res.get("safety_backup") or ""),
                records_affected=int(res.get("restored_assets", 0)),
                outcome="Restored",
                conflicts_count=0,
                details={
                    "restored_assets": res.get("restored_assets", 0),
                    "restored_employees": res.get("restored_employees", 0),
                    "schema_version": res.get("schema_version"),
                },
                actor=actor,
            )
            return res
        except Exception as exc:
            try:
                self.record_recovery_event(
                    recovery_type="database_restore",
                    source_summary=f"Failed restore from {zp.name}",
                    source_backup_file=zp.name,
                    records_affected=0,
                    outcome="Failed",
                    details={"error": str(exc)},
                    actor=actor,
                )
            except Exception:
                pass
            raise
