"""A game appears at once; localized names arrive behind it."""
import asyncio
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication

from controllers.app_controller import AppController
from database.sqlite_manager import SQLiteManager
from services import player_name_localization as names
from services.base_http import HttpError
from services.game_replay import build_timeline
from services.mlb_api import MLBApiService
from tests.replay_feed import feed


@pytest.fixture
def localizer(tmp_path, monkeypatch):
    names.install_player_name_localization()
    seed = tmp_path / "seed.json"
    seed.write_text('{"players": []}', encoding="utf-8")
    found = names.PlayerNameLocalizer(seed, tmp_path / "names.json", tmp_path / "override.json", tmp_path / "none.json")
    monkeypatch.setattr(names, "LOCALIZER", found)
    monkeypatch.setattr(names, "read_preferences", lambda: {"language": "ko"})
    return found


def page(monkeypatch, asked, korean):
    def get(url, **_options):
        asked.append(url)
        name = korean if "/ko/" in url else None
        if name is None:
            raise HttpError("HTTP 404", status=404)
        return f'<meta property="og:title" content="{name} Stats, Age">', url
    monkeypatch.setattr(names, "sync_get_page", get)


async def _payload(*_args, **_options):
    return feed()


def test_live_game_never_waits_for_names_and_asks_for_a_missing_page_once(localizer, monkeypatch):
    asked = []
    page(monkeypatch, asked, "홍길동")
    monkeypatch.setattr("services.mlb_api.async_get_json", _payload)
    detail = asyncio.run(MLBApiService().get_live_game(1))
    assert detail.names_pending and not asked
    count = len(detail.names_pending)
    assert asyncio.run(names.complete_game_names(detail)) and not detail.names_pending
    assert len(asked) == count * 2                      # Korean found, Japanese 404.
    again = asyncio.run(MLBApiService().get_live_game(1))
    assert not again.names_pending and len(asked) == count * 2
    assert again.batter.name == "홍길동"


def test_a_temporary_failure_is_asked_again(localizer, monkeypatch):
    def broken(url, **_options):
        raise HttpError("timeout")
    monkeypatch.setattr(names, "sync_get_page", broken)
    localizer.ensure_official_names(7, "Some One")
    assert localizer.missing_languages(7, "Some One") == ["ko", "ja"]


def test_shown_game_is_relabelled_without_moving_the_replay(localizer, monkeypatch, tmp_path):
    from ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    asked = []
    page(monkeypatch, asked, "홍길동")
    monkeypatch.setattr("services.mlb_api.async_get_json", _payload)
    monkeypatch.setattr("config.preferences.read_preferences", lambda: {
        **names.read_preferences(), "reduce_motion": True})
    window = MainWindow()
    controller = AppController(window, SQLiteManager(tmp_path / "db.sqlite3"))
    try:
        detail = asyncio.run(MLBApiService().get_live_game(1))
        detail.timeline = build_timeline(detail.raw)
        controller.selected_game_pk = detail.game_pk
        window.set_game_detail(detail)
        window.replay_view.select(1)
        monkeypatch.setattr(controller, "_run_latest",
                            lambda _c, _k, task, success, _f: success(asyncio.run(task())))
        controller._complete_game_names(detail)
        assert "홍길동" in window.replay_view.batter.text() and window.replay_view.current == 1
        assert window.game_view.plays.item(0, 1).text() == "홍길동"
        # A late answer must not bring back a game that has been left.
        window.replay_view.clear_game()
        shown = []
        monkeypatch.setattr(window, "set_game_detail", shown.append)
        detail.names_pending = {99: "Another Player"}
        controller._complete_game_names(detail)
        assert window.game_detail is None and not shown
    finally:
        controller.shutdown()
        window.close()
        window.deleteLater()
        app.processEvents()
