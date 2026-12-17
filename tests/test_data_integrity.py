"""Offline regression tests for the data paths in the Atlas 2.0 audit."""
import asyncio
from datetime import date
from types import SimpleNamespace

import numpy as np
import pytest

from models.player import PlayerProfile
from services import base_http, mlb_api
from services.bref_service import BaseballReferenceService
from services.dataframe_utils import clean_scalar, numeric
from services.fangraphs_service import FanGraphsService
from services.league_service import LeagueService
from services.player_enhancements import _fetch_mlb_split
from services.player_service import PlayerService
from services.season_race import Point, drawdown, season_axis


@pytest.mark.parametrize("index", [0, 1, 2])
def test_mlb_season_and_platoon_use_unambiguous_total_only(monkeypatch, index):
    rows = [
        {"team": {"id": 135}, "stat": {"plateAppearances": 76, "avg": ".300"}},
        {"team": {"id": 120}, "stat": {"plateAppearances": 160, "avg": ".200"}},
    ]
    total = {"numTeams": 2, "stat": {"plateAppearances": 236, "avg": ".244"}}
    payload = {"stats": [{"group": {"displayName": "hitting"}, "splits": rows}]}
    api = mlb_api.MLBApiService()

    async def get(*args, **kwargs):
        return payload

    monkeypatch.setattr(mlb_api, "async_get_json", get)
    monkeypatch.setattr(base_http, "sync_get_json", lambda *args, **kwargs: payload)

    def basic():
        return asyncio.run(api.get_player_season_stats(665742, 2022, "hitting"))

    assert basic() == {}
    rows.insert(index, total)
    assert basic() == total["stat"]
    assert _fetch_mlb_split(665742, 2022, False, "vl")[0]["AVG"] == .244
    rows.append(dict(total, season="2021"))
    assert basic() == total["stat"]
    rows.append(dict(total, stat={"avg": ".100"}))
    assert basic() == {}


@pytest.mark.parametrize("hitting,pitching", [(True, True), (True, False), (False, True)])
def test_twp_roles_are_selected_from_the_season_not_mutated_on_the_profile(hitting, pitching, monkeypatch):
    # The app can have its optional UI extensions installed by earlier Qt tests.
    monkeypatch.setattr("services.player_enhancements.get_platoon_splits", lambda *args: {})
    canonical = PlayerProfile(42, "Two Way", position="TWP")

    async def profile(pid):
        return canonical

    async def basic(pid, year, role):
        assert (pid, year) == (42, 2025)
        if role == "hitting":
            return {"plateAppearances": 400} if hitting else {}
        return {"battersFaced": 100} if pitching else {}

    svc = PlayerService.__new__(PlayerService)
    svc.mlb_api = SimpleNamespace(get_player_profile=profile, get_player_season_stats=basic)
    svc.db = SimpleNamespace(upsert_player=lambda *a: None)
    svc.fangraphs = SimpleNamespace(get_history=lambda *a: [], get_batter=lambda *a: {"fWAR": 5},
                                   get_pitcher=lambda *a: {"fWAR": 2})
    svc.statcast = SimpleNamespace(get_pitcher_metrics=lambda *a: {"xERA": 3},
                                   get_batter_metrics=lambda *a: {"EV": 90}, get_defense=lambda *a: {},
                                   get_pitch_arsenal=lambda *a: [], get_velocity_history=lambda *a: [])
    svc.bref = SimpleNamespace(get_bwar=lambda pid, year, pit, name: {"bWAR": 1 if pit else 4})
    result = asyncio.run(svc.get_bundle(42, 2025))
    assert canonical.active_role == "" and canonical.is_two_way
    assert result.profile.is_pitcher == (not hitting)
    assert (result.alternate_role is not None) == (hitting and pitching)
    if hitting:
        assert result.fangraphs["fWAR"] == 5 and result.statcast["EV"] == 90
        assert result.bref["bWAR"] == 4 and result.basic == {"plateAppearances": 400}
    if pitching:
        pit = result.alternate_role if hitting else result
        assert pit.profile.is_pitcher and pit.profile.id == 42 and pit.season == 2025
        assert pit.fangraphs["fWAR"] == 2 and pit.statcast["xERA"] == 3
        assert pit.bref["bWAR"] == 1 and pit.basic == {"battersFaced": 100}


def test_race_rebound_retains_peak_and_schedule_uses_official_day():
    points = {str(i): Point(str(i), value, "") for i, value in enumerate([5, 2, 2.1, 2])}
    assert drawdown(points, "3")
    games = [{"gameType": "R", "gameDate": "2025-07-03T02:00:00Z", "officialDate": "2025-07-02",
              "status": {"abstractGameState": "Final"}}]
    axis = season_axis({"dates": [{"games": games}]}, 2025, date(2025, 7, 3))
    assert axis.dates == ("2025-07-02",)


@pytest.mark.parametrize("bad", [True, np.bool_(False), float("inf"), np.float32("-inf"), float("nan")])
def test_non_numeric_data_does_not_become_a_stat(bad):
    assert clean_scalar(bad) is None
    assert numeric(bad) is None
    assert BaseballReferenceService._numeric(bad, integer=True) is None
    assert BaseballReferenceService._numeric("inf", integer=True) is None
    assert numeric(0) == 0


def test_missing_mlb_ids_and_wildcard_ties(monkeypatch):
    api = mlb_api.MLBApiService()
    assert api._parse_schedule_game({"gamePk": None, "teams": {"home": {"team": {"id": None}}}}).home.id == 0
    assert [p.id for p in api._extract_lineup({"battingOrder": [None, 0, "4"]})] == [4]

    async def get(*args, **kwargs):
        return {"people": [{"id": None}, {"id": 123}], "records": [
            {"teamRecords": [{"wildCardRank": value, "team": {"id": i}}
                              for i, value in [(None, "2"), (1, "-"), (2, "T-3"), (3, "1")]]}]}

    monkeypatch.setattr(mlb_api, "async_get_json", get)
    assert [row["id"] for row in asyncio.run(api.search_people("name"))] == [123]
    result = asyncio.run(LeagueService(api).wild_card(2025))
    assert [row["wild_card_rank"] for row in result] == ["1", "2", "T-3", "-"]
    assert result[1]["team_id"] == 0


def test_yearly_fangraphs_history_keeps_six_seasons(monkeypatch):
    fg = FanGraphsService(None)
    monkeypatch.setattr(fg, "get_history", lambda *a: [
        {"Season": year} for year in [None, "N/A", *range(2019, 2027)]])
    periods = fg.get_period_history(10, "Name", 2025, False, "yearly")
    assert [row["Period"] for row in periods] == [str(y) for y in range(2020, 2026)]


def test_provisional_locale_is_upgraded_even_when_spelling_unchanged(tmp_path, monkeypatch):
    from services.player_name_localization import PlayerNameLocalizer
    loc = PlayerNameLocalizer(tmp_path / "seed", tmp_path / "cache.json", tmp_path / "override")
    loc.cache = {"321": {"ko": "새 이름", "ko_source": "derived-from-mlb-japan-katakana"}}
    source = "https://www.mlb.com/ko/player/name-321"
    monkeypatch.setattr(loc, "_fetch_locale_name", lambda *args: ("새 이름", source))
    loc.ensure_official_names(321, "Name", languages=("ko",))
    assert loc.cache["321"]["ko_source"] == source
    assert loc.display_name(321, "Name", "ko") == "새 이름"
