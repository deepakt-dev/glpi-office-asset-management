"""Tests for employees, departments, locations, assignment/return/transfer history, repairs & attachments."""

from __future__ import annotations

from app.models.entities import AssetRecord


def test_assignment_transfer_return_preserves_history(app_env):
    svc = app_env["service"]
    d_it = svc.org.upsert_department("Information Technology", code="IT")
    d_hr = svc.org.upsert_department("Human Resources", code="HR")
    loc1 = svc.org.upsert_location("Block A - Floor 2")
    loc2 = svc.org.upsert_location("Block B - Floor 1")

    emp1 = svc.org.upsert_employee(full_name="Synthetic User One", employee_code="EMP-1001", department_id=d_it, designation="Analyst")
    emp2 = svc.org.upsert_employee(full_name="Synthetic User Two", employee_code="EMP-1002", department_id=d_hr, designation="Officer")

    cat = svc.assets.get_category_by_slug("computers")
    sub = next(s for s in svc.assets.list_subcategories(category_slug="computers") if s["slug"] == "desktops_cpus")
    aid = svc.create_asset(AssetRecord(asset_tag="SYN-CPU-100", category_id=int(cat["id"]), subcategory_id=int(sub["id"]), manufacturer="HP", model="600 G4"))

    # 1. Assign to emp1
    svc.assign_asset(aid, employee_id=emp1, department_id=d_it, location_id=loc1, assigned_date="2026-11-01", notes="Initial issue")
    assert len(svc.org.get_employee_assets(emp1)) == 1
    assert svc.assets.get_asset(aid)["status"] == "Assigned"

    # 2. Transfer to emp2 -> emp1 assignment row must remain in history (closed), NOT overwritten!
    svc.assign_asset(aid, employee_id=emp2, department_id=d_hr, location_id=loc2, assigned_date="2026-11-15", notes="Reallocated")
    assert len(svc.org.get_employee_assets(emp1)) == 0
    assert len(svc.org.get_employee_assets(emp2)) == 1

    asgs = svc.assets.get_asset_assignments(aid)
    assert len(asgs) == 2
    assert asgs[0]["employee_name"] == "Synthetic User Two" and asgs[0]["is_active"] == 1
    assert asgs[1]["employee_name"] == "Synthetic User One" and asgs[1]["is_active"] == 0
    assert asgs[1]["return_condition"] == "Transferred"

    # 3. Return asset
    svc.return_asset(aid, returned_date="2026-12-01", return_condition="Good / Working", new_status="Available")
    asset = svc.assets.get_asset(aid)
    assert asset["status"] == "Available"
    assert asset["assigned_employee_id"] is None
    assert len(svc.assets.get_asset_assignments(aid)) == 2
    assert len(svc.assets.get_asset_history(aid)) >= 4


def test_repairs_and_attachments(app_env):
    svc = app_env["service"]
    cat = svc.assets.get_category_by_slug("printing_scanning")
    sub = next(s for s in svc.assets.list_subcategories(category_slug="printing_scanning") if s["slug"] == "printers")
    aid = svc.create_asset(AssetRecord(asset_tag="SYN-PTR-010", category_id=int(cat["id"]), subcategory_id=int(sub["id"]), manufacturer="EPSON", model="M200"))

    rid = svc.register_repair(aid, issue_description="Paper jam roller worn", vendor_name="Local Print Care", repair_cost=1500.0)
    assert svc.assets.get_asset(aid)["status"] == "Under Repair"

    svc.complete_repair(rid, resolution_notes="Replaced pickup roller", restore_status="Available")
    assert svc.assets.get_asset(aid)["status"] == "Available"
    reps = svc.assets.get_asset_repairs(aid)
    assert len(reps) == 1 and reps[0]["repair_status"] == "Completed"

    doc = app_env["tmp"] / "invoice_01.txt"
    doc.write_text("Synthetic invoice content", encoding="utf-8")
    att_id = svc.attach_document(aid, doc, notes="Vendor bill")
    assert att_id > 0
    atts = svc.assets.list_attachments(aid)
    assert len(atts) == 1
    assert (app_env["paths"].root / atts[0]["stored_path"]).exists()
