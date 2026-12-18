"""Tests for SQLite migrations, categories, peripheral subcategories, unique IDs, CRUD, dashboard & settings."""

from __future__ import annotations

import sqlite3
import pytest

from app.database.migrations import run_migrations
from app.database.repositories.settings_repo import SettingsRepository
from app.models.entities import AssetRecord, PERIPHERAL_SUBCATEGORIES
from app.services.dashboard_service import DashboardService


def test_migrations_and_reference_seeds(app_env):
    assert app_env["schema_version"] == 12
    svc = app_env["service"]

    cats = svc.assets.list_categories()
    slugs = {c["slug"] for c in cats}
    assert slugs == {
        "computers",
        "printing_scanning",
        "peripherals",
        "storage_devices",
        "networking",
        "power_equipment",
        "other_equipment",
        "uncategorized",
    }

    subs = svc.assets.list_subcategories(category_slug="peripherals")
    assert {s["name"] for s in subs} == {name for _, name in PERIPHERAL_SUBCATEGORIES}

    statuses = {s["name"] for s in svc.assets.list_statuses()}
    assert statuses == {"Available", "Assigned", "Retired", "Lost"}

    # Re-running migrations is idempotent
    assert run_migrations(app_env["db"]) == 12


def test_asset_crud_unique_tag_and_category_separation(app_env):
    svc = app_env["service"]
    comp_cat = svc.assets.get_category_by_slug("computers")
    laptop_sub = next(s for s in svc.assets.list_subcategories(category_slug="computers") if s["slug"] == "laptops")
    periph_cat = svc.assets.get_category_by_slug("peripherals")
    mon_sub = next(s for s in svc.assets.list_subcategories(category_slug="peripherals") if s["name"] == "Monitors")

    id1 = svc.create_asset(
        AssetRecord(
            asset_tag="SYN-LAP-0001",
            category_id=int(comp_cat["id"]),
            subcategory_id=int(laptop_sub["id"]),
            manufacturer="DELL",
            model="Latitude 5440",
            serial_number="0098123",
            status="Available",
            specs={"processor": "Core i7", "ram": "16 GB"},
        )
    )
    id2 = svc.create_asset(
        AssetRecord(
            asset_tag="SYN-MON-0001",
            category_id=int(periph_cat["id"]),
            subcategory_id=int(mon_sub["id"]),
            manufacturer="ACER",
            model="V226HQL",
            serial_number="000456",
            status="Available",
            specs={"technology": "LED 22\""},
        )
    )
    assert id1 > 0 and id2 > 0

    # Unique Asset ID enforcement
    with pytest.raises(sqlite3.IntegrityError):
        svc.create_asset(
            AssetRecord(asset_tag="SYN-LAP-0001", category_id=int(comp_cat["id"]), subcategory_id=int(laptop_sub["id"]))
        )

    # Category separation: querying computers must NOT include peripherals
    computers = svc.assets.list_assets(category_slug="computers")
    assert [a["asset_tag"] for a in computers] == ["SYN-LAP-0001"]

    periphs = svc.assets.list_assets(category_slug="peripherals", subcategory_id=int(mon_sub["id"]))
    assert len(periphs) == 1
    assert periphs[0]["serial_number"] == "000456"  # Leading zeros preserved

    # Update + Dashboard live SQLite reflection
    loaded = svc.assets.get_asset(id1)
    assert loaded is not None
    svc.update_asset(
        AssetRecord(
            id=id1,
            asset_tag="SYN-LAP-0001",
            category_id=int(comp_cat["id"]),
            subcategory_id=int(laptop_sub["id"]),
            manufacturer="DELL",
            model="Latitude 5440",
            serial_number="0098123",
            status="Under Repair",
        )
    )

    dash = DashboardService(app_env["db"]).get_dashboard_data()
    assert dash["total_assets"] == 2
    assert dash["under_repair_assets"] == 1
    assert dash["available_assets"] == 1


def test_preference_persistence_and_saved_views(app_env):
    settings = SettingsRepository(app_env["db"])
    settings.set("theme", "dark")
    settings.set("warranty_alert_days", "45")
    settings.save_view("default", "all_assets", {"hidden_columns": ["id", "updated_at"]})

    # Re-open repository on same DB
    reloaded = SettingsRepository(app_env["db"])
    assert reloaded.get("theme") == "dark"
    assert reloaded.get("warranty_alert_days") == "45"
    assert reloaded.get_view("default", "all_assets") == {"hidden_columns": ["id", "updated_at"]}


def test_department_delete_only_when_unused(app_env):
    svc = app_env["service"]
    unused_id = svc.org.upsert_department("Temp Dept", code="TMP")
    used_id = svc.org.upsert_department("IT Dept", code="IT")
    emp_id = svc.org.upsert_employee("Dept User", department_id=used_id)
    comp = svc.assets.get_category_by_slug("computers")
    svc.create_asset(AssetRecord(asset_tag="CPU-901", category_id=int(comp["id"]), department_id=used_id, assigned_employee_id=emp_id))

    # Unused department deletes cleanly
    svc.org.delete_department(unused_id)
    assert all(int(d["id"]) != unused_id for d in svc.org.list_departments())

    # Referenced department is protected against accidental deletion
    with pytest.raises(ValueError, match="Cannot delete 'IT Dept'"):
        svc.org.delete_department(used_id)
    assert any(int(d["id"]) == used_id for d in svc.org.list_departments())
