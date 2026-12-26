"""Turn one already-loaded MLB /feed/live response into a playable timeline.

Nothing here downloads data. Pitch flight comes from the feed's own tracking
fit (release point, velocity and acceleration at y = 50 ft), so a replayed
pitch crosses the plate where it was measured. Pitches without tracking keep
their result and count but have no flight.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import atan2, cos, hypot, isfinite, radians, sin, sqrt, tan
from typing import Any

from services.game_state import (Situation, bases_from, home_win_probability, leverage, value_after)

PLATE_Y = 17 / 12           # Front edge of home plate, feet from its point.
_CALLS = {
    "ball": set("BPVI") | {"*B"}, "called": {"C", "A", "AB", "AC"},
    "swinging": {"S", "W", "Q", "M", "T", "O"}, "foul": {"F", "L", "R"},
    "play": {"X", "D", "E"}, "hit_batter": {"H"},
}
# Three families stay distinguishable for colour-blind readers; the exact type
# is always written next to the mark.
_FAMILIES = {
    "fast": {"FF", "FA", "FT", "SI", "FC"},
    "breaking": {"SL", "ST", "CU", "KC", "CS", "SV", "GY"},
    "offspeed": {"CH", "FS", "FO", "SC", "KN", "EP"},
}


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def _count(value: Any) -> int:
    number = _number(value)
    return int(number) if number is not None and number >= 0 else 0


def _pid(person: Any) -> int:
    value = _dict(person).get("id")
    return value if type(value) is int and value > 0 else 0


@dataclass(frozen=True, slots=True)
class Flight:
    """Constant-acceleration path. x: catcher's right, y: to the mound, z: up."""
    origin: tuple[float, float, float]
    velocity: tuple[float, float, float]
    acceleration: tuple[float, float, float]
    start: float        # Seconds relative to the y = 50 ft reference.
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start

    def at(self, elapsed: float) -> tuple[float, float, float]:
        t = self.start + max(0., min(self.duration, elapsed))
        return tuple(p + v * t + a * t * t / 2 for p, v, a in
                     zip(self.origin, self.velocity, self.acceleration))


def _reach(y0: float, vy: float, ay: float, target: float) -> float | None:
    """Time nearest the reference at which the ball is ``target`` ft away."""
    if abs(ay) < 1e-6:
        return (target - y0) / vy if vy else None
    root = vy * vy - 2 * ay * (y0 - target)
    return (-vy - sqrt(root)) / ay if root >= 0 else None


def pitch_flight(data: dict[str, Any]) -> Flight | None:
    c = _dict(data.get("coordinates"))
    values = [_number(c.get(key)) for key in ("x0", "y0", "z0", "vX0", "vY0", "vZ0", "aX", "aY", "aZ")]
    if any(value is None for value in values) or values[4] >= -30:
        return None
    end = _reach(values[1], values[4], values[7], PLATE_Y)
    if end is None or not .2 < end < 1.2:
        return None
    extension = _number(data.get("extension"))
    release = 60.5 - extension if extension is not None and 3 <= extension <= 9 else values[1]
    start = _reach(values[1], values[4], values[7], release)
    return Flight(tuple(values[:3]), tuple(values[3:6]), tuple(values[6:]),
                  start if start is not None and -.12 < start <= 0 else 0., end)


@dataclass(frozen=True, slots=True)
class Pitch:
    number: int
    code: str
    name: str
    family: str
    call: str           # ball / called / swinging / foul / play / hit_batter / other
    description: str
    speed: float | None
    spin: int | None
    plate_x: float | None
    plate_z: float | None
    zone_top: float
    zone_bottom: float
    balls: int          # Count before this pitch.
    strikes: int
    flight: Flight | None

    @property
    def in_zone(self) -> bool | None:
        if self.plate_x is None or self.plate_z is None:
            return None
        ball = 1.45 / 12
        return (abs(self.plate_x) <= 8.5 / 12 + ball
                and self.zone_bottom - ball <= self.plate_z <= self.zone_top + ball)


@dataclass(frozen=True, slots=True)
class BattedBall:
    exit_velocity: float | None
    launch_angle: float | None
    distance: float | None          # Provider projected distance, feet.
    trajectory: str
    x: float                        # Feet from home: right of centre is positive.
    y: float

    @property
    def spray(self) -> float:
        """Radians from dead centre; negative is left field."""
        return atan2(self.x, max(self.y, .01))

    @property
    def ground(self) -> bool:
        return "ground" in self.trajectory or (self.launch_angle is not None and self.launch_angle < 5)

    @property
    def carry(self) -> float:
        # A tracked homer's coordinate is where the ball left the drawn field;
        # the projected distance is the better end point for an airborne ball.
        located = hypot(self.x, self.y)
        return self.distance if self.distance and not self.ground else located

    @property
    def hang_time(self) -> float:
        if self.ground:
            return max(.7, self.carry / 95)
        angle = radians(max(5., min(75., self.launch_angle if self.launch_angle is not None else 28.)))
        return max(.8, min(6.5, sqrt(2 * self.carry * tan(angle) / 32.17) * 1.03))

    def at(self, progress: float) -> tuple[float, float, float]:
        """Illustrative arc through the reported angle and end point."""
        p = max(0., min(1., progress))
        travelled = self.carry * (1 - (1 - p) ** 1.35)      # Drag: fast off the bat.
        height = 0.
        if not self.ground:
            peak = 32.17 * self.hang_time ** 2 / 8
            height = 4 * peak * p * (1 - p) + 3 * (1 - p)
        return travelled * sin(self.spray), travelled * cos(self.spray), height


def _batted(data: Any) -> BattedBall | None:
    data = _dict(data)
    where = _dict(data.get("coordinates"))
    x, y = _number(where.get("coordX")), _number(where.get("coordY"))
    if x is None or y is None or not (x or y):
        return None
    # Gameday's hit chart: home plate (125.42, 198.27), about 2.5 ft per unit.
    return BattedBall(_number(data.get("launchSpeed")), _number(data.get("launchAngle")),
                      _number(data.get("totalDistance")), str(data.get("trajectory") or ""),
                      (x - 125.42) * 2.5, (198.27 - y) * 2.5)


@dataclass(frozen=True, slots=True)
class ReplayPlay:
    index: int                      # Position in this timeline.
    at_bat: int                     # The feed's own atBatIndex.
    before: Situation
    event: str
    event_type: str
    description: str
    batter_id: int
    batter: str
    pitcher_id: int
    pitcher: str
    bat_side: str
    pitch_hand: str
    pitches: tuple[Pitch, ...]
    hit: BattedBall | None
    away: int                       # Score after the play.
    home: int
    bases_after: int
    outs_after: int
    home_before: float              # Home win probability, 0-1.
    home_after: float
    leverage: float
    complete: bool

    @property
    def runs(self) -> int:
        return self.away + self.home - self.before.away - self.before.home

    @property
    def swing(self) -> float:
        """Win probability added for the batting team (negative: pitcher won)."""
        change = self.home_after - self.home_before
        return change if self.before.bottom else -change


@dataclass(frozen=True, slots=True)
class GameTimeline:
    game_pk: int
    away: str
    home: str
    plays: tuple[ReplayPlay, ...]
    final: bool

    def key_moments(self, limit: int = 8) -> tuple[int, ...]:
        """Largest swings, returned in game order so they play as a story."""
        ranked = sorted((p for p in self.plays if p.complete and abs(p.swing) >= .03),
                        key=lambda p: (-abs(p.swing), p.index))[:limit]
        return tuple(sorted(p.index for p in ranked))

    def scoring(self) -> tuple[int, ...]:
        return tuple(p.index for p in self.plays if p.runs > 0)

    @property
    def lead_changes(self) -> int:
        leader = changes = 0
        for play in self.plays:
            now = (play.home > play.away) - (play.home < play.away)
            if now and leader and now != leader:
                changes += 1
            leader = now or leader
        return changes

    @property
    def comeback(self) -> float:
        """The eventual winner's lowest win probability; 0 when unfinished."""
        if not self.final or not self.plays:
            return 0.
        home_won = self.plays[-1].home > self.plays[-1].away
        return min((p.home_after if home_won else 1 - p.home_after) for p in self.plays)


def _pitch(event: dict[str, Any], number: int, balls: int, strikes: int) -> Pitch:
    details, data = _dict(event.get("details")), _dict(event.get("pitchData"))
    kind = _dict(details.get("type"))
    code = str(kind.get("code") or "")
    call_code = str(_dict(details.get("call")).get("code") or details.get("code") or "")
    call = next((name for name, codes in _CALLS.items() if call_code in codes), "other")
    where = _dict(data.get("coordinates"))
    top, bottom = _number(data.get("strikeZoneTop")), _number(data.get("strikeZoneBottom"))
    if top is None or bottom is None or not 0 < bottom < top < 6:
        top, bottom = 3.4, 1.6
    spin = _number(_dict(data.get("breaks")).get("spinRate"))
    return Pitch(number, code, str(kind.get("description") or ""),
                 next((name for name, codes in _FAMILIES.items() if code in codes), "other"),
                 call, str(details.get("description") or ""), _number(data.get("startSpeed")),
                 round(spin) if spin else None, _number(where.get("pX")), _number(where.get("pZ")),
                 top, bottom, min(balls, 3), min(strikes, 2), pitch_flight(data))


def build_timeline(raw: Any) -> GameTimeline | None:
    """Return a timeline, or None when the feed has no plays to replay."""
    raw = _dict(raw)
    info, live = _dict(raw.get("gameData")), _dict(raw.get("liveData"))
    game = _dict(info.get("game"))
    plays = _dict(live.get("plays")).get("allPlays")
    if not isinstance(plays, list) or not plays:
        return None
    season = _count(game.get("season")) or _count(str(_dict(info.get("datetime")).get("officialDate") or "")[:4])
    ghost = season >= 2020 and str(game.get("type") or "R") == "R"
    final = _dict(info.get("status")).get("abstractGameState") == "Final"
    teams = _dict(info.get("teams"))

    def label(side: str) -> str:
        team = _dict(teams.get(side))
        return str(team.get("abbreviation") or team.get("name") or side.title())

    rows: list[ReplayPlay] = []
    away = home = outs = bases = 0
    half: tuple[int, bool] | None = None
    usable = [p for p in plays if isinstance(p, dict)]
    for position, play in enumerate(usable):
        about, result, matchup = (_dict(play.get(key)) for key in ("about", "result", "matchup"))
        inning = _count(about.get("inning"))
        if not inning:
            continue
        bottom = str(about.get("halfInning") or "").lower() == "bottom"
        if (inning, bottom) != half:
            half, outs = (inning, bottom), 0
            bases = 2 if ghost and inning >= 10 else 0
        if outs > 2:        # A malformed feed must not invent a fourth out.
            continue
        before = Situation(inning, bottom, outs, bases, away, home, ghost)
        complete = bool(about.get("isComplete")) and bool(result.get("eventType") or result.get("event"))
        new_away = max(away, _count(result.get("awayScore"))) if complete else away
        new_home = max(home, _count(result.get("homeScore"))) if complete else home
        new_outs = max(outs, min(3, _count(_dict(play.get("count")).get("outs")))) if complete else outs
        new_bases = bases_from(*(matchup.get(f"postOn{base}") for base in ("First", "Second", "Third"))) if complete else bases
        start = home_win_probability(before)
        if not complete:
            end = start
        elif final and position == len(usable) - 1 and new_home != new_away:
            end = float(new_home > new_away)
        else:
            value = value_after(before, new_bases, new_outs - outs,
                                (new_home - home) if bottom else (new_away - away))
            end = value if bottom else 1 - value

        pitches, batted, balls, strikes = [], None, 0, 0
        for event in play.get("playEvents") or ():
            if not isinstance(event, dict):
                continue
            if event.get("isPitch"):
                pitches.append(_pitch(event, len(pitches) + 1, balls, strikes))
                batted = _batted(event.get("hitData")) or batted
            count = _dict(event.get("count"))
            if count:
                balls, strikes = _count(count.get("balls")), _count(count.get("strikes"))
        batter, pitcher = _dict(matchup.get("batter")), _dict(matchup.get("pitcher"))
        rows.append(ReplayPlay(
            len(rows), _count(about.get("atBatIndex", position)), before,
            str(result.get("event") or ""), str(result.get("eventType") or ""),
            str(result.get("description") or ""), _pid(batter), str(batter.get("fullName") or "—"),
            _pid(pitcher), str(pitcher.get("fullName") or "—"),
            str(_dict(matchup.get("batSide")).get("code") or ""),
            str(_dict(matchup.get("pitchHand")).get("code") or ""),
            tuple(pitches), batted, new_away, new_home, new_bases, new_outs,
            start, end, leverage(before), complete))
        away, home, outs, bases = new_away, new_home, new_outs, new_bases
    if not rows:
        return None
    return GameTimeline(_count(game.get("pk") or raw.get("gamePk")), label("away"), label("home"),
                        tuple(rows), final)


def live_situation(game: Any) -> Situation | None:
    """Situation of a schedule row in progress; None when it is not being played."""
    if game.status != "Live" or not game.inning or None in (game.away.score, game.home.score):
        return None
    state = str(game.inning_state or "").casefold()
    if state not in ("top", "bottom", "middle", "end") or "delay" in str(game.detailed_status).casefold():
        return None
    ghost = game.game_type == "R" and str(game.game_date)[:4] >= "2020"
    inning, bottom, outs, bases = game.inning, state in ("bottom", "middle"), game.outs or 0, game.bases or 0
    if state in ("middle", "end") or outs > 2:      # Between halves: the next one is due.
        if state == "end" or (state == "bottom" and outs > 2):
            inning, bottom = inning + 1, False
        elif state == "top":
            bottom = True
        outs, bases = 0, 2 if ghost and inning > 9 else 0
    return Situation(inning, bottom, outs, bases, max(0, game.away.score), max(0, game.home.score), ghost)
