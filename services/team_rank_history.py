"""Replay strict order reversals in team-only regular-season counting stats."""
from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from datetime import date, datetime
from itertools import combinations

from services import provider_cache
from services.base_http import async_get_json
from services.mlb_api import _id
from services.stat_rules import finite
from services.team_player_leaders import official_team_lines

METRICS = {"hitting": ("HR", "homeRuns"), "pitching": ("K", "strikeOuts")}
_BATCH_SIZE = 8


def _count(value):
    number = finite(value)
    if number is None or number < 0 or not number.is_integer():
        raise ValueError("Missing counting stat")
    return int(number)


def _games(payload, team_id, season):
    if not isinstance(payload.get("dates"), list):
        raise ValueError("Invalid MLB schedule")
    raw = [game for day in payload["dates"] for game in day["games"]]
    if _count(payload.get("totalGames")) != len(raw):
        raise ValueError("Incomplete MLB schedule")
    games = {}
    for game in raw:
        if game.get("gameType") != "R" or _id(game.get("season")) != season:
            continue
        state = game.get("status", {})
        if state.get("abstractGameState") != "Final" or state.get("codedGameState") not in {"F", "O"}:
            continue
        pk = _id(game.get("gamePk"))
        home, away = (game["teams"][side]["team"] for side in ("home", "away"))
        if not pk or team_id not in {_id(home.get("id")), _id(away.get("id"))}:
            raise ValueError("Unexpected MLB game scope")
        opponent = (away if _id(home.get("id")) == team_id else home).get("name", "")
        day = date.fromisoformat(game["officialDate"])
        start = datetime.fromisoformat(game["gameDate"])
        item = {"pk": pk, "day": day.isoformat(), "start": start,
                "number": _count(game.get("gameNumber")), "opponent": opponent,
                "double": game.get("doubleHeader") in {"Y", "S"}}
        if pk in games and games[pk] != item:
            raise ValueError("Conflicting MLB schedule")
        games[pk] = item
    # Use official game date, ordering both halves of a doubleheader by MLB game
    # number even when scheduled timestamps were equal/stale. Resumptions count
    # on their original MLB official date, not the finishing date.
    by_day = defaultdict(list)
    for game in games.values():
        by_day[game["day"]].append(game)
    ordered = []
    for day in sorted(by_day):
        items = by_day[day]
        if len(items) == 2 and all(g["double"] for g in items) and {g["number"] for g in items} == {1, 2}:
            ordered.extend(sorted(items, key=lambda g: g["number"]))
        else:
            ordered.extend(sorted(items, key=lambda g: (g["start"], g["number"], g["pk"])))
    return ordered


def _game_lines(payload, ids, team, season, role, stats_key, final_games):
    people = payload.get("people")
    if not isinstance(people, list):
        raise ValueError("Invalid MLB game logs")
    if Counter(_id(p.get("id")) for p in people) != Counter(ids):
        raise ValueError("Incomplete MLB game logs")
    entries = {}
    for person in people:
        pid = _id(person["id"])
        for grp in person.get("stats", []):
            if (grp["group"]["displayName"] != role or grp["type"]["displayName"] != "gameLog"):
                continue
            for row in grp["splits"]:
                if (_id(row.get("season")) != season or row.get("gameType") != "R"
                        or _id(row["team"].get("id")) != team):
                    continue
                if _id(row["player"].get("id")) != pid:
                    raise ValueError("MLBAM game log mismatch")
                game_pk = _id(row["game"].get("gamePk"))
                if (game_pk, pid) in entries or not game_pk:
                    raise ValueError("Duplicate or missing MLB game log identifier")
                value = _count(row["stat"].get(stats_key))
                if game_pk in final_games:
                    entries[game_pk, pid] = value
    return entries


def _ranks(totals):
    hist = Counter(totals.values())
    ranks = {}
    better = 0
    for n, size in sorted(hist.items(), reverse=True):
        ranks[n] = better + 1
        better += size
    return {pid: ranks[n] for pid, n in totals.items()}


def _replay(games, players, increments):
    totals = dict.fromkeys(players, 0)
    last_strict = {}
    rows = []
    pairs = list(combinations(players, 2))
    for game in games:
        changes = increments.get(game["pk"], {})
        if not any(changes.values()):
            continue
        before = totals.copy()
        for pid, count in changes.items():
            totals[pid] += count
        overtaken = defaultdict(list)
        for a, b in pairs:
            ahead = (totals[a] > totals[b]) - (totals[a] < totals[b])
            if not ahead:
                # A tie does not give either player an artificial lead. Carry
                # the previous strict order to recognize behind -> tie -> ahead.
                continue
            if last_strict.get((a, b)) == -ahead:
                who, whom = (a, b) if ahead == 1 else (b, a)
                overtaken[who].append(whom)
            last_strict[a, b] = ahead
        if not overtaken:
            continue
        old_rank, new_rank = _ranks(before), _ranks(totals)
        for who, whom in sorted(overtaken.items(), key=lambda item: (new_rank[item[0]], item[0])):
            rows.append({"pk": game["pk"], "day": game["day"], "number": game["number"],
                         "double": game["double"], "opponent": game["opponent"],
                         "id": who, "before": before[who], "after": totals[who],
                         "from_rank": old_rank[who], "to_rank": new_rank[who], "passed": whom})
    return rows


def _team_total(payload, team, season, role, stats_key):
    scoped = [row["stat"].get(stats_key) for group in payload["stats"]
              if group["group"]["displayName"] == role and group["type"]["displayName"] == "season"
              for row in group["splits"]
              if _id(row["team"].get("id")) == team and _id(row.get("season")) == season]
    if len(scoped) != 1:
        raise ValueError("MLB team total unavailable")
    return _count(scoped[0])


async def _fetch(mlb, team, season, role):
    metric, stats_key = METRICS[role]
    schedule, players, totals = await asyncio.gather(
        async_get_json(f"{mlb.base}/v1/schedule",
                       params={"teamId": team, "sportId": 1, "season": season, "gameTypes": "R"}),
        official_team_lines(mlb, team, season, role),
        async_get_json(f"{mlb.base}/v1/teams/{team}/stats",
                       params={"stats":"season","group":role,"season":season,"gameType":"R"}))
    games = _games(schedule, team, season)
    if not games:
        return {"status": "empty", "rows": [], "games": 0}
    if not players:
        raise ValueError("MLB team season lines unavailable")
    expected = {pid: _count(row.get(metric)) for pid, row in players.items()}
    if sum(expected.values()) != _team_total(totals, team, season, role, stats_key):
        raise ValueError("Individual leaders do not match MLB team total")
    game_ids = {game["pk"] for game in games}
    # Counts cannot decrease. A season-total zero cannot pass/be passed from a
    # strict prior lead, so do not request logs for those people.
    ids = [pid for pid, total in expected.items() if total]
    blocks = [ids[i:i + _BATCH_SIZE] for i in range(0, len(ids), _BATCH_SIZE)]
    limit = asyncio.Semaphore(4)

    async def block(pids):
        async with limit:
            data = await async_get_json(f"{mlb.base}/v1/people", params={
                "personIds": ",".join(map(str, pids)),
                "hydrate": f"stats(group=[{role}],type=[gameLog],season={season},gameType=R)",
            }, timeout=12, retries=1)
        return _game_lines(data, pids, team, season, role, stats_key, game_ids)

    parts = await asyncio.gather(*(block(part) for part in blocks), return_exceptions=True)
    by_game = defaultdict(dict)
    found = Counter()
    for part in parts:
        if isinstance(part, Exception):
            raise part
        for (pk, pid), value in part.items():
            found[pid] += value
            if value:
                by_game[pk][pid] = value
    if any(expected[pid] != found[pid] for pid in ids):
        raise ValueError("Game logs do not match official season totals")
    names = {pid: person["name"] for pid, person in players.items()}
    return {"status": "ok", "rows": _replay(games, players, by_game),
            "games": len(games), "names": names}


async def team_rank_history(mlb, team, season, role):
    # Only historical analysis is cached; the normal Gameday feed stays live.
    # provider_cache shares work and honors the app's MLB refresh epoch.
    ttl = 120 if season >= date.today().year else 86400
    def fetch():
        return asyncio.run(_fetch(mlb, team, season, role))
    try:
        return await asyncio.to_thread(provider_cache.request, mlb, "MLB",
                                       ("team-rank-history", team, season, role), ttl, fetch, limit=12)
    except Exception:
        return {"status": "unavailable", "rows": [], "games": 0}
