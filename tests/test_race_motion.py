"""Season Race opening, gliding heads and finish, driven without waiting."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from config import preferences
from config.i18n import set_language
from services.fangraphs_service import FanGraphsService
from services.season_race import Point, RacePlayer, demo_points
from tests.test_ops_race_ui import result
from tests.test_season_race import MemoryDB, real_axis
from ui.race_motion import Runner, leader
from ui.season_race_view import SeasonRaceView


def build():
    app = QApplication.instance() or QApplication([])
    set_language('en')
    view = SeasonRaceView(SimpleNamespace(fangraphs=FanGraphsService(MemoryDB())))
    view.players = [RacePlayer(1, 'Player A', 'bat'), RacePlayer(2, 'Player B', 'bat')]
    view.resize(1100, 800)
    return app, view


def load(view):
    view.axis = real_axis()
    view.points = demo_points(view.axis)
    view.slider.setRange(0, len(view.axis.dates) - 1)
    view._buttons()
    view._draw()


@pytest.fixture
def race():
    app, view = build()
    load(view)
    view.show()
    view.intro.stop()
    yield view
    view.close()
    view.deleteLater()
    app.processEvents()


def test_opening_is_full_once_then_brief_and_paints_every_phase():
    app, view = build()
    try:
        view.show()
        intro = view.intro
        assert intro.running and not intro.brief and [e.name for e in intro.entrants] == ['Player A', 'Player B']
        view.resize(1000, 760)
        QTest.qWait(30)
        for _ in range(200):
            if not intro.running:
                break
            intro.advance(.05)
            view.grab()
        assert not intro.running and intro.isHidden() and not intro._panels
        view.hide()
        view.show()
        assert intro.running and intro.brief
        view.hide()
        assert not intro.running
    finally:
        view.close()
        view.deleteLater()
        app.processEvents()


def test_a_click_during_the_opening_ends_it_and_still_works():
    app, view = build()
    try:
        load(view)
        view.show()
        assert view.intro.running and view.intro.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        QTest.mouseClick(view.play, Qt.MouseButton.LeftButton)
        assert not view.intro.running and view.timer.isActive()
    finally:
        view.close()
        view.deleteLater()
        app.processEvents()


@pytest.mark.parametrize('off', ['preference', 'switch'])
def test_reduced_motion_or_the_switch_uses_the_plain_chart(off):
    if off == 'preference':
        preferences.save_preferences({'reduce_motion': True})
    app, view = build()
    try:
        view.effects.setChecked(off == 'switch')
        load(view)
        view.show()
        assert not view.intro.running
        view.toggle_play()
        view._advance()
        assert view.timer.isActive() and view.track.isHidden()
        view._ops_loaded(result())
        assert view.track.isHidden()
    finally:
        view.close()
        view.deleteLater()
        app.processEvents()


def test_playback_glides_while_the_labels_follow_real_samples(race):
    race.toggle_play()
    drawn = race.figure.axes[0]
    race._advance()
    track = race.track
    assert track.running and (track.position, track.target) == (0, 1)
    track.advance(.35)
    assert 0 < track.position < 1
    still = race.figure.axes[0]
    for _ in range(3):
        track.advance(1)
        race._advance()
    assert race.figure.axes[0] is still and drawn is still         # No redraw per step.
    assert race.axis.dates[4] in race.values.text() and 'No sampled point' in race.values.text()
    race.grab()
    race.toggle_play()                                      # Pause returns the true chart.
    assert track.isHidden() and all(artist.get_visible() for artist in race._moving)
    assert race.figure.axes[0] is not still


def test_finish_names_the_leader_and_a_still_has_no_effects(race, tmp_path):
    race.slider.setValue(race.slider.maximum() - 1)
    race.toggle_play()
    race._advance()
    assert not race.timer.isActive() and race.track.running
    race.track.advance(5)
    assert race.track._finale is not None and race.track._banner[1] == 'Player B'
    race.grab()
    assert race.save_image(tmp_path / 'still.png') and race.track.isHidden()


def test_equal_finish_claims_no_winner(race):
    race.points = [dict(race.points[0]), dict(race.points[0])]
    race.slider.setValue(race.slider.maximum() - 1)
    race.toggle_play()
    race._advance()
    race.track.advance(5)
    assert race.track.isHidden() and race.track._finale is None


def test_resize_and_drag_during_playback_recover(race):
    race.toggle_play()
    race._advance()
    race.resize(900, 700)
    QTest.qWait(60)
    assert race.track.running and race._scene_key == race._scene()
    race.slider.setValue(60)
    assert race.track.position == 59 and race.track.target == 60
    race.reset()
    assert race.track.isHidden() and race.slider.value() == 0


def test_loaded_ops_lines_race_in_but_filters_do_not(race):
    race._demo = False
    race.metric.setCurrentIndex(1)
    race._ops_loaded(result())
    race.granularity.setCurrentIndex(3)
    assert race.track.isHidden()                            # A local filter just redraws.
    race._ops_loaded(result())
    assert race.track.running and race.track.position == 0 and not race.track.celebrate
    race.track.advance(5)
    assert race.track.isHidden()


def runner(label, *values, peak=-1):
    return Runner(label, label, '#38BDF8', [(i * 7, v) for i, v in enumerate(values)],
                  [str(v) for v in values], QPixmap(20, 20), peak=peak)


def test_runner_interpolates_only_its_position():
    one = runner('A', 0., 1.4, 1.)
    assert one.at(-1) is None and one.at(3.5) == (3.5, pytest.approx(.7))
    assert one.texts[one.passed(6.9)] == '0.0' and one.at(99) == (14, 1.)


def test_leader_needs_everyone_and_a_real_difference():
    a, b = runner('A', 0., 2., 1.), runner('B', 0., 1., 3.)
    assert leader([a, b], 0) is None and leader([a, b], 7) == 0 and leader([a, b], 13.9) == 0
    assert leader([a, b], 14) == 1 and leader([a], 7) is None


def test_lead_change_is_announced_on_the_sample(race):
    race.toggle_play()
    race._advance()
    track = race.track
    track.runners = [runner('A', 1., 2., 1.), runner('B', 0., 1., 3.)]
    track.place(0)
    track.glide(20, 20)
    track.advance(13)
    assert track._banner is None
    track.advance(2)
    assert track._banner[:2] == ['Lead change', 'B']
    race.grab()
    track.advance(1.6)
    assert track._banner is None


def test_no_side_stripes_or_pipe_separators_return():
    from pathlib import Path
    root = Path(__file__).parents[1]
    assert 'border-left' not in (root / 'config/theme.qss').read_text(encoding='utf-8')
    for path in (root / 'ui').rglob('*.py'):
        text = path.read_text(encoding='utf-8')
        assert '" | ' not in text and "' | " not in text and '   |   ' not in text, path.name
