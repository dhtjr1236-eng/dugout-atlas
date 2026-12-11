from __future__ import annotations

from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWidgets import QApplication

from config.i18n import set_language, tr
from services.fangraphs_service import FanGraphsService
from services.ops_race import OpsResult, cumulative_ops
from services.season_race import RacePlayer
from tests.test_ops_race import axis_games, fixture_row
from tests.test_season_race import MemoryDB
from ui.season_race_view import SeasonRaceView


@pytest.fixture
def view():
    app = QApplication.instance() or QApplication([])
    w = SeasonRaceView(SimpleNamespace(fangraphs=FanGraphsService(MemoryDB())))
    w.players = [RacePlayer(10, 'Player A', 'bat'), RacePlayer(20, 'Player B', 'bat')]
    w.metric.setCurrentIndex(1)
    w.resize(1200, 880)
    yield w, app
    w.close(); app.processEvents(); set_language('en')


def result():
    axis, games = axis_games()
    a = cumulative_ops([fixture_row(), fixture_row(2)], axis, games, '2025-10-01')
    b = cumulative_ops([fixture_row(hits=1, totalBases=1)], axis, games, '2025-10-01')
    return OpsResult(axis, (RacePlayer(10, 'Player A', 'bat'), RacePlayer(20, 'Player B', 'bat')), (a, b), 3, 0)


def test_ops_selection_routes_to_mlb_not_fangraphs(view, monkeypatch):
    w, app = view
    called = []
    monkeypatch.setattr(w.service, 'prepare', lambda *a: pytest.fail('OPS requested FanGraphs'))
    monkeypatch.setattr(w.ops_service, 'load', lambda players, season, *a: called.append((players, season)) or result())
    w.start('full')
    loop = QEventLoop(); QTimer.singleShot(250, loop.quit); loop.exec()
    assert len(called) == 1 and not w._workers
    assert w._confirmation is None
    assert w.figure.axes[0].get_ylabel() == 'OPS'
    assert '1.350' in w.summary_cards[0].text()
    assert '+0.700' in w.summary_cards[2].text()


def test_resample_changes_only_local_endpoints_and_keeps_fixed_axis(view, monkeypatch):
    w, _ = view
    w._ops_loaded(result())
    monkeypatch.setattr(w.ops_service, 'load', lambda *a: pytest.fail('filter requested network'))
    w.granularity.setCurrentIndex(3)
    assert len(w.axis.dates) == 3
    limits = w.figure.axes[0].get_ylim()
    w.slider.setValue(0)
    assert w.figure.axes[0].get_ylim() == limits
    assert '5 PA' in w.summary_cards[0].text()
    w.slider.setValue(2)
    assert '10 PA' in w.summary_cards[0].text()
    assert tr('Small sample: fewer than 50 PA.') in w.summary_cards[2].text()
    w.metric.setCurrentIndex(0)
    assert not w.points[0] and w._ops_result is None
    assert w.figure.axes[0].get_ylabel() == 'fWAR'


def test_pitching_ops_blocked_without_network(view, monkeypatch):
    w, _ = view
    w.role_boxes[1].setCurrentIndex(1)
    monkeypatch.setattr(w.ops_service, 'load', lambda *a: pytest.fail('pitching OPS requested'))
    w.start('full')
    assert w._last_error == 'OPS requires two batting roles.' and not w._workers


@pytest.mark.parametrize('language', ['en', 'ko', 'ja'])
def test_ops_localization_and_export(view, language, tmp_path):
    w, app = view
    set_language(language); w.retranslate(); w._ops_loaded(result())
    w.show(); app.processEvents()
    assert tr('OPS difference (A − B)') in w.summary_cards[2].text()
    assert 'FanGraphs' not in w.notice.text()
    assert w.save_image(tmp_path/f'ops-{language}.png')


def test_ops_range_without_player_records_cannot_play_or_export(view, monkeypatch, tmp_path):
    from PyQt6.QtCore import QDate

    w, _ = view
    axis, games = axis_games()
    player_points = cumulative_ops([
        fixture_row(2, hits=0, baseOnBalls=0, totalBases=0, plateAppearances=4),
    ], axis, games, '2025-10-01')
    local = OpsResult(axis, tuple(w.players), (player_points, {}), 2, 0)
    w._ops_loaded(local)
    monkeypatch.setattr(w.ops_service, 'load', lambda *args: pytest.fail('range edit requested network'))
    w.range_start.setDate(QDate(2025, 4, 1))
    w.range_end.setDate(QDate(2025, 4, 1))
    w.range_enabled.setChecked(True)

    assert tr('No OPS data for the selected range.') in w.status.text()
    assert not w.play.isEnabled()
    assert not w.save_button.isEnabled() and not w.animation_button.isEnabled()
    w.toggle_play()
    w.choose_animation()
    assert not w.timer.isActive() and w._export_dialog is None
    assert not w.save_image(tmp_path / 'empty.png')
    assert not (tmp_path / 'empty.png').exists()

    w.range_end.setDate(QDate(2025, 4, 2))
    assert w._ops_result is local and w.points[0]['2025-04-02'].value == 0
    assert w.play.isEnabled()
    assert w.save_button.isEnabled() and w.animation_button.isEnabled()

def test_new_selection_clears_local_ops_result(view):
    from models.player import PlayerBundle, PlayerProfile
    w, _ = view
    w._ops_loaded(result())
    w.set_players([PlayerBundle(PlayerProfile(99, 'New')), PlayerBundle(PlayerProfile(100, 'Other'))], 2024)
    assert w._ops_result is None and w.points == [{}, {}]


def test_ops_period_extrema_keep_real_zero_and_skip_missing_data(view):
    w, _ = view
    axis, games = axis_games()
    a = cumulative_ops([
        fixture_row(2, hits=0, baseOnBalls=0, totalBases=0, plateAppearances=4),
        fixture_row(3),
    ], axis, games, '2025-10-01')
    w._ops_loaded(OpsResult(axis, tuple(w.players), (a, {}), 2, 0))

    assert axis.start not in a  # No value before the first game.
    assert a['2025-04-02'].value == 0
    assert '/ 0.000 (2025-04-02)' in w.extrema_label.text()
    assert w.extrema_label.text().splitlines()[1].endswith(': —')
    assert '0.000 (04-02)' in w.animation_snapshot().extrema[0]

def test_three_player_ops_chart_and_cards(view):
    from models.player import PlayerBundle, PlayerProfile
    w, _ = view
    w.set_players([PlayerBundle(PlayerProfile(pid, name)) for pid, name in
                   ((10, 'Player A'), (20, 'Player B'), (30, 'Player C'))], 2025)
    axis, games = axis_games()
    c = cumulative_ops([fixture_row(player=30)], axis, games, '2025-10-01')
    baseline = result()
    w._ops_loaded(OpsResult(axis, (*baseline.players, RacePlayer(30, 'Player C', 'bat')),
                            (*baseline.points, c), 4, 0))
    assert len(w.points) == 3
    assert 'Player C' in w.summary_cards[2].text()
    assert 'OPS difference' not in w.summary_cards[2].text()
    assert len(w.animation_snapshot().values) == 3


def test_reversed_ops_dates_clear_stale_chart_and_block_export(view, monkeypatch, tmp_path):
    from PyQt6.QtCore import QDate

    w, _ = view
    monkeypatch.setattr(w.ops_service, 'load', lambda *args: pytest.fail('range edit requested network'))
    sample = result()
    w._ops_loaded(sample)
    w.range_start.setDate(QDate.fromString(sample.axis.start, 'yyyy-MM-dd'))
    w.range_end.setDate(QDate.fromString(sample.axis.end, 'yyyy-MM-dd'))
    w.range_enabled.setChecked(True)
    dates = w.axis.dates
    assert len(dates) > 1 and w.save_button.isEnabled() and w.animation_button.isEnabled()
    w.slider.setValue(0)
    w.toggle_play()
    assert w.timer.isActive()
    w.choose_animation()
    assert w._export_dialog is not None

    w.range_end.setDate(w.range_start.date().addDays(-1))

    assert tr('Start date must precede end date.') in w.status.text()
    assert w.axis is None and w.points == [{}, {}]
    assert not w.timer.isActive()
    assert w.play.text() == tr('Play')
    assert w.slider.maximum() == 0
    assert not w.play.isEnabled()
    assert not w.save_button.isEnabled() and not w.animation_button.isEnabled()
    assert w._export_dialog is None
    assert not w.save_image(tmp_path / 'stale.png')
    assert not (tmp_path / 'stale.png').exists()
    assert w._ops_result is sample

    w.range_end.setDate(QDate.fromString(sample.axis.end, 'yyyy-MM-dd'))

    assert w.axis.dates == dates and not w._last_error
    assert w.save_button.isEnabled() and w.animation_button.isEnabled()


def test_switch_race_mode_retries_and_old_worker_cannot_repaint(view, monkeypatch, tmp_path):
    import threading
    import numpy as np
    from matplotlib.offsetbox import DrawingArea, OffsetImage
    from PyQt6.QtTest import QTest
    from ui import season_race_view

    w, _ = view
    w._ops_loaded(result())
    w.set_portrait_source('mlb')
    pending = threading.Event()
    release = threading.Event()
    modes = []
    counts = {}

    async def get_photo(pid, *, saved_only):
        modes.append((pid, saved_only))
        if pid != 10:
            return None
        counts[saved_only] = counts.get(saved_only, 0) + 1
        if not saved_only and counts[False] == 1:
            pending.set()
            release.wait(8)
            return np.zeros((32, 32, 4), dtype=np.uint8)
        if saved_only:
            return None
        return np.full((32, 32, 4), 255, dtype=np.uint8)

    def wait_for(predicate):
        for _ in range(150):
            if predicate():
                return
            QTest.qWait(20)
        assert predicate()

    monkeypatch.setattr(season_race_view, 'load_headshot', get_photo)
    try:
        w.marker_mode.setCurrentIndex(1)
        wait_for(pending.is_set)
        w.set_portrait_source('saved')
        wait_for(lambda: (10, True) in modes and len(w._image_workers) == 1)
        assert isinstance(w.renderer.marker(10, 'A', 'red', 'headshot'), DrawingArea)
        assert w.marker_mode.itemText(1) == tr('Saved player photo')
        assert w.save_image(tmp_path / 'saved-empty.png')

        w.set_portrait_source('mlb')
        wait_for(lambda: isinstance(w.renderer.marker(10, 'A', 'red', 'headshot'), OffsetImage))
        assert w.marker_mode.itemText(1) == tr('MLB headshot')
        release.set()
        wait_for(lambda: not w._image_workers)
        marker = w.renderer.marker(10, 'A', 'red', 'headshot')
        assert marker.get_data()[16, 16, 3] == 255
        assert modes.count((10, False)) == 2
        assert w.save_image(tmp_path / 'official-marker.png')
        assert w.animation_snapshot().dates == tuple(w.axis.dates)
    finally:
        release.set()
        wait_for(lambda: not w._image_workers)
