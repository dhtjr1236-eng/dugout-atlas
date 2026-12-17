"""Offline regression coverage for Qt delivery, invalidation and shutdown."""
from __future__ import annotations

import asyncio
from threading import Event
from time import monotonic
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from config import i18n
from controllers.app_controller import AppController
from database.sqlite_manager import SQLiteManager
from models.player import PlayerBundle, PlayerProfile
from services import provider_cache
from ui.advanced_compare_window import AdvancedCompareWindow
from ui.main_window import MainWindow
from workers.qt_worker import TaskThread


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def drain(app, condition):
    end = monotonic() + 5
    while not condition() and monotonic() < end:
        app.processEvents()
    assert condition()


@pytest.fixture
def scene(app, tmp_path):
    window = MainWindow()
    controller = AppController(window, SQLiteManager(tmp_path / "offline.db"))
    window.controller = controller
    window.show()
    app.processEvents()
    yield window, controller
    window.close()
    drain(app, lambda: not controller._threads)
    window.deleteLater()
    app.processEvents()


@pytest.mark.parametrize("failed", [True, False])
def test_result_delivery_does_not_release_running_worker(app, scene, monkeypatch, failed):
    _window, controller = scene
    release = Event()
    received = []

    def run(worker):
        signal = worker.failed if failed else worker.succeeded
        signal.emit("done")
        release.wait(5)
    monkeypatch.setattr(TaskThread, "run", run)
    try:
        controller._run(lambda: None, received.append, on_error=received.append)
        drain(app, lambda: received == ["done"])
        assert len(controller._threads) == 1
        assert next(iter(controller._threads)).isRunning()
    finally:
        release.set()
    drain(app, lambda: not controller._threads)


def test_close_cancels_async_and_blocks_queued_or_followup_work(scene, app):
    window, controller = scene
    started, cancelled, callbacks = Event(), Event(), []

    async def pending():
        try:
            started.set()
            await asyncio.sleep(5)
        finally:
            cancelled.set()

    controller._run_latest("chan", 1, pending, callbacks.append, callbacks.append)
    controller._run_latest("chan", 2, lambda: callbacks.append("queued"), callbacks.append, callbacks.append)
    assert started.wait(3)
    window.close()
    controller._run(lambda: callbacks.append("late"), callbacks.append)
    assert cancelled.wait(2)
    drain(app, lambda: not window.isVisible() and not controller._threads)
    assert not callbacks and not controller._queued_reads and not controller._active_reads


@pytest.mark.parametrize("failed", [True, False])
def test_hidden_standings_reject_prior_season_without_a_second_request(scene, monkeypatch, failed):
    window, controller = scene
    jobs, errors = [], []
    monkeypatch.setattr(controller, "_run", lambda task, done, on_error: jobs.append((done, on_error)))
    monkeypatch.setattr(controller, "_default_error", errors.append)
    view = window.league_view
    controller.season = 2024
    controller.load_league()
    controller.season = 2025
    jobs[0][1]("stale") if failed else jobs[0][0](([], []))
    assert view.displayed_season is None and not view._loading and not errors
    window.tabs.setCurrentWidget(view)
    jobs[1][0](([], []))
    assert view.displayed_season == 2025


def test_advanced_invalidation_is_bounded_and_respects_slot_clear(app, monkeypatch):
    window = AdvancedCompareWindow(SimpleNamespace(fangraphs=SimpleNamespace(db=None)), 2026)
    jobs = []
    monkeypatch.setattr(window, "_run", lambda task, done, error: jobs.append(done))
    bundle = PlayerBundle(PlayerProfile(1, "player"))
    try:
        window._load_slot(0, 1)
        for _ in range(2):
            with provider_cache.refresh("MLB"):
                pass
            jobs[-1](bundle)
        assert len(jobs) == 2 and window.slots[0].status.text() == i18n.tr("Failed")
        window._load_slot(0, 1)
        window._clear_slot(0)
        with provider_cache.refresh("MLB"):
            pass
        jobs[-1](bundle)
        assert len(jobs) == 3 and window.slots[0].player_id is None
    finally:
        window.close()


def test_duplicate_translations_keep_original_keys_and_allow_changed_text(app):
    original = i18n._language
    root = QWidget()
    try:
        i18n.set_language("ja")
        labels = {}
        for key in ("Spin", "release_spin_rate", "Status", "Context", "Batter", "Hitter"):
            labels[key] = QLabel(i18n.tr(key), root)
            i18n.bind_translation(labels[key], key)
        for language in ("ko", "ja", "en"):
            i18n.set_language(language)
            i18n.translate_widgets(root)
            assert all(label.text() == i18n.tr(key) for key, label in labels.items())
        labels["Spin"].setText("Current player")
        i18n.set_language("ko")
        i18n.translate_widgets(root)
        assert labels["Spin"].text() == "Current player"
    finally:
        root.close()
        i18n.set_language(original)
