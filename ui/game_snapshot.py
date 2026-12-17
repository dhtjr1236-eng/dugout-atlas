"""Read-only presentation of an existing MLB /feed/live response.

The overview and Gameday must agree even for an archived game, a postponed
fixture, a score of zero or an incomplete inning. Nothing here fetches data.
"""
from __future__ import annotations

from datetime import UTC, datetime

from config.i18n import tr
from models.game import GameDetail


# The two lines are intentionally distinct: H and R describe the offense on
# a batting line and the opponent's offense on a pitching line.
BATTING = (
    ("AB", "atBats"), ("R", "runs"), ("H", "hits"), ("RBI", "rbi"),
    ("HR", "homeRuns"), ("BB", "baseOnBalls"), ("SO", "strikeOuts"),
    ("SB", "stolenBases"),
)
PITCHING = (
    ("IP", "inningsPitched"), ("H", "hits"), ("R", "runs"), ("ER", "earnedRuns"),
    ("BB", "baseOnBalls"), ("SO", "strikeOuts"), ("HR", "homeRuns"),
    ("NP", "numberOfPitches"), ("S", "strikes"),
)


def section(data, *path: str) -> dict:
    for key in path:
        if not isinstance(data, dict):
            return {}
        data = data.get(key)
    return data if isinstance(data, dict) else {}


def value_text(value) -> str:
    # IP is already baseball notation (e.g. 5.2), not a decimal measurement.
    return str(value) if type(value) in (int, str, float) and str(value).strip() else "—"


def has_live_count(detail: GameDetail) -> bool:
    return (detail.status.casefold() in {"in progress", "live"}
            and detail.inning_state.casefold() not in {"end", "middle"})


def inning_text(detail: GameDetail) -> str:
    if not detail.inning:
        return ""
    if detail.inning_state in ("Top", "Bottom"):
        return tr(f"{detail.inning_state} {detail.inning}")
    return str(detail.inning)


def game_context(detail: GameDetail, *, include_date: bool = True) -> str:
    info = section(detail.raw, "gameData")
    when = section(info, "datetime")
    status = section(info, "status")
    entries = [when.get("officialDate") if include_date else None]
    if (detail.status in ("Scheduled", "Pre-Game", "Warmup")
            and not status.get("startTimeTBD")):
        # Do not show an unzoned first pitch as if it were local time.
        try:
            start = datetime.fromisoformat(when.get("dateTime", ""))
        except (ValueError, TypeError):
            start = None
        if start is not None and start.tzinfo is not None:
            entries = [start.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")]
    entries.extend((section(info, "venue").get("name"), "MLB Stats API"))
    return "   ·   ".join(str(item) for item in entries if item)


def box_lines(detail: GameDetail, role: str):
    """Keep player IDs, team side and batting/pitching role together.

    The lineup model normally has no batting line. Use only that player's
    single-game stats, never seasonStats or team totals. A two-way player
    can and should appear once in each table.
    """
    groups = ((detail.away_lineup, detail.home_lineup) if role == "batting"
              else (detail.away_pitchers, detail.home_pitchers))
    for side, team, group in zip(("away", "home"), (detail.away, detail.home), groups):
        players = section(detail.raw, "liveData", "boxscore", "teams", side, "players")
        seen = set()
        for player in group:
            if player.id in seen:
                continue
            seen.add(player.id)
            record = section(players, f"ID{player.id}")
            stats = (section(record, "stats", role) or section(record, "gameStats", role)
                     or player.game_stats or {})
            yield team.abbreviation or team.name, player, stats
