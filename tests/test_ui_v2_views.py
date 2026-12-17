"""Offline view contracts: real Qt widgets, synthetic player and game payloads."""
import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from config.i18n import set_language, tr, translate_widgets
from models.game import GameDetail, LineupPlayer, TeamRef
from models.player import PlayerBundle, PlayerProfile
from ui.compare_view import CompareView
from ui.game_view import GameView
from ui.home_view import HomeView
from ui.lineup_view import LineupView
from ui.player_view import PlayerView


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_bat_tracking_renders_one_season_and_rejects_stale_requests(app, monkeypatch):
    from config.preferences import save_preferences
    monkeypatch.delattr(app, "motion_manager", raising=False)
    save_preferences({"reduce_motion": True})
    player = PlayerView()
    player.resize(1080, 720)
    player.show()
    panel = player.bat_tracking
    try:
        assert panel.isHidden() and player.summary_container.isHidden()
        player.set_bundle(PlayerBundle(PlayerProfile(1, "One", position="CF")))
        player.set_bat_tracking_loading(1, 2026)
        assert panel.status.text() == tr("Loading bat tracking…")
        player.set_bat_tracking(1, 2026, {
            "avg_bat_speed": 74.67, "swing_length": 7.88, "competitive_swings": 1039,
            "fast_swing_rate": 0, "squared_up_per_swing": 23.91,
            "squared_up_per_contact": float("nan"), "blast_rate_swing": None,
            "fetched_at": "2026-10-12T17:41:22+00:00",
            "source_url": "https://baseballsavant.mlb.com/leaderboard/bat-tracking?seasonStart=2026",
        })
        app.processEvents()
        assert [label.text() for label in panel.values.values()] == [
            "74.7 mph", "7.9 ft", "1,039", "0.0%", "23.9%", "N/A", "N/A"
        ]
        assert "2026-10-12 17:41 UTC" in panel.source.text()
        assert "baseballsavant.mlb.com" in panel.source.text()
        assert not panel.details.isVisible()
        QTest.keyClick(panel.toggle, Qt.Key.Key_Space)
        assert panel.details.isVisible()
        assert panel.bars["fast_swing_rate"].value() == 0
        assert panel.bars["squared_up_per_swing"].value() == 239
        assert panel.bars["blast_rate_swing"].isHidden()
        assert not getattr(panel.details, "_reveal_animation", None)
        for lang in ("ko", "ja", "en"):
            set_language(lang)
            translate_widgets(player)
            assert panel.title.text() == tr("Bat Tracking")
            assert panel.captions["avg_bat_speed"].text() == tr("Bat Speed")
            assert panel.values["avg_bat_speed"].text() == "74.7 mph"
        player.set_bat_tracking(1, 2025, {"avg_bat_speed": 90})
        assert panel.values["avg_bat_speed"].text() == "74.7 mph"
        player.set_loading(2)
        player.set_bat_tracking(1, 2026, {"avg_bat_speed": 80})
        assert panel.isHidden() and player.summary_container.isHidden()
        player.set_bundle(PlayerBundle(PlayerProfile(2, "Two", position="P")))
        player.set_bat_tracking_loading(2, 2026)
        assert panel.isHidden()
        player.set_bundle(PlayerBundle(PlayerProfile(3, "Three", position="TWP")))
        player.set_bat_tracking_loading(3, 2026)
        player.set_bat_tracking(3, 2026, {})
        assert panel.status.isVisible() and "N/A" in panel.status.text()
        assert panel.summary.isHidden() and panel.toggle.isHidden()
        player.set_bat_tracking(3, 2026, {}, failed=True)
        assert panel.status.text() == tr("Bat tracking unavailable")
    finally:
        player.close()
        set_language("en")


def test_game_update_keeps_scores_names_and_interaction_in_sync(app):
    game, home, lineup = GameView(), HomeView(), LineupView()
    try:
        game.resize(980, 680)
        game.show()
        game.clear_game()
        assert game.empty.isVisible() and game.linescore.isHidden()
        detail = GameDetail(1, TeamRef(1, "San Diego", "SD", 0),
                            TeamRef(2, "Toronto", "블루제이스", 13), "Final",
                            batter=LineupPlayer(27, "Batter"), recent_play="A long play. " * 20)
        set_language("ko")
        game.set_game(detail)
        home.set_game_detail(detail)
        lineup.set_game(detail)
        translate_widgets(game)
        # Showing the score strip queues a second layout after translation
        # supplies the final wrapped play width. Let both event turns settle.
        app.processEvents()
        app.processEvents()
        assert game.away_label.text() == "SD"
        assert home.scoreboard_matchup.text().startswith("SD ")
        assert game.score_label.text() == "0  –  13"
        for label in (game.score_label, game.home_label, game.play_label):
            assert label.height() >= label.heightForWidth(label.width())
        assert game.score_label.width() >= game.score_label.fontMetrics().horizontalAdvance(game.score_label.text())
        assert game.batter_button.isEnabled()
        game.clear_game()
        lineup.clear_game()
        home.set_schedule_state("empty")
        assert not game.batter_button.isEnabled()
        assert game.empty.isVisible() and home.scoreboard.isHidden()
        assert game.player_tables.isHidden() and not game.boxscore.isVisible()
        assert game.boxscore.rowCount() == 0
        assert lineup.home_box.title() == tr("Home Lineup")
    finally:
        for widget in (game, home, lineup):
            widget.close()
        set_language("en")


def test_comparison_empty_state_does_not_render_empty_chart_frames(app):
    view = CompareView()
    try:
        assert view.results.isHidden() and not view.empty.isHidden()
        view.set_player(0, PlayerBundle(PlayerProfile(1, "One", position="P")))
        assert not view.results.isHidden() and view.empty.isHidden()
        assert view.table.rowCount() > 0
        view.set_loading(0, 2)
        assert view.results.isHidden() and view.table.rowCount() == 0
    finally:
        view.close()
