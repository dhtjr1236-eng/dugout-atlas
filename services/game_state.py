"""Score, inning, outs and runners → run expectancy and win probability.

One small Markov model answers every "what is this moment worth?" question in
the app, so Replay, Home and Strategy Lab can never disagree. It is a *league
average* model: no park, no bullpen, no named batter unless a caller supplies
one for the current plate appearance. Everything is calculated locally.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any

import numpy as np

# Outcome of one plate appearance. "out" is every non-strikeout ball in play
# that retires someone; reaching on an error is folded into the single.
EVENTS = ("walk", "single", "double", "triple", "homer", "strikeout", "out")
# Recent MLB regular-season rates per plate appearance (2021-25, rounded).
LEAGUE = {"walk": .094, "single": .151, "double": .043, "triple": .0036,
          "homer": .030, "strikeout": .225, "out": .4534}
# Runner advancement frequencies. The published 24-state run expectancy table
# is the check on these, see tests/test_game_state.py.
SECOND_SCORES_ON_SINGLE = (.55, .61, .82)      # by outs before the play
FIRST_TO_THIRD_ON_SINGLE = (.27, .28, .33)
FIRST_SCORES_ON_DOUBLE = (.36, .41, .59)
DOUBLE_PLAY = .24          # of ball-in-play outs, runner on 1st, < 2 outs
THIRD_SCORES_ON_OUT = .47  # same denominator, < 2 outs
SECOND_TO_THIRD_ON_OUT = .30
FIRST_TO_SECOND_ON_OUT = .16

HOME_EDGE = .016     # Home hitters reach slightly more often → about 53 %.
MAX_RUNS = 16
MAX_DIFF = 20
# Average absolute swing of one plate appearance; makes leverage 1.0 "ordinary".
AVERAGE_SWING = .033
# A batter's own rates are regressed toward the league by this many PA.
REGRESSION_PA = 200


@dataclass(frozen=True, slots=True)
class Situation:
    """State before a plate appearance. ``bases`` bit 1/2/4 = 1st/2nd/3rd."""
    inning: int = 1
    bottom: bool = False
    outs: int = 0
    bases: int = 0
    away: int = 0
    home: int = 0
    # Regular-season extra innings start with a runner on second (since 2020).
    ghost_runner: bool = True

    def __post_init__(self) -> None:
        if not (self.inning >= 1 and 0 <= self.outs <= 2 and 0 <= self.bases <= 7
                and self.away >= 0 and self.home >= 0):
            raise ValueError("Impossible game situation")

    @property
    def runners(self) -> tuple[bool, bool, bool]:
        return bool(self.bases & 1), bool(self.bases & 2), bool(self.bases & 4)

    @property
    def batting_lead(self) -> int:
        return self.home - self.away if self.bottom else self.away - self.home

    @property
    def finished(self) -> bool:
        """A bottom half that the home team has already won is never played."""
        return self.bottom and self.inning >= 9 and self.home > self.away


def bases_from(first: Any, second: Any, third: Any) -> int:
    return bool(first) | bool(second) << 1 | bool(third) << 2


def normalized(rates: dict[str, float]) -> dict[str, float]:
    total = sum(max(0., float(rates.get(key, 0))) for key in EVENTS)
    if total <= 0:
        raise ValueError("No plate appearance outcomes")
    return {key: max(0., float(rates.get(key, 0))) / total for key in EVENTS}


def scaled(factor: float, base: dict[str, float] = LEAGUE) -> dict[str, float]:
    """Raise or lower every way of reaching base; outs absorb the difference."""
    base = normalized(base)
    reach = {key: base[key] * factor for key in EVENTS[:5]}
    left = max(.05, 1 - sum(reach.values()))
    outs = base["strikeout"] + base["out"]
    return normalized({**reach, "strikeout": left * base["strikeout"] / outs,
                       "out": left * base["out"] / outs})


def batter_rates(line: dict[str, Any], prior: int = REGRESSION_PA) -> tuple[dict[str, float], int] | None:
    """Turn an MLB season batting line into rates, or None when incomplete.

    Small samples are pulled toward the league rather than taken at face value.
    """
    def count(key: str) -> int | None:
        value = line.get(key)
        if isinstance(value, bool):
            return None
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if number >= 0 else None

    needed = {key: count(key) for key in ("plateAppearances", "hits", "doubles", "triples",
                                          "homeRuns", "baseOnBalls", "strikeOuts")}
    if any(value is None for value in needed.values()) or not needed["plateAppearances"]:
        return None
    pa = needed["plateAppearances"]
    singles = needed["hits"] - needed["doubles"] - needed["triples"] - needed["homeRuns"]
    walks = needed["baseOnBalls"] + (count("hitByPitch") or 0)
    out = pa - needed["hits"] - walks - needed["strikeOuts"]
    if singles < 0 or out < 0:
        return None
    seen = {"walk": walks, "single": singles, "double": needed["doubles"], "triple": needed["triples"],
            "homer": needed["homeRuns"], "strikeout": needed["strikeOuts"], "out": out}
    league = normalized(LEAGUE)
    # "single" in the model includes reaching on an error, a hitter's line does not.
    return normalized({key: seen[key] + prior * league[key] for key in EVENTS}), pa


def _advance(event: str, bases: int, outs: int):
    """Yield (probability, new_bases, outs_added, runs) for one outcome."""
    first, second, third = bases & 1, bases >> 1 & 1, bases >> 2 & 1
    on = first + second + third
    if event == "strikeout":
        yield 1., bases, 1, 0
    elif event == "homer":
        yield 1., 0, 0, on + 1
    elif event == "triple":
        yield 1., 4, 0, on
    elif event == "walk":
        if not first:
            yield 1., bases | 1, 0, 0
        elif not second:
            yield 1., bases | 2, 0, 0
        elif not third:
            yield 1., 7, 0, 0
        else:
            yield 1., 7, 0, 1
    elif event == "double":
        runs = second + third
        if first:
            p = FIRST_SCORES_ON_DOUBLE[outs]
            yield p, 2, 0, runs + 1
            yield 1 - p, 6, 0, runs
        else:
            yield 1., 2, 0, runs
    elif event == "single":
        for p2, scored in (((SECOND_SCORES_ON_SINGLE[outs], 1), (1 - SECOND_SCORES_ON_SINGLE[outs], 0))
                           if second else ((1., 0),)):
            held = second and not scored
            runs = third + scored
            if first and not held:
                p = FIRST_TO_THIRD_ON_SINGLE[outs]
                yield p2 * p, 5, 0, runs
                yield p2 * (1 - p), 3, 0, runs
            else:
                yield p2, 1 | (first << 1) | (4 if held else 0), 0, runs
    else:
        if outs == 2:
            yield 1., bases, 1, 0
            return
        rest = 1.
        if first:
            # The runner on first and the batter are retired; others move up.
            ended = outs == 1
            yield DOUBLE_PLAY, 0 if ended else second << 2, 2, 0 if ended else third
            rest -= DOUBLE_PLAY
        for p3, home in (((THIRD_SCORES_ON_OUT, 1), (1 - THIRD_SCORES_ON_OUT, 0)) if third else ((1., 0),)):
            third_left = third and not home
            for p2, up in (((SECOND_TO_THIRD_ON_OUT, 1), (1 - SECOND_TO_THIRD_ON_OUT, 0))
                           if second and not third_left else ((1., 0),)):
                second_left = second and not up
                for p1, moved in (((FIRST_TO_SECOND_ON_OUT, 1), (1 - FIRST_TO_SECOND_ON_OUT, 0))
                                  if first and not second_left else ((1., 0),)):
                    after = ((first and not moved) | (second_left or (first and moved)) << 1
                             | (third_left or (second and up)) << 2)
                    yield rest * p3 * p2 * p1, int(after), 1, home


@lru_cache(maxsize=64)
def _run_table(rates: tuple[float, ...]) -> np.ndarray:
    """P(runs scored in the rest of the inning) for [outs][bases][runs]."""
    pa = dict(zip(EVENTS, rates))
    moves = {(o, b): [(pa[e] * p, nb, o + extra, r) for e in EVENTS if pa[e]
                      for p, nb, extra, r in _advance(e, b, o)]
             for o in range(3) for b in range(8)}
    # Outs only increase, so solve two outs first. Within one out count the
    # states feed each other through hits; iterate that contraction to rest.
    table = np.zeros((4, 8, MAX_RUNS + 1))
    table[3, :, 0] = 1.
    for outs in (2, 1, 0):
        current = np.zeros((8, MAX_RUNS + 1))
        for _ in range(70):
            following = np.zeros_like(current)
            for bases in range(8):
                for p, nb, no, runs in moves[outs, bases]:
                    source = current[nb] if no == outs else table[min(no, 3), nb]
                    if runs:
                        following[bases, runs:] += p * source[:-runs]
                        following[bases, -1] += p * source[-runs:].sum()
                    else:
                        following[bases] += p * source
            if np.abs(following - current).max() < 1e-10:
                current = following
                break
            current = following
        table[outs] = current / current.sum(axis=1, keepdims=True)
    return table


def run_distribution(situation: Situation, rates: dict[str, float] | None = None) -> np.ndarray:
    return _run_table(_side_rates(situation.bottom) if rates is None
                      else tuple(normalized(rates).values()))[situation.outs, situation.bases]


@lru_cache(maxsize=4)
def _side_rates(bottom: bool) -> tuple[float, ...]:
    return tuple(scaled(1 + HOME_EDGE if bottom else 1 - HOME_EDGE).values())


def _start(bottom: bool, ghost: bool) -> np.ndarray:
    return _run_table(_side_rates(bottom))[0, 2 if ghost else 0]


def _finish_home(diff: int, dist: np.ndarray, tie: float) -> float:
    """Home batting last with ``diff`` = home - away before these runs."""
    if diff > 0:
        return 1.
    need = -diff
    won = dist[need + 1:].sum() if need + 1 <= MAX_RUNS else 0.
    level = dist[need] if need <= MAX_RUNS else 0.
    return float(won + level * tie)


@lru_cache(maxsize=2)
def _extra_tie(ghost: bool) -> float:
    """Home win probability when an extra inning is about to start level."""
    away, home = _start(False, ghost), _start(True, ghost)
    above = np.append(np.cumsum(home[::-1])[::-1][1:], 0.)
    win, same = float((away * above).sum()), float((away * home).sum())
    return win / (1 - same)


@lru_cache(maxsize=2)
def _half_table(ghost: bool) -> dict[tuple[int, bool], np.ndarray]:
    """Home win probability at the first pitch of every half, by home lead."""
    span = range(-MAX_DIFF, MAX_DIFF + 1)
    table: dict[tuple[int, bool], np.ndarray] = {}
    tie = _extra_tie(ghost)
    # Inning 10 stands for every extra inning.
    for inning in range(10, 0, -1):
        home, away = _start(True, ghost and inning == 10), _start(False, ghost and inning == 10)
        if inning >= 9:
            table[inning, True] = np.array([_finish_home(d, home, tie) for d in span])
        else:
            later = table[inning + 1, False]
            table[inning, True] = np.array([
                sum(p * later[min(d + r, MAX_DIFF) + MAX_DIFF] for r, p in enumerate(home)) for d in span])
        later = table[inning, True]
        table[inning, False] = np.array([
            sum(p * later[max(d - r, -MAX_DIFF) + MAX_DIFF] for r, p in enumerate(away)) for d in span])
    return table


def _clip(diff: int) -> int:
    return max(-MAX_DIFF, min(MAX_DIFF, diff))


def home_win_probability(situation: Situation, rates: dict[str, float] | None = None) -> float:
    """Home team's chance of winning from here, 0-1."""
    s = situation
    diff = s.home - s.away
    if s.finished:
        return 1.
    dist = run_distribution(s, rates)
    half = _half_table(s.ghost_runner)
    if s.bottom:
        if s.inning >= 9:
            return _finish_home(diff, dist, _extra_tie(s.ghost_runner))
        later = half[s.inning + 1, False]
        return float(sum(p * later[_clip(diff + r) + MAX_DIFF] for r, p in enumerate(dist)))
    later = half[min(s.inning, 10), True]
    return float(sum(p * later[_clip(diff - r) + MAX_DIFF] for r, p in enumerate(dist)))


def batting_win_probability(situation: Situation) -> float:
    value = home_win_probability(situation)
    return value if situation.bottom else 1 - value


def after(situation: Situation, bases: int, outs_added: int, runs: int) -> Situation | float:
    """State after a play. A float is a decided game's home win probability."""
    s = situation
    away, home = s.away + (0 if s.bottom else runs), s.home + (runs if s.bottom else 0)
    if s.bottom and s.inning >= 9 and home > away:
        return 1.
    if s.outs + outs_added < 3:
        return replace(s, bases=bases, outs=s.outs + outs_added, away=away, home=home)
    if s.bottom and s.inning >= 9 and home < away:
        return 0.
    inning, bottom = (s.inning + 1, False) if s.bottom else (s.inning, True)
    if bottom and inning >= 9 and home > away:
        return 1.
    return Situation(inning, bottom, 0, 2 if s.ghost_runner and inning >= 10 else 0,
                     away, home, s.ghost_runner)


def value_after(situation: Situation, bases: int, outs_added: int, runs: int) -> float:
    """Batting team's win probability after the described result."""
    state = after(situation, bases, outs_added, runs)
    home = state if isinstance(state, float) else home_win_probability(state)
    return home if situation.bottom else 1 - home


def run_expectancy(situation: Situation, rates: dict[str, float] | None = None) -> float:
    dist = run_distribution(situation, rates)
    return float((np.arange(MAX_RUNS + 1) * dist).sum())


def score_probability(situation: Situation) -> float:
    return float(1 - run_distribution(situation)[0])


def outcomes(situation: Situation, rates: dict[str, float] | None = None) -> list[dict[str, float | str]]:
    """What each result of the next plate appearance does to the batting team.

    Only this batter uses ``rates``; everyone after is league average.
    """
    pa = dict(zip(EVENTS, _side_rates(situation.bottom))) if rates is None else normalized(rates)
    rows = []
    for event in EVENTS:
        value = runs = 0.
        for p, bases, extra, scored in _advance(event, situation.bases, situation.outs):
            value += p * value_after(situation, bases, extra, scored)
            runs += p * scored
        rows.append({"event": event, "probability": pa[event], "win": value, "runs": runs})
    return rows


def plate_appearance_value(situation: Situation, rates: dict[str, float] | None = None) -> float:
    """Batting team's win probability when this batter simply swings away."""
    return float(sum(row["probability"] * row["win"] for row in outcomes(situation, rates)))


def leverage(situation: Situation) -> float:
    """How much this plate appearance can swing the game; 1.0 is ordinary."""
    if situation.finished:
        return 0.
    pa = dict(zip(EVENTS, _side_rates(situation.bottom)))
    now = batting_win_probability(situation)
    swing = sum(pa[event] * p * abs(value_after(situation, bases, extra, runs) - now)
                for event in EVENTS for p, bases, extra, runs
                in _advance(event, situation.bases, situation.outs))
    return swing / AVERAGE_SWING


def leverage_band(value: float) -> str:
    return "Extreme" if value >= 3 else "Tense" if value >= 1.5 else "Medium" if value >= .7 else "Calm"


# ── Tactics ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True, slots=True)
class Tactic:
    """A decision with one success rate. ``break_even`` is None when no rate helps."""
    key: str
    defense: bool
    success: float | None      # deciding team's win probability if it works
    failure: float | None
    baseline: float            # same team's win probability if it does nothing
    default_rate: float
    break_even: float | None

    def value(self, rate: float) -> float:
        if self.failure is None:
            return float(self.success)
        return rate * self.success + (1 - rate) * self.failure


def _break_even(success: float, failure: float, baseline: float) -> float | None:
    if success <= failure:
        return None
    needed = (baseline - failure) / (success - failure)
    return None if needed > 1 else max(0., needed)


def tactics(situation: Situation, rates: dict[str, float] | None = None) -> list[Tactic]:
    """Legal, currently meaningful decisions and what they cost if they fail.

    The batter who is up still bats after a steal, so his rates carry over.
    """
    s = situation
    first, second, third = s.runners
    baseline = plate_appearance_value(s, rates)
    found: list[Tactic] = []

    def swing(bases: int, extra: int) -> float:
        state = after(s, bases, extra, 0)
        if isinstance(state, float):
            return state if s.bottom else 1 - state
        if state.bottom != s.bottom:  # Third out: the other side bats next.
            return 1 - batting_win_probability(state)
        return plate_appearance_value(state, rates)

    def offense(key: str, good: float, bad: float, rate: float) -> None:
        found.append(Tactic(key, False, good, bad, baseline, rate, _break_even(good, bad, baseline)))

    if first and not second:
        offense("steal_second", swing(s.bases & 4 | 2, 0), swing(s.bases & 4, 1), .78)
    if second and not third:
        offense("steal_third", swing(s.bases & 1 | 4, 0), swing(s.bases & 1, 1), .75)
    if first and second and not third:
        offense("double_steal", swing(6, 0), swing(2, 1), .74)
    if s.outs < 2 and (first or second) and not third:
        # Success trades the batter for one base; failure forces the lead runner.
        moved = (2 if first else 0) | (4 if second else 0)
        failed = 1 | (2 if first and second else 0)
        offense("sacrifice_bunt", value_after(s, moved, 1, 0), value_after(s, failed, 1, 0), .76)
    if s.outs < 2 and third:
        # A squeeze: runner scores for an out, or is tagged out at the plate.
        success = value_after(s, (2 if first else 0) | (4 if second else 0), 1, 1)
        offense("squeeze", success, value_after(s, 1 | (2 if first else 0) | (4 if second else 0), 1, 0), .62)
    if not first or (second and third):
        _, bases, extra, runs = next(_advance("walk", s.bases, s.outs))
        found.append(Tactic("intentional_walk", True, 1 - value_after(s, bases, extra, runs),
                            None, 1 - baseline, 1., None))
    return found
