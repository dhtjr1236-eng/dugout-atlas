from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication, QPushButton

from config import paths, preferences
from config.i18n import set_language
from database.sqlite_manager import SQLiteManager
from services.bref_local_store import BRefLocalStore
from services.bref_service import BaseballReferenceService
from services.doctor_service import execute_doctor_action, run_doctor
from services import settings_service
from tools import verify_ssot


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_identity_isolation_paths_and_preferences(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(preferences, "read_preferences", lambda: {"data_root": ""})

    monkeypatch.delenv("DUGOUT_ATLAS_IDENTITY", raising=False)
    assert paths.app_identity() == "prod"
    assert paths._user_root() == tmp_path / "local" / "Dugout Atlas"
    assert paths.runtime_root() == paths.bundle_dir()

    monkeypatch.setenv("DUGOUT_ATLAS_IDENTITY", "dev")
    assert paths.app_identity() == "dev"
    assert paths._user_root() == tmp_path / "local" / "Dugout Atlas Dev"
    assert paths.runtime_root() == paths.bundle_dir() / ".dev_runtime"

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert paths.runtime_root() == tmp_path / "local" / "Dugout Atlas Dev"

    monkeypatch.setenv("DUGOUT_ATLAS_IDENTITY", "clone")
    assert paths.app_identity() == "dev"


def test_preferences_store_separates_prod_and_dev(monkeypatch):
    monkeypatch.delenv("DUGOUT_ATLAS_IDENTITY", raising=False)
    assert preferences.store_identity() == ("Dugout Atlas", "Dugout Atlas")

    monkeypatch.setenv("DUGOUT_ATLAS_IDENTITY", "dev")
    assert preferences.store_identity() == ("Dugout Atlas", "Dugout Atlas Dev")


def test_doctor_detects_bref_breaker_and_preserves_privacy(tmp_path, monkeypatch):
    db = SQLiteManager(tmp_path / "secret_user_folder.sqlite3")
    store = BRefLocalStore(tmp_path / "bref_private")
    BaseballReferenceService._trip_network_breaker("HTTP 403 Forbidden")
    try:
        report = run_doctor(db, bref_store=store)
    finally:
        BaseballReferenceService.reset_network_breaker()

    codes = {f.code for f in report.findings}
    assert "DA1001" in codes
    assert "DA1002" in codes
    assert report.verdict == "attention"
    serialized = json.dumps(report.to_dict(), ensure_ascii=False)
    assert str(tmp_path) not in serialized
    assert "secret_user_folder" not in serialized


def test_doctor_stale_snapshot_and_safe_actions(tmp_path, monkeypatch):
    db = SQLiteManager(tmp_path / "doctor_actions.sqlite3")
    store = BRefLocalStore(tmp_path / "bref")
    src = tmp_path / "war_daily_bat.txt"
    src.write_text("name_common,mlb_ID,year_ID,PA,WAR\nAaron Judge,592450,2026,600,10.5\n", encoding="utf-8")

    # Unknown action must fail closed
    with pytest.raises(ValueError, match="Unknown or disallowed"):
        execute_doctor_action("shell.arbitrary", db)

    # Import via doctor action
    monkeypatch.setattr(settings_service, "CACHE_DIR", tmp_path / "cache")
    res_import = execute_doctor_action("bref.importLocalFile", db, import_path=src, bref_store=store)
    assert res_import.ok and res_import.verified
    assert res_import.details["source_file"] == "war_daily_bat.txt"

    # Simulate stale snapshot (>7 days)
    meta = json.loads(store.meta_path.read_text(encoding="utf-8"))
    meta["last_imported_at"] = (datetime.now(UTC) - timedelta(days=10)).isoformat()
    store.meta_path.write_text(json.dumps(meta), encoding="utf-8")
    report = run_doctor(db, bref_store=store)
    assert "DA1003" in {f.code for f in report.findings}
    assert report.bref_snapshot_file == "war_daily_bat.txt"

    # Breaker reset + DB check
    BaseballReferenceService._trip_network_breaker("HTTP 429")
    res_reset = execute_doctor_action("bref.resetBreaker", db)
    assert res_reset.ok and res_reset.verified
    assert not BaseballReferenceService._network_blocked()

    res_db = execute_doctor_action("db.checkIntegrity", db)
    assert res_db.ok and res_db.verified


def test_doctor_panel_renders_light_and_dark_and_translates(app, tmp_path, monkeypatch):
    from config.theme_tokens import set_active_accent, set_active_theme
    from ui.doctor_panel import DoctorPanel

    db = SQLiteManager(tmp_path / "ui_doctor.sqlite3")
    bref_store = BRefLocalStore(tmp_path / "bref")

    class _DummyBref:
        def __init__(self, store):
            self.local_store = store
            self._daily_source = {}

    class _DummyController:
        def __init__(self, database, store):
            self.db = database
            self._threads = set()
            self.players = type("Players", (), {"bref": _DummyBref(store)})()

    controller = _DummyController(db, bref_store)
    export_btn = QPushButton("Export diagnostics")

    try:
        set_language("ko")
        set_active_theme("dark")
        set_active_accent("blue")
        panel = DoctorPanel(controller, export_button=export_btn)
        panel.resize(680, 520)
        panel.show()
        app.processEvents()
        assert panel.verdict_label.text() != ""
        assert panel.raw_report.isHidden()
        panel.toggle_raw_button.click()
        assert not panel.raw_report.isHidden()

        set_active_theme("light")
        panel.refresh_report()
        app.processEvents()
        panel.set_busy(True)
        assert not panel.recheck_button.isEnabled()
        panel.set_busy(False)
        assert panel.recheck_button.isEnabled()
        panel.close()
    finally:
        set_language("en")


def test_ssot_verifier_checks_pass():
    assert verify_ssot.check_translations() > 100
    assert verify_ssot.check_theme_tokens() >= 10
    seed_n, verified_n = verify_ssot.check_player_names()
    assert seed_n > 0 and verified_n > 0
    codes_n, kb_n, actions_n, _ = verify_ssot.check_doctor_ssot(update_manifest=False)
    assert codes_n >= 7 and kb_n >= 7 and actions_n >= 6
    assert verify_ssot.check_packaging_and_version() == "2.2"
