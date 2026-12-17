"""Regression tests under the exact extension graph that main.main installs."""
import asyncio
import os
import subprocess
import sys

import pytest


_CHILD = "DUGOUT_P1_INTERACTION_CHILD"


def test_installed_interaction_cases():
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "python_functions=case_*", __file__],
                            env={**os.environ, _CHILD: "1"}, capture_output=True, text=True,
                            errors="replace", timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture(scope="module")
def app():
    assert os.environ.get(_CHILD), "installed classes must be isolated"
    from PyQt6.QtWidgets import QApplication
    import main
    # Use main.py's real installer order; stop before it opens production Qt/DB.
    from config.settings import RUNTIME_ROOT, BASE_DIR
    assert RUNTIME_ROOT != BASE_DIR
    class Installed(Exception):
        pass
    def stop(*args):
        raise Installed
    with pytest.MonkeyPatch.context() as patch:
        # Do not register a persistent file logger in this short-lived Qt harness.
        patch.setattr("config.logging_config.configure_logging", lambda: None)
        patch.setattr(main, "QApplication", stop)
        with pytest.raises(Installed):
            main.main()
    return QApplication.instance() or QApplication([])


@pytest.fixture
def scene(app, tmp_path, monkeypatch):
    from controllers.app_controller import AppController
    from database.sqlite_manager import SQLiteManager
    from ui.main_window import MainWindow
    from types import SimpleNamespace
    window = MainWindow()
    ctl = AppController(window, SQLiteManager(tmp_path / "fixture.sqlite3"))
    window.controller = ctl
    jobs, errors, status = [], [], []
    monkeypatch.setattr(ctl, "_run", lambda task, done, on_error=None, **kw: jobs.append((task, done, on_error)))
    monkeypatch.setattr(ctl, "load_player_portrait", lambda pid: None)
    monkeypatch.setattr(ctl, "_default_error", errors.append)
    monkeypatch.setattr(window, "set_busy", status.append)
    monkeypatch.setattr(ctl, "load_home", lambda: None)
    window.show()
    window.tabs.setCurrentWidget(window.compare_view)
    app.processEvents()
    yield SimpleNamespace(w=window, c=ctl, v=window.compare_view, jobs=jobs, errors=errors,
                          status=status, app=app)
    window.close()
    window.deleteLater()
    app.processEvents()


def bundle(pid, name=None):
    from models.player import PlayerBundle, PlayerProfile
    return PlayerBundle(PlayerProfile(pid, name or f"Player {pid}", position="CF"), basic={"avg": ".275"})


def case_hidden_tab_slots_and_clear_readd(scene):
    s = scene
    s.v._add_slot(); s.v._add_slot()
    for i in range(4):
        s.v.player_selected.emit(i, 100 + i)
    loads = list(s.jobs)
    s.w.tabs.setCurrentWidget(s.w.player_view)
    for i, (_, done, _) in enumerate(loads):
        done(bundle(i + 100))
    assert s.v.table.columnCount() == 5 and s.v._selected() == [0, 1, 2, 3]
    distributions = list(s.jobs[4:])
    for slot in (2, 3):
        s.v.player_selected.emit(slot, 501)
        _, late_bundle, late_error = s.jobs[-1]
        s.v._remove_slot(slot); s.v._add_slot()
        count, latest_status = len(s.jobs), list(s.status)
        late_bundle(bundle(501)); late_error("obsolete")
        distributions[slot][1]({"AVG": {"value": .999}})
        distributions[slot][2]("obsolete")
        assert s.v._bundles[slot] is None and slot not in s.v._league_positions
        assert len(s.jobs) == count and s.status == latest_status and not s.errors
    s.w.tabs.setCurrentWidget(s.v)
    assert s.v.table.columnCount() == 5 and s.v._selected() == [0, 1]


def case_season_roundtrip_latest_player_and_distribution_failures(scene, monkeypatch):
    s = scene
    s.c.season = 2024
    s.v.player_selected.emit(0, 101)
    _, first, first_fail = s.jobs[-1]
    s.v.player_selected.emit(0, 202)
    _, next_player, _ = s.jobs[-1]
    next_player(bundle(202))
    _, old_distribution, old_dist_error = s.jobs[-1]
    s.c.season = 2025
    _, middle, middle_fail = s.jobs[-1]
    s.c.season = 2024
    task, latest, _ = s.jobs[-1]
    for cb in (first, middle):
        cb(bundle(101))
    first_fail("old"); middle_fail("old"); old_distribution({"stale": 1}); old_dist_error("old")
    assert s.v._bundles[0] is None and 0 not in s.v._league_positions and not s.errors
    called = []
    async def get(pid, season):
        called.append((pid, season))
        return bundle(pid, "2024 current")
    monkeypatch.setattr(s.c.players, "get_bundle", get)
    latest(asyncio.run(task()))
    assert called == [(202, 2024)] and s.v._bundles[0].profile.full_name == "2024 current"
    assert s.jobs[-1][2] is not None
    s.jobs[-1][2]("current distribution unavailable")
    assert s.v._league_positions[0] == {} and not s.errors
    s.v.player_selected.emit(0, 303)
    _, _, fail = s.jobs[-1]
    fail("current bundle unavailable")
    assert s.errors == ["current bundle unavailable"]
    assert s.v._bundles[0] is None and "303" not in s.v._name_labels[0].text()


@pytest.mark.parametrize("fail_old", [False, True])
def case_latest_schedule_and_game_reach_worker(scene, monkeypatch, fail_old):
    from models.game import GameDetail, TeamRef
    s = scene
    days, ids, shown = [], [], []
    async def schedule(day):
        days.append(day)
        return []
    async def game(pk):
        ids.append(pk)
        return GameDetail(pk, TeamRef(1,"A"), TeamRef(2,"B"), "Final")
    async def logos(_ids):
        return {}
    monkeypatch.setattr(s.c.mlb, "get_schedule", schedule)
    monkeypatch.setattr(s.c.mlb, "get_live_game", game)
    monkeypatch.setattr(s.c.mlb, "get_team_logos", logos)
    monkeypatch.setattr(s.w, "set_game_detail", lambda detail: shown.append(detail.game_pk))
    s.c.load_schedule("2026-07-01")
    s.c.load_schedule("2026-07-03")
    s.c.load_schedule("2026-07-02")
    s.c.load_schedule("2026-07-02")
    assert len(s.jobs) == 1
    task, done, error = s.jobs[0]
    result = asyncio.run(task())
    error("slow error") if fail_old else done(result)
    assert len(s.jobs) == 2 and s.w.home_view._schedule_state == "loading"
    task2, done2, _ = s.jobs[-1]
    done2(asyncio.run(task2()))
    done(result); error("duplicated delayed completion")
    assert days == ["2026-07-01", "2026-07-02"]
    assert (s.w.home_view._schedule_state, s.w.home_view._schedule_date) == ("empty", "2026-07-02")
    s.jobs.clear()
    s.w.game_selected.emit(101); s.w.game_selected.emit(107); s.w.game_selected.emit(102)
    task, done, error = s.jobs[0]; result = asyncio.run(task())
    error("old error") if fail_old else done(result)
    assert len(s.jobs) == 2 and not shown
    task2, done2, _ = s.jobs[-1]; done2(asyncio.run(task2()))
    done(result); error("stale after latest")
    assert ids == [101,102] and shown == [102] and not s.errors


def case_background_timer_preserves_focus_and_scroll(scene):
    s = scene
    s.w.search_player_selected.emit(101)
    assert s.w.tabs.currentWidget() is s.w.player_view
    _, first_done, _ = s.jobs[-1]
    application_season = s.c.season
    s.w.tabs.setCurrentWidget(s.v)
    s.v._searches[0].setFocus()
    first_done((bundle(101), [2025], 2025))
    assert s.c.season == application_season
    assert s.w.tabs.currentWidget() is s.v and s.v._searches[0].hasFocus()
    s.v.set_player(0, bundle(999))
    s.app.processEvents()
    bar = s.v.table.verticalScrollBar()
    bar.setValue(bar.maximum())
    position = bar.value()
    assert position > 0
    for fail in (False, True, False):
        s.c.player_refresh_timer.timeout.emit()
        s.c.player_refresh_timer.timeout.emit()
        assert s.w.tabs.currentWidget() is s.v and s.v._searches[0].hasFocus()
        _, done, error = s.jobs[-1]
        error("simulated background failure") if fail else done((bundle(101), [2025], 2025))
        s.app.processEvents()
        assert s.w.tabs.currentWidget() is s.v and s.v._searches[0].hasFocus()
        assert bar.value() == position and not s.errors
    s.c.player_refresh_timer.timeout.emit()
    count = len(s.jobs)
    s.w.search_player_selected.emit(101)
    assert len(s.jobs) == count and s.w.tabs.currentWidget() is s.w.player_view


def case_invalidated_player_retries_once_without_navigation(scene):
    from services import provider_cache
    from config.i18n import tr
    s = scene
    s.c.load_player(101, 2025)
    s.w.tabs.setCurrentWidget(s.v)
    payload = bundle(101), [2025], 2025
    stale = s.jobs[-1][1]
    with provider_cache.refresh("MLB"):
        pass
    stale(payload)
    assert s.c._player_busy and len(s.jobs) == 2 and s.w.tabs.currentWidget() is s.v
    with provider_cache.refresh("MLB"):
        pass
    s.jobs[-1][1](payload)
    assert len(s.jobs) == 2 and not s.c._player_busy
    assert s.w.player_view.name_label.text() == tr("조회 실패 · 다시 시도")
    assert s.w.player_view.preview.isHidden() and not s.w.player_view._war_pending and not s.errors


def case_two_way_role_preserves_separate_stats_and_rejects_late_period(scene):
    from models.player import PlayerProfile, PlayerBundle
    s = scene
    profile = lambda role: PlayerProfile(101, "Two way", position="TWP", active_role=role)
    pitcher = PlayerBundle(profile("pitcher"), season=2026, basic={"era": "3.10"}, fangraphs={"fWAR": 1.2})
    batter = PlayerBundle(profile("batter"), season=2026, basic={"ops": ".900"}, fangraphs={"fWAR": 4.1},
                          alternate_role=pitcher)
    s.c.load_player(101, 2026)
    s.jobs[-1][1]((batter, [2026], 2026))
    view = s.w.player_view
    assert not view.role_selector.isHidden() and view.current_bundle.basic["ops"] == ".900"
    assert float(view.war_card.value_label.text()) == 4.1
    view.role_selector.activated.emit(1)
    assert view.current_bundle.profile.is_pitcher and view.current_bundle.basic == {"era": "3.10"}
    assert float(view.war_card.value_label.text()) == 1.2
    s.c.load_pitcher_statcast_period("monthly")
    late = s.jobs[-1][1]
    view.role_selector.activated.emit(0)
    late({"label": "stale"})
    assert not view.current_bundle.profile.is_pitcher and not view._pitcher_period_payload
    assert float(view.war_card.value_label.text()) == 4.1
    assert pitcher.alternate_role is None and batter.alternate_role is pitcher
