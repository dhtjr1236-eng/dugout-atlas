"""Game-day and home regressions. No network, persisted profile or release artifacts."""
from __future__ import annotations

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication

from config.i18n import set_language, tr, translate_widgets
from models.game import GameDetail, LineupPlayer, TeamRef
from services.home_service import HomeSnapshot, RecapMetric, SeasonRecap
from ui.game_snapshot import game_context
from ui.game_view import GameView
from ui.home_view import HomeView


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _game(status="Final"):
    return GameDetail(
        3, TeamRef(1, "Away", "SD", 0), TeamRef(2, "Home", "LAD", 2), status,
        inning=9, inning_state="Bottom", on_first=True,
        raw={"gameData": {"datetime": {"officialDate": "2025-04-01"},
                          "venue": {"name": "Test Park"}}},
    )


def test_box_lines_keep_game_and_role_separate(app):
    game = _game()
    game.away_lineup = [LineupPlayer(11, "Two way", "DH")]
    game.away_pitchers = [LineupPlayer(11, "Two way", "P")]
    game.raw["liveData"] = {"boxscore": {"teams": {"away": {"players": {"ID11": {
        "stats": {"batting": {"atBats": 4, "hits": 0}, "pitching": {
            "inningsPitched": "5.2", "hits": 3, "numberOfPitches": 90, "strikes": 62}},
        "seasonStats": {"batting": {"rbi": 50}},
    }}}}}}
    view = GameView()
    try:
        view.set_game(game)
        assert view.boxscore.rowCount() == view.pitching.rowCount() == 1
        assert view.boxscore.item(0, 3).text() == "4"
        assert view.boxscore.item(0, 5).text() == "0"
        assert view.boxscore.item(0, 6).text() == "—"
        assert view.pitching.item(0, 3).text() == "5.2"
        assert view.pitching.item(0, 4).text() == "3"
        assert view.pitching.item(0, 10).text() == "90"
        assert view.pitching.item(0, 11).text() == "62"
        assert view.pitching.item(0, 4).data(Qt.ItemDataRole.UserRole) == 11
        set_language("ko")
        translate_widgets(view)
        assert view.pitching.item(0, 1).text() == view.boxscore.item(0, 1).text() == "SD"
    finally:
        set_language("en")
        view.close()


def test_decisions_and_count_follow_the_displayed_game(app):
    view = GameView()
    game = _game("In Progress")
    try:
        view.set_game(game)
        assert not view.baseball_diamond.isHidden() and view.baseball_diamond.runner_1b
        assert view.count_label.text() == "0-0"
        game.status = "Final"
        game.raw["liveData"] = {"decisions": {
            "winner": {"id": 42, "fullName": "Winner"}, "loser": {"fullName": "Loser"}}}
        view.set_game(game)
        assert view.baseball_diamond.isHidden() and not view.baseball_diamond.runner_1b
        assert view.count_label.isHidden()
        assert view._decisions["save"][1].isHidden()
        spy = QSignalSpy(view.player_selected)
        view._decisions["winner"][1].click()
        view._decisions["loser"][1].click()
        assert [list(v) for v in spy] == [[42]]
        view.set_game(_game("Scheduled"))
        assert view._decisions["winner"][1].isHidden()
        assert view._decisions["winner"][1].property("mlbam_id") is None
    finally:
        view.close()


def test_scheduled_time_uses_explicit_zone_not_viewer_timezone():
    game = _game("Scheduled")
    game.raw["gameData"]["datetime"]["dateTime"] = "2025-04-01T21:05:00-04:00"
    assert "2025-04-02 01:05 UTC" in game_context(game)
    game.raw["gameData"]["status"] = {"startTimeTBD": True}
    assert "UTC" not in game_context(game)
    assert "2025-04-01" in game_context(game)


def test_date_change_clears_stale_score_but_refresh_does_not(app):
    home, game = HomeView(), GameView()
    try:
        home.schedule_changed.connect(game.set_schedule_state)
        home.set_schedule_state("ready", "2025-04-01", 13)
        assert "13" in home.schedule.text()
        spy = QSignalSpy(home.game_requested)
        home.gameday.click()
        assert len(spy) == 1
        detail = _game()
        detail.home.score = None
        detail.linescore = [{"num": 1, "away": 0, "home": None}]
        home.set_game_detail(detail)
        game.set_game(detail)
        assert tr("Live Scoreboard") not in home.scoreboard_heading.text()
        assert game.linescore.item(1, 1).text() == "—"
        home.set_schedule_state("loading", "2025-04-01")
        assert not home.scoreboard.isHidden() and game.empty.isHidden()
        home.set_schedule_state("loading", "2025-04-02")
        assert home.scoreboard.isHidden() and not game.empty.isHidden()
        home.set_schedule_state("empty", "2025-04-02")
        assert "2025-04-02" in game.empty_date.text()
        assert game.empty_message.text() == tr("No MLB games found for this date")
    finally:
        home.close()
        game.close()


def test_recap_filter_matches_favorites_without_losing_roles(app):
    view = HomeView()
    try:
        people = tuple({"id": n, "name": f"Test {n}", "team": team}
                       for n, team in ((40, "SD"), (41, "LAD")))
        recaps = tuple(SeasonRecap(n, f"Test {n}", role, (RecapMetric("fWAR", 0, None),))
                       for n, role in ((40, "batter"), (40, "pitcher"), (41, "pitcher")))
        view.set_snapshot(HomeSnapshot(view.season.value(), people, 2, 1, 3, "", recaps))
        view.favorite_search.setText("SD")
        assert [card.property("player_id") for card in view.recap_cards if not card.isHidden()] == [40, 40]
        view.favorite_search.setText("ZZZ")
        assert view.recap_heading.isHidden()
        view.favorite_search.clear()
        assert not view.recap_heading.isHidden()
        assert all(not card.isHidden() for card in view.recap_cards)
    finally:
        view.close()


def test_final_uses_official_team_batting_not_last_at_bat_or_starters(app):
    view = GameView()
    game = _game("Final")
    game.away_lineup = [LineupPlayer(15, "A", game_stats={"homeRuns": 1})]
    game.raw["liveData"] = {"boxscore": {"teams": {
        "away": {"teamStats": {"batting": {"homeRuns": 2, "stolenBases": 0}}},
        "home": {"teamStats": {"batting": {"homeRuns": 0}}},
    }}}
    try:
        view.set_game(game)
        assert view.team_totals["homeRuns"][1].text() == "2  –  0"
        assert view.team_totals["stolenBases"][1].text() == "0  –  —"
        assert view.team_totals["baseOnBalls"][1].isHidden()
        game.status = "In Progress"
        view.set_game(game)
        assert all(label.isHidden() for _, label in view.team_totals.values())
        assert view.count_label.text() == view.outs_label.text() == "—"
        assert view.baseball_diamond.isHidden()
    finally:
        view.close()
