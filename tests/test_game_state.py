"""The model is checked against published baseball values and exact game rules."""
from dataclasses import replace

import pytest

from services import game_state as model
from services.game_state import Situation

# Tom Tango's 2010-15 run expectancy by outs, for bases coded 1/2/4.
PUBLISHED = {
    0: (.481, .859, 1.100, 1.437, 1.350, 1.784, 1.964, 2.292),
    1: (.254, .509, .664, .884, .950, 1.130, 1.376, 1.541),
    2: (.098, .224, .319, .429, .353, .478, .580, .752),
}


def test_run_expectancy_tracks_the_published_table():
    league = model.normalized(model.LEAGUE)
    for outs, row in PUBLISHED.items():
        for bases, expected in enumerate(row):
            value = model.run_expectancy(Situation(outs=outs, bases=bases), league)
            assert value == pytest.approx(expected, abs=.18), (outs, bases)


def test_every_outcome_conserves_probability_and_runners():
    for outs in range(3):
        for bases in range(8):
            on = bin(bases).count("1")
            for event in model.EVENTS:
                rows = list(model._advance(event, bases, outs))
                assert sum(row[0] for row in rows) == pytest.approx(1)
                for _p, after, extra, runs in rows:
                    if outs + extra < 3:    # Batter + runners = bases + runs + outs.
                        assert on + 1 == bin(after).count("1") + runs + extra, (event, bases, outs)
            assert model.run_distribution(Situation(outs=outs, bases=bases)).sum() == pytest.approx(1)


def test_game_endings_follow_the_rules():
    assert model.home_win_probability(Situation(9, True, 0, 0, 2, 3)) == 1
    assert Situation(9, True, 0, 0, 2, 3).finished
    walk_off = Situation(9, True, 2, 4, 3, 3)
    assert model.after(walk_off, 1, 0, 1) == 1.
    assert model.after(Situation(9, True, 2, 0, 3, 2), 0, 1, 0) == 0.
    # Home leads after the top of the ninth: no bottom half is played.
    assert model.after(Situation(9, False, 2, 0, 2, 3), 0, 1, 0) == 1.
    # A tie moves to the tenth with a runner on second only when that rule applies.
    tied = Situation(9, True, 2, 0, 3, 3)
    assert model.after(tied, 0, 1, 0).bases == 2
    assert model.after(replace(tied, ghost_runner=False), 0, 1, 0).bases == 0


def test_win_probability_is_sane_and_monotonic():
    start = model.home_win_probability(Situation())
    assert .51 < start < .55
    by_lead = [model.home_win_probability(Situation(5, False, 0, 0, 5 - d, 5)) for d in range(-4, 5)]
    assert by_lead == sorted(by_lead)
    assert model.home_win_probability(Situation(1, False, 0, 0, 30, 0)) < .01
    late, early = (model.leverage(Situation(i, True, 1, 3, 4, 3)) for i in (9, 2))
    assert late > 3 > early > 0
    assert model.leverage(Situation(9, True, 0, 0, 0, 9)) < .1


def test_break_even_is_where_the_decision_changes_sign():
    situation = Situation(9, True, 1, 1, 4, 3)
    steal = next(t for t in model.tactics(situation) if t.key == "steal_second")
    assert .6 < steal.break_even < .8
    assert steal.value(steal.break_even) == pytest.approx(steal.baseline)
    assert steal.value(steal.break_even + .05) > steal.baseline > steal.value(steal.break_even - .05)
    bunt = next(t for t in model.tactics(situation) if t.key == "sacrifice_bunt")
    assert bunt.break_even is None      # An out for a base does not pay off here.


@pytest.mark.parametrize("bases,keys", [
    (0, {"intentional_walk"}), (1, {"steal_second", "sacrifice_bunt"}),
    (2, {"steal_third", "sacrifice_bunt", "intentional_walk"}),
    (3, {"steal_third", "double_steal", "sacrifice_bunt"}), (4, {"squeeze", "intentional_walk"}),
    (5, {"steal_second", "squeeze"}), (7, {"squeeze", "intentional_walk"}),
])
def test_only_legal_tactics_are_offered(bases, keys):
    assert {t.key for t in model.tactics(Situation(7, False, 1, bases, 2, 2))} == keys


def test_two_outs_remove_bunts_and_every_tactic_is_a_probability():
    for inning in (1, 8, 9, 11):
        for bottom in (False, True):
            for outs in range(3):
                for bases in range(8):
                    for t in model.tactics(Situation(inning, bottom, outs, bases, 3, 3)):
                        assert not (outs == 2 and t.key in ("sacrifice_bunt", "squeeze"))
                        assert all(-1e-9 <= v <= 1 + 1e-9 for v in (t.success, t.failure, t.baseline) if v is not None)


def test_batter_rates_regress_small_samples_and_reject_partial_lines():
    line = {"plateAppearances": 10, "hits": 8, "doubles": 0, "triples": 0, "homeRuns": 8, "baseOnBalls": 0, "strikeOuts": 0}
    rates, pa = model.batter_rates(line)
    assert pa == 10 and sum(rates.values()) == pytest.approx(1)
    assert model.LEAGUE["homer"] < rates["homer"] < .08      # Not a real 80 % homer hitter.
    assert model.batter_rates({"plateAppearances": 10}) is None
    assert model.batter_rates({**line, "homeRuns": 9}) is None
    assert model.batter_rates({**line, "plateAppearances": 0}) is None
    slugger = model.scaled(1.25)
    spot = Situation(9, True, 1, 1, 4, 3)
    assert model.plate_appearance_value(spot, slugger) > model.plate_appearance_value(spot)


def test_impossible_situations_are_rejected():
    for bad in ({"outs": 3}, {"bases": 8}, {"inning": 0}, {"away": -1}):
        with pytest.raises(ValueError):
            Situation(**bad)
