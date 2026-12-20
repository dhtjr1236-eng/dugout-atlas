"""Regular-season team-only player lines. Never present a traded player's MLB total as team WAR."""
from __future__ import annotations

import asyncio
from functools import lru_cache
from pathlib import Path

import pandas as pd

from services.base_http import async_get_json
from services.mlb_api import _id
from services.stat_rules import finite

# B-Ref codes are not MLB API abbreviations. Relocation/name changes by year:
# historical franchises before 1998 deliberately use MLB stats without a guessed B-Ref alias.
_CODES = {108:"LAA",109:"ARI",110:"BAL",111:"BOS",112:"CHC",113:"CIN",114:"CLE",115:"COL",
          116:"DET",117:"HOU",118:"KCR",119:"LAD",120:"WSN",121:"NYM",133:"ATH",134:"PIT",
          135:"SDP",136:"SEA",137:"SFG",138:"STL",139:"TBR",140:"TEX",141:"TOR",142:"MIN",
          143:"PHI",144:"ATL",145:"CHW",146:"MIA",147:"NYY",158:"MIL"}
# FanGraphs franchise IDs, confirmed against its own regular-season team leaderboard.
# Before the 1998 MLB alignment we cannot safely assume this mapping.
_FG_IDS = {108:1,109:15,110:2,111:3,112:17,113:18,114:5,115:19,116:6,
           117:21,118:7,119:22,120:24,121:25,133:10,134:27,135:29,136:11,
           137:30,138:28,139:12,140:13,141:14,142:8,143:26,144:16,145:4,
           146:20,147:9,158:23}
FIELDS = {
    "hitting": {"PA":"plateAppearances","HR":"homeRuns","OPS":"ops","AVG":"avg","OBP":"obp","SLG":"slg","RBI":"rbi","SB":"stolenBases"},
    "pitching": {"IP":"inningsPitched","ERA":"era","WHIP":"whip","K":"strikeOuts","BB":"baseOnBalls","G":"gamesPlayed","GS":"gamesStarted","SV":"saves"},
}

def bref_code(team_id, year):
    if year < 1998:
        return None
    if team_id == 108 and year < 2005: return "ANA"
    if team_id == 120 and year < 2005: return "MON"
    if team_id == 133 and year < 2025: return "OAK"
    if team_id == 146 and year < 2012: return "FLA"
    if team_id == 139 and year < 2008: return "TBD"
    return _CODES.get(team_id)

def _mlb_lines(payload, team_id, year, role):
    lines = {}
    duplicate = set()
    if not isinstance(payload, dict) or not isinstance(payload.get("stats"), list):
        raise ValueError("Invalid MLB Stats response")
    for group in payload["stats"]:
        if group.get("group", {}).get("displayName") != role:
            continue
        if len(group.get("splits", [])) < int(group.get("totalSplits") or 0):
            raise ValueError("Incomplete team statistics")
        for line in group.get("splits", []):
            if (_id(line.get("team", {}).get("id")) != team_id or _id(line.get("season")) != year
                    or line.get("gameType", "R") != "R" or (_id(line.get("numTeams")) or 1) > 1):
                continue
            person, stat = line.get("player", {}), line.get("stat", {})
            pid = _id(person.get("id"))
            if not pid: continue
            if pid in lines: duplicate.add(pid); continue
            values = {k: (stat.get(v) if finite(stat.get(v)) is not None else None) for k,v in FIELDS[role].items()}
            if role == "hitting":
                if not finite(stat.get("atBats")):
                    values["AVG"] = values["SLG"] = values["OPS"] = None
                if not finite(values["PA"]): values["OBP"] = None
            elif not finite(values["IP"]):
                values["ERA"] = values["WHIP"] = None
            lines[pid] = {"id":pid,"name":person.get("fullName") or str(pid),**values}
    for pid in duplicate: lines.pop(pid)
    return lines

@lru_cache(maxsize=6)
def _season_snapshot(path, mtime_ns, size, year):
    wanted = {"year_id","team_id","mlb_id","name_common","war","pa","ipouts","stint_id"}
    frame = pd.read_csv(path, usecols=lambda key: key.lower() in wanted, low_memory=False)
    frame.columns = frame.columns.str.lower()
    required = {"year_id","team_id","mlb_id","name_common","war"}
    if not required.issubset(frame.columns): raise ValueError("Invalid WAR snapshot")
    return frame[pd.to_numeric(frame["year_id"],errors="coerce").eq(year)].copy()

def _local(store, team_id, year, role):
    path = Path(store.dataset_path(role == "pitching"))
    code = bref_code(team_id, year)
    if not code or not path.is_file(): return {}, ""
    info = path.stat()
    frame = _season_snapshot(str(path),info.st_mtime_ns,info.st_size,year)
    team = frame[frame.team_id.eq(code)].drop_duplicates()
    data = {}
    duplicates = set()
    for row in team.to_dict("records"):
        numeric = finite(row.get("mlb_id"))
        if not numeric or numeric <= 0 or not numeric.is_integer(): continue
        pid = int(numeric)
        volume = finite(row.get("pa" if role == "hitting" else "ipouts"))
        if role == "hitting" and volume == 0: continue
        if pid in data: duplicates.add(pid); continue
        data[pid] = {"id":pid,"name":str(row["name_common"]),"bWAR":finite(row["war"])}
        if volume is not None and volume.is_integer() and volume >= 0:
            n = int(volume)
            if role == "hitting": data[pid]["PA"] = n
            else: data[pid]["IP"] = f"{n//3}.{n%3}"
    # Two stints for the same team: do not invent their combined WAR.
    for pid in duplicates:
        for field in ("bWAR","PA","IP"): data[pid].pop(field, None)
        data[pid]["bWAR"] = None
    return data, store.snapshot_info(role=="pitching").get("data_date") or ""

async def team_fangraphs_war(fangraphs, team_id, year):
    fg_id = _FG_IDS.get(team_id) if year >= 1998 else None
    async def group(role):
        if not fg_id:
            return {"status": "unavailable", "rows": {}, "as_of": ""}
        try:
            return {"status": "ok", **await asyncio.to_thread(
                fangraphs.get_team_stint_war, fg_id, year, role == "pitching")}
        except Exception:
            return {"status": "error", "rows": {}, "as_of": ""}
    hits, arms = await asyncio.gather(*(group(role) for role in FIELDS))
    return {"hitting": hits, "pitching": arms}

async def official_team_lines(mlb, team_id, year, role):
    params = {"stats":"season","group":role,"season":year,"teamId":team_id,"sportIds":1,
              "gameType":"R","playerPool":"All","limit":1000}
    payload = await async_get_json(f"{mlb.base}/v1/stats", params=params)
    return _mlb_lines(payload, team_id, year, role)

async def team_player_board(mlb, store, team_id, year):
    async def group(role):
        results = await asyncio.gather(official_team_lines(mlb,team_id,year,role),asyncio.to_thread(_local,store,team_id,year,role),
                                       return_exceptions=True)
        mlb_ok = not isinstance(results[0],Exception)
        live = results[0] if mlb_ok else {}
        local, asof = results[1] if not isinstance(results[1],Exception) else ({}, "")
        # MLB is authoritative for season participation. If offline use the partial
        # local snapshot explicitly rather than showing it as a full/updated roster.
        rows = [dict(local.get(k,{}),**v) for k,v in live.items()] if mlb_ok else list(local.values())
        return {"rows":rows,"mlb_ok":mlb_ok,"has_war":bool(local),"as_of":asof}
    hits, arms = await asyncio.gather(*(group(k) for k in FIELDS))
    return {"hitting":hits,"pitching":arms}
