"""Local/offline scorebook checks. No network calls or real player records."""
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QLabel

from config import i18n
from controllers.app_controller import AppController
from models.player import PlayerBundle, PlayerProfile
from ui.compare_view import CompareView
from ui.league_view import LeagueView


@pytest.fixture
def app():
    active = QApplication.instance() or QApplication([])
    previous = i18n._language
    i18n.set_language("en")
    yield active
    i18n.set_language(previous)


def _visible(table):
    return [table.item(r, 0).text() for r in range(table.rowCount()) if not table.isRowHidden(r)]


def _teams():
    return [
        dict(team_id=119, team="Los Angeles Dodgers", wins=9, wild_card_rank="10", league_rank="4"),
        dict(team_id=135, team="San Diego Padres", wins=102, wild_card_rank="2", league_rank="2"),
        dict(team_id=137, team="San Francisco Giants", wins=None, wild_card_rank="3"),
    ]


def test_comparison_local_source_filter_and_common_coverage(app):
    view = CompareView()
    try:
        for slot in (0, 1):
            view.set_loading(slot, 9000 + slot, 2025)
            view.set_player(slot, PlayerBundle(
                PlayerProfile(9000 + slot, f"Sample {slot}", position="CF"),
                basic={"plateAppearances": 0, **({"avg": ".200"} if not slot else {})},
                fangraphs={"AVG": .315, "fWAR": 0.0},
                bref={"bWAR": -0.4} if not slot else {},
                statcast={"Average Exit Velocity": 89.3},
            ))
        assert "2025" in view._profile_labels[0].text() and "0 PA" in view._profile_labels[0].text()
        assert "A: MLB" in view.metric_detail.text() and "B: FanGraphs" in view.metric_detail.text()
        view.metric_search.setText("WAR")
        assert _visible(view.table) == ["fWAR", "bWAR"]
        view.shared_only.setChecked(True)
        assert _visible(view.table) == ["fWAR"]
        assert "FanGraphs" in view.metric_detail.text()
        view.metric_search.setText("Savant")
        assert "Avg EV" in _visible(view.table)
        view.metric_search.setText("unavailable metric")
        assert not _visible(view.table)
        assert "No matching metrics" in view.metric_detail.text()
        view.metric_search.clear()
        view.set_league_context(0, {"AVG": {"value": .2, "percentile": 35, "population": 157}})
        # While B is pending, the denominator belongs to A, not to the whole card.
        card = view.insights.itemAt(2).widget()
        assert any(label.text() == "A: N = 157" for label in card.findChildren(QLabel))
        view.set_league_context(1, {"AVG": {"value": .315, "percentile": 88, "population": 157}})
        assert "157" in view.insights.itemAt(2).widget().title()
        view.set_league_context(1, {"AVG": {"value": .315, "percentile": 88, "population": 158}})
        card = view.insights.itemAt(2).widget()
        assert any("157" in label.text() and "158" in label.text() for label in card.findChildren(QLabel))
        for lang in ("ko", "ja", "en"):
            i18n.set_language(lang)
            i18n.translate_widgets(view)
            assert view.metric_search.placeholderText() == i18n.tr("Find a metric or source")
            assert view.shared_only.isChecked()
            assert view.table.rowCount() == 27
    finally:
        view.close()


def test_overall_uses_one_war_definition_at_a_time(app):
    view = CompareView()
    try:
        for i, name in enumerate(("Example A", "Example B")):
            view.set_player(i, PlayerBundle(PlayerProfile(8100+i, name, position="P"),
                                             fangraphs={"fWAR": 3-i}, bref={"bWAR": 1+i}))
        overall = view.insights.itemAt(view.insights.count()-2).widget()
        picker = overall.findChild(QComboBox)
        assert "Example A" in overall.findChild(QLabel, "insightWinner").text()
        picker.setCurrentIndex(1)
        assert "Example B" in overall.findChild(QLabel, "insightWinner").text()
        view.refresh_presentation()
        assert view._war_basis == "bWAR"
    finally:
        view.close()


def test_sorted_team_identity_and_pending_selection(app):
    view = LeagueView()
    try:
        view.set_standings(_teams(), 2025)
        view.set_league_stats([dict(row, OPS=ops) for row, ops in zip(_teams(), [".920", "1.012", None])])
        view.resize(960, 560)
        view.show()
        app.processEvents()
        chosen = []
        view.team_selected.connect(chosen.append)
        for index, (column, first) in enumerate(((1, 135), (6, 119), (6, 135))):
            view.tabs.setCurrentIndex(index)
            table = view.tabs.currentWidget()
            table.sortItems(column, Qt.SortOrder.DescendingOrder)
            table.setCurrentCell(0, 0)
            table.setFocus()
            app.processEvents()
            QTest.keyClick(table, Qt.Key.Key_Return)
            assert chosen[-1] == first
            if index != 1:
                assert table.item(2, column).text() == "—"
        view.tabs.setCurrentIndex(0)
        view.standings_table.sortItems(1, Qt.SortOrder.AscendingOrder)
        assert [view.standings_table.item(i, 1).text() for i in range(3)] == ["9", "102", "—"]
        view.set_standings(list(reversed(_teams())), 2025)
        view._standing_double_click(0, 0)
        assert chosen[-1] == 119
        view.team_search.setText("Padres")
        assert _visible(view.standings_table) == ["San Diego Padres"]
        i18n.set_language("ko")
        i18n.translate_widgets(view)
        assert _visible(view.standings_table) == ["샌디에이고 파드리스"]
        view.team_search.setText("다저스")
        assert _visible(view.standings_table) == ["LA 다저스"]
        view.team_search.setText("Nothing")
        assert i18n.tr("No matching teams.") in view.meta.text()
    finally:
        view.close()


def test_standings_and_team_callbacks_cannot_cross_seasons(app):
    view = LeagueView()
    jobs, errors = [], []
    class Harness:
        _run_latest = AppController._run_latest
        load_league = AppController.load_league
        load_team_stats = AppController.load_team_stats
        _active_reads = {}
        _queued_reads = {}
        _default_error = staticmethod(errors.append)
        window = SimpleNamespace(league_view=view, set_busy=lambda _: None)

        def _run(self, task, done, on_error):
            jobs.append((done, on_error))
    ctrl = Harness()
    view.team_selected.connect(ctrl.load_team_stats)
    try:
        ctrl.season = 2024
        ctrl.load_league()
        ctrl.season = 2025
        ctrl.load_league()
        jobs[0][0]((_teams(), []))
        assert view.displayed_season is None
        jobs[1][0]((_teams(), []))
        assert view.displayed_season == 2025
        ctrl.season = 2026
        view._standing_double_click(0, 0)
        view._standing_double_click(1, 0)
        jobs[2][1]("stale error")
        assert not errors and view.detail_team_id == 135
        assert ctrl._active_reads["team-stats"][0] == (135, 2025)
        jobs[3][0]({"hitting": {"homeRuns": 0, "avg": ".259"}})
        assert ".259" in view.team_stats_label.text()
        assert "HR  0" in view.team_stats_label.text()
        view._standing_double_click(0, 0)
        view.set_standings(_teams(), 2026)
        jobs[4][0]({"pitching": {"era": "7.12"}})
        assert "7.12" not in view.team_stats_label.text()
    finally:
        view.close()
