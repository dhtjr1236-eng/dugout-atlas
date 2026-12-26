"""Feed parsing: state is carried between plays and never invented."""
from types import SimpleNamespace

import pytest

from services.game_replay import PLATE_Y, build_timeline, live_situation, pitch_flight
from tests.replay_feed import COORDS, feed, pitch, play


def test_flight_starts_at_release_and_crosses_the_front_of_the_plate():
    flight = pitch_flight({"coordinates": COORDS, "extension": 6.5})
    assert flight.at(0)[1] == pytest.approx(54, abs=.01)
    assert flight.at(flight.duration)[1] == pytest.approx(PLATE_Y, abs=1e-6)
    assert flight.at(99) == flight.at(flight.duration)
    assert .3 < flight.duration < .5
    for broken in ({}, {"coordinates": {}}, {"coordinates": {**COORDS, "vY0": 0}},
                   {"coordinates": {**COORDS, "aZ": "nan"}}, {"coordinates": None}):
        assert pitch_flight(broken) is None


def test_state_scores_and_swings_are_carried_between_plays():
    game = build_timeline(feed())
    single, homer, double_play, strikeout, walk, _single, walk_off = game.plays
    assert (homer.before.bases, homer.before.outs, homer.runs) == (1, 0, 2)
    assert homer.swing > .2 and homer.home_after < homer.home_before
    assert double_play.outs_after == 2 and strikeout.before.outs == 2
    assert walk.before.bases == 0 and walk.before.inning == 9 and walk.before.away == 2
    assert walk_off.home_after == 1 and walk_off.before.bases == 3
    assert game.final and game.lead_changes == 1
    assert game.comeback < .15
    assert game.scoring() == (1, 6) and 6 in game.key_moments(1)
    assert list(game.key_moments()) == sorted(game.key_moments())


def test_pitch_counts_families_and_batted_ball():
    game = build_timeline(feed())
    pitches = game.plays[3].pitches
    assert [(p.balls, p.strikes, p.call) for p in pitches] == [(0, 0, "called"), (0, 1, "swinging"), (0, 2, "swinging")]
    assert pitches[0].family == "fast" and pitches[0].plate_x is not None
    hit = game.plays[1].hit
    assert hit.carry == 410 and abs(hit.spray) < 1e-6
    assert hit.at(0)[2] == pytest.approx(3) and hit.at(1)[2] == pytest.approx(0, abs=1e-6)
    assert hit.at(1)[1] == pytest.approx(410) and hit.at(.5)[2] > 40


def test_extra_inning_runner_only_in_the_regular_season():
    row = [play(0, 10, "top", "Strikeout", 1, 0, 0)]
    assert build_timeline(feed(row, final=False)).plays[0].before.bases == 2
    assert build_timeline(feed(row, final=False, kind="W")).plays[0].before.bases == 0


def test_incomplete_and_malformed_plays_do_not_move_the_line():
    live = play(1, 1, "top", "", 0, 0, 0, events=[{"isPitch": True, "details": {}, "count": {}}])
    live["about"]["isComplete"] = False
    live["result"] = {}
    game = build_timeline(feed([play(0, 1, "top", "Flyout", 1, 0, 0), live, "junk", {"about": {}}], final=False))
    assert len(game.plays) == 2
    current = game.plays[1]
    assert not current.complete and current.home_after == current.home_before and current.before.outs == 1
    assert current.pitches[0].flight is None and current.pitches[0].in_zone is None
    assert not game.final and game.comeback == 0
    for empty in (None, {}, {"liveData": {"plays": {"allPlays": []}}}, {"liveData": []}):
        assert build_timeline(empty) is None


def row(state="Top", inning=8, outs=1, bases=3, status="Live", **extra):
    values = dict(status=status, detailed_status="In Progress", inning=inning, inning_state=state, outs=outs, bases=bases,
                  game_type="R", game_date="2026-07-01T00:00:00Z", away=SimpleNamespace(score=2), home=SimpleNamespace(score=3))
    return SimpleNamespace(**{**values, **extra})


def test_schedule_rows_become_situations_between_and_during_halves():
    now = live_situation(row())
    assert (now.inning, now.bottom, now.outs, now.bases) == (8, False, 1, 3)
    middle, end = live_situation(row("Middle")), live_situation(row("End"))
    assert (middle.inning, middle.bottom, middle.outs, middle.bases) == (8, True, 0, 0)
    assert (end.inning, end.bottom) == (9, False)
    assert live_situation(row("End", inning=9)).bases == 2
    for absent in (row(status="Final"), row(inning=None), row(home=SimpleNamespace(score=None)),
                   row(detailed_status="Delayed: Rain Delay"), row("Warmup")):
        assert live_situation(absent) is None


def test_pitch_helper_matches_measured_location():
    sample = pitch()["pitchData"]
    end = pitch_flight(sample).at(9)
    assert (end[0], end[2]) == pytest.approx((sample["coordinates"]["pX"], sample["coordinates"]["pZ"]))
