"""Replay, Strategy Lab, home cards and history in the running widgets."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from PyQt6.QtCore import QDate, Qt
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication

from config import i18n, preferences
from models.game import GameSummary, TeamRef
from models.player import PlayerBundle, PlayerProfile
from services.game_replay import build_timeline
from services.game_state import Situation
from services.mlb_api import MLBApiService
from tests.replay_feed import feed, play
from ui.game_cards import GameBoard
from ui.main_window import MainWindow
from ui.replay_stage import ReplayStage
from ui.replay_view import ReplayView
from ui.strategy_view import StrategyView


@pytest.fixture
def app():
    language = i18n._language
    i18n.set_language("en")
    yield QApplication.instance() or QApplication([])
    i18n.set_language(language)


@pytest.fixture
def still():
    preferences.save_preferences({"reduce_motion": True})


def detail(**options):
    found = MLBApiService()._parse_live_game(feed(**options))
    found.timeline = build_timeline(found.raw)
    return found


def drop(widget):
    widget.close()
    widget.deleteLater()
    QApplication.processEvents()


def test_stage_clock_runs_every_pitch_the_hit_and_the_result(app):
    stage = ReplayStage()
    try:
        home_run = build_timeline(feed()).plays[1]
        stage.set_play(home_run, ("AWY", "HOM"))
        assert [s.kind for s in stage.segments] == ["ready", "pitch", "hold"] * 2 + ["pan", "hit", "banner"]
        finished, pitches = QSignalSpy(stage.play_finished), QSignalSpy(stage.pitch_changed)
        stage.resize(500, 320)
        for _ in range(900):
            if stage.finished:
                break
            stage.advance(.03)
            stage.grab()                # Every segment must paint.
        assert stage.finished and len(finished) == 1 and [p[0] for p in pitches] == [1]
        assert stage.shown == 2
        stage.show_pitch(0)
        assert stage.segment.kind == "ready" and stage.playing
        stage.pause()
        assert not stage.playing
    finally:
        drop(stage)


def test_reduced_motion_shows_the_result_without_a_clock(app, still):
    stage = ReplayStage()
    try:
        stage.set_play(build_timeline(feed()).plays[1], ("AWY", "HOM"), start=True)
        assert stage.finished and not stage.playing and stage.shown == 2
        stage.show_pitch(0)
        assert not stage.playing and stage.shown == 1
        stage.grab()
    finally:
        drop(stage)


def test_replay_filters_transport_and_links(app, still):
    view = ReplayView()
    try:
        assert not view.empty.isHidden() and view.chart.isHidden()
        view.set_game(detail())
        assert view.empty.isHidden() and view.title.text() == "AWY  2 – 3  HOM"
        assert view.current == view.order()[0]
        view.set_filter("scoring")
        assert view.order() == (1, 6) and view.plays.count() == 2
        view.select(1)
        view.step(1)
        assert view.current == 6 and not view.next.isEnabled() and view.previous.isEnabled()
        view.chart.play_selected.emit(3)        # Outside the filter: show it anyway.
        assert view.current == 3 and view.filter == "all" and view.pitches.count() == 3
        players, moments = QSignalSpy(view.player_selected), QSignalSpy(view.strategy_requested)
        view.batter.click()
        view.strategy.click()
        assert players[0][0] == 101
        assert isinstance(moments[0][0], Situation) and moments[0][0].outs == 2
        assert view.select_at_bat(6) and view.current == 6 and not view.select_at_bat(99)
        view.clear_game()
        assert not view.empty.isHidden() and not view.plays.count()
    finally:
        drop(view)


def test_live_poll_keeps_the_watched_play(app, still):
    view = ReplayView()
    try:
        plays = [play(i, 1, "top", "Single", 0, 0, 0, on=("First",)) for i in range(3)]
        view.set_game(detail(plays=plays, final=False))
        view.select(1)
        view.set_game(detail(plays=plays + [play(3, 1, "top", "Home Run", 0, 2, 0)], final=False))
        assert view.current == 1 and len(view.timeline.plays) == 4
        view.set_game(detail(pk=78))
        assert view.timeline.game_pk == 78 and view.current == view.order()[0]
    finally:
        drop(view)


def test_strategy_inputs_change_the_answer_immediately(app, still):
    lab = StrategyView()
    try:
        lab.set_situation(Situation(9, True, 1, 1, 4, 3), ("AWY", "HOM"))
        before = lab.meter.value
        assert {card.tactic.key for card in lab.cards} == {"steal_second", "sacrifice_bunt"}
        lab.pin.click()
        lab.field.base_toggled.emit(3)
        assert lab.situation.bases == 5 and lab.base_buttons[2].isChecked() and lab.meter.value > before
        assert "HOM +" in lab.pinned.text()
        steal = next(card for card in lab.cards if card.tactic.key == "steal_second")
        steal.bar.set_rate(.1)
        assert steal.gain < 0 and "▼" in steal.verdict.text()
        lab.away.setValue(0)
        assert lab.situation.finished and not lab.cards and lab.meter.value == 1
        lab.preset.setCurrentIndex(5)
        lab.preset.activated.emit(5)
        assert lab.situation == Situation() and lab.outs.checkedId() == 0
        QTest.keyClick(lab.outs.button(2), Qt.Key.Key_Space)
        assert lab.situation.outs == 2
    finally:
        drop(lab)


def test_real_hitter_replaces_the_average_and_late_answers_are_ignored(app, still):
    lab = StrategyView()
    line = {"plateAppearances": 600, "hits": 190, "doubles": 35, "triples": 2, "homeRuns": 50,
            "baseOnBalls": 110, "strikeOuts": 130, "hitByPitch": 6}
    try:
        lab.set_situation(Situation(9, True, 1, 1, 4, 3))
        average = lab.meter.value
        lab.expect_batter(11)
        lab.set_batter(10, "Late Reply", 2026, line)
        assert lab.batter is None
        lab.set_batter(11, "Star Hitter", 2026, line)
        assert lab.hitter.currentData() == "player" and "Star Hitter" in lab.hitter.currentText()
        assert lab.meter.value > average and "600 PA" in lab.batter_note.text()
        lab.expect_batter(12)
        lab.set_batter(12, "No Season", 2026, {})
        assert "No Season" in lab.batter_note.text()
    finally:
        drop(lab)


def summary(pk, status="Live", away=3, home=3, inning=9, outs=1, bases=3):
    return GameSummary(pk, "2026-07-01T23:00:00Z", status, "In Progress" if status == "Live" else status, TeamRef(1, "Away", "AWY", away),
                       TeamRef(2, "Home", "HOM", home), inning, "Bottom", "", outs, bases)


def test_home_cards_rank_tension_reuse_widgets_and_open_a_game(app, still):
    board = GameBoard()
    try:
        board.resize(900, 300)
        board.set_games([summary(1, "Final", 9, 1), summary(2, home=12), summary(3)])
        assert board._order == (3, 2, 1)
        card = board.cards[3]
        assert "Extreme" in card.tag_text()
        chosen = QSignalSpy(board.game_chosen)
        card.click()
        board.set_games([summary(3, away=4)])
        assert board.cards == {3: card} and card.game.away.score == 4
        assert chosen[0][0] == 3
        card.grab()
    finally:
        drop(board)


class Controller:
    """Only what MainWindow reads for navigation."""
    season = 2026
    selected_player_id = selected_player_season = None

    def __init__(self, window):
        self.window, self.calls, self.batters = window, [], []

    def load_player(self, player_id, season=None, **_options):
        self.calls.append((player_id, season))
        self.selected_player_id, self.selected_player_season = player_id, season
        self.window.show_player_loading(player_id)

    def load_strategy_batter(self, *request):
        self.batters.append(request)

    def shutdown(self):
        pass


def test_back_and_forward_restore_page_and_player(app, still):
    window = MainWindow()
    controller = window.controller = Controller(window)
    window.show()
    app.processEvents()
    try:
        assert not window.back_button.isEnabled()
        window.set_game_detail(detail())
        window.tabs.setCurrentWidget(window.game_view)
        app.processEvents()
        controller.load_player(101, 2026)
        app.processEvents()
        controller.load_player(102, 2025)
        app.processEvents()
        window.tabs.setCurrentWidget(window.strategy_view)
        app.processEvents()
        controller.calls.clear()
        window._travel(-1)
        assert window.tabs.currentWidget() is window.player_view and not controller.calls
        window._travel(-1)
        assert controller.calls == [(101, 2026)]
        window._travel(-1)
        assert window.tabs.currentWidget() is window.game_view and window.forward_button.isEnabled()
        for _ in range(3):
            window._travel(1)
        assert window.tabs.currentWidget() is window.strategy_view and not window.forward_button.isEnabled()
    finally:
        drop(window)


def test_gameday_player_and_replay_hand_the_moment_to_the_lab(app, still):
    window = MainWindow()
    controller = window.controller = Controller(window)
    window.show()
    try:
        window.set_game_detail(detail())
        game = window.game_view
        assert not game.replay_button.isHidden() and game.moment_button.isHidden()
        game._select_item(game.plays.item(1, 3))
        assert window.tabs.currentWidget() is window.replay_view and window.replay_view.current == 1
        window.replay_view.strategy.click()
        lab = window.strategy_view
        assert window.tabs.currentWidget() is lab and lab.situation.bases == 1
        assert lab.team_labels == ("AWY", "HOM") and controller.batters == [(101, 2026)]
        line = {"plateAppearances": 600, "hits": 190, "doubles": 35, "triples": 2, "homeRuns": 50,
                "baseOnBalls": 110, "strikeOuts": 130}
        window.show_player(PlayerBundle(PlayerProfile(9, "Named Hitter", position="CF"), basic=line, season=2025))
        assert not window.player_view.strategy_button.isHidden()
        window.player_view.strategy_button.click()
        assert lab.batter[0] == 9 and lab.batter[2] == 2025
        window.date_edit.setDate(QDate(2020, 1, 1))
        assert window.replay_view.timeline is None
    finally:
        drop(window)


def test_empty_day_offers_the_latest_games_only_for_that_day(app, still):
    window = MainWindow()
    home = window.home_view
    try:
        latest = {"date": "2026-10-28", "count": 1, "series": "World Series", "away": "A", "home": "B", "away_score": 4, "home_score": 1}
        home.set_schedule_state("empty", "2026-12-25")
        home.set_latest_day(latest, "2026-12-24")
        assert home.latest.isHidden()
        home.set_latest_day(latest, "2026-12-25")
        assert not home.latest.isHidden() and "2026-10-28" in home.latest_heading.text()
        preferences.save_preferences({"language": "ko"})
        home.set_latest_day({**latest, "away": "Milwaukee Brewers"}, "2026-12-25")
        assert "밀워키" in home.latest_matchup.text() and "Milwaukee" not in home.latest_matchup.text()
        home.latest_button.click()
        assert window.date_edit.date() == QDate(2026, 10, 28)
        home.set_schedule_state("ready", "2026-10-28", 1)
        assert home.latest.isHidden()
    finally:
        drop(window)


def test_latest_day_lookup_skips_unfinished_days_and_widens_once(monkeypatch):
    calls = []
    team = lambda score: {"team": {"name": "Club"}, "score": score}
    done = {"status": {"abstractGameState": "Final"}, "seriesDescription": "Regular Season", "teams": {"away": team(1), "home": team(2)}}

    async def answer(_url, params=None, **_options):
        calls.append((params["startDate"], params["endDate"]))
        if len(calls) == 1:
            return {"dates": [{"date": "2026-02-20", "games": [{"status": {"abstractGameState": "Preview"}, "teams": {}}]}]}
        return {"dates": [{"date": "2025-10-01", "games": [done]}, {"date": "2025-11-01", "games": [done]}]}

    monkeypatch.setattr("services.mlb_api.async_get_json", answer)
    found = asyncio.run(MLBApiService().get_latest_game_day("2026-02-24"))
    assert found["date"] == "2025-11-01" and found["home_score"] == 2
    assert len(calls) == 2 and calls[1][1] < calls[0][0]


def test_window_can_close_in_the_middle_of_every_transition(app):
    for _ in range(4):
        window = MainWindow()
        window.show()
        window.set_game_detail(detail())
        app.processEvents()
        for index in (2, 7, 1):
            window.tabs.setCurrentIndex(index)
        sweep = window.tabs._sweep
        assert sweep.isVisible() and sweep.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        window.close()
        assert sweep.animation.state() == sweep.animation.State.Stopped
        window.deleteLater()
        app.processEvents()


def test_reduced_motion_changes_pages_without_a_sweep(app, still):
    window = MainWindow()
    window.show()
    try:
        window.tabs.setCurrentIndex(3)
        assert window.tabs._sweep is None
    finally:
        drop(window)


def test_new_labels_exist_in_every_language():
    from ui.replay_stage import CALLS
    from ui.replay_view import FILTERS
    from ui.strategy_view import EVENT_LABELS, PRESETS, TACTICS
    rows = json.loads((Path(__file__).parents[1] / "config/translations.json").read_text(encoding="utf-8"))
    known = {r["en"] for r in rows if r.get("ko") and r.get("ja")}
    wanted = {*CALLS.values(), *EVENT_LABELS.values(), *(t for pair in TACTICS.values() for t in pair),
              *(label for label, _s in PRESETS), *(label for _k, label in FILTERS), "Calm", "Medium", "Tense", "Extreme"}
    assert wanted <= known
