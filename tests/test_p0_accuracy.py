"""Offline P0 fixtures. No live data, user database or account settings."""
import asyncio
from types import SimpleNamespace

import pandas as pd
import pytest
from PyQt6.QtWidgets import QApplication, QGroupBox, QLabel

from database.sqlite_manager import SQLiteManager
from models.player import PlayerBundle, PlayerProfile
from services.bref_service import BaseballReferenceService
from services.compare_league_context import _series, percentile
from services.fangraphs_service import FanGraphsService
from services.live_scoring import extract_scoring_plays
from services.mlb_api import MLBApiService
from services.player_enhancements import _extract_metrics
from services.player_service import PlayerService
from services.running_metrics import get_baserunning
from services.statcast_service import StatcastService
from ui.compare_view import CompareView
from ui.league_view import LeagueView


@pytest.fixture
def db(tmp_path):
    return SQLiteManager(tmp_path / "p0.sqlite")


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_da01_id_conflicts_never_written(db, monkeypatch):
    fg = FanGraphsService(db)
    frame = pd.DataFrame([dict(xMLBAMID=222, Name="José", playerid=55, WAR=4.7)])
    monkeypatch.setattr(fg, "_season_frame", lambda *_: frame)
    monkeypatch.setattr(fg, "_fangraphs_id", lambda _: None)
    assert not fg.get_batter(111, "Jose", 2025)
    assert not fg._fg_id_cache
    with db.connection() as c:
        assert not c.execute("SELECT * FROM player_stats").fetchall()
    monkeypatch.setattr(fg, "_fangraphs_id", lambda _: 55)
    assert fg._filter_player_rows(frame, 111, "José").empty
    frame["xMLBAMID"] = 111
    fg._fg_id_cache[111] = 77
    assert fg._find_player_row(frame, 111, "José") is None
    fg._fg_id_cache.clear()
    assert fg._find_player_row(frame, 111, "호세")["WAR"] == 4.7
    assert fg._find_player_row(pd.DataFrame([{"Name": "José"}]*2), 111, "Jose") is None


def test_da01_bref_rejects_foreign_mlbam_and_name_only(db, monkeypatch):
    br = BaseballReferenceService(db)
    monkeypatch.setattr(br, "_bbref_id", lambda _: "same01")
    frame = pd.DataFrame([dict(mlb_ID=222, player_ID="same01", name_common="José", year_ID=2025)])
    assert br._match_daily_rows(frame, 111, 2025, "Jose").empty
    assert br._match_daily_rows(frame.drop(columns=["mlb_ID", "player_ID"]), 111, 2025, "Jose").empty


@pytest.mark.parametrize("pitcher", [True, False])
@pytest.mark.parametrize("total", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
def test_da02_trades(db, monkeypatch, pitcher, total, reverse):
    rows = [("A", 1, 110), ("B", 2, 130), ("B", 2, 130)]
    if total:
        rows = [("2TM", 3, 120)] * 2 + rows
    if reverse:
        rows.reverse()
    frame = pd.DataFrame([{"Team": t, "WAR": w, "wRC+": r, "OPS_plus": r, "ERA_plus": r,
                           "xMLBAMID": 111, "mlb_ID": 111, "year_ID": 2025, "Season": 2025}
                          for t, w, r in rows])
    fg = FanGraphsService(db)
    monkeypatch.setattr(fg, "_fetch_api", lambda *_: frame)
    season = (fg.get_pitcher if pitcher else fg.get_batter)(111, "A", 2025)
    history = fg.get_history(111, "A", 2025, 2025, pitcher)
    assert history[0]["WAR"] == season["fWAR"] == 3
    if not pitcher:
        assert history[0]["wRC+"] == season["wRC+"] == (120 if total else None)
    br = BaseballReferenceService(db)
    br._daily_source[pitcher] = {"local_file": "fixture"}
    monkeypatch.setattr(br, "_war_frame", lambda *_: frame)
    result = br.get_bwar(111, 2025, pitcher)
    assert result["bWAR"] == 3
    assert result["ERA+" if pitcher else "OPS+"] == (120 if total else None)


def test_da02_stints_and_conflict(db, monkeypatch):
    fg = FanGraphsService(db)
    frame = pd.DataFrame(dict(xMLBAMID=[111]*3, Team=["A", "B", "C"], WAR=[0, -2, 1], Season=2025))
    monkeypatch.setattr(fg, "_fetch_api", lambda *_: frame)
    assert fg.get_history(111, "A", 2025, 2025, False)[0]["WAR"] == -1
    frame["Team"] = ["TOT", "3TM", "C"]
    assert fg._find_player_row(frame, 111, "A") is None


def test_da03_aliases_and_finite_ties():
    for row in ({"wRC": 50, "wRC+": 100}, {"wRC+": 100, "wRC": 50}, {"wRC_plus": 100}):
        assert _series(pd.DataFrame([row]), ("wRC+", "wRC_plus")) == [100]
        assert _extract_metrics(row)["wRC+"] == 100
    for row in ({"wRC": 50}, {"wRC+": 50, "wRC_plus": 100}):
        assert _extract_metrics(row)["wRC+"] is None
        assert _series(pd.DataFrame([row]), ("wRC+", "wRC_plus")) == []
    assert percentile(0, [0, 0, 1, float("inf"), float("nan")]) == pytest.approx(200/3)
    assert percentile(float("nan"), [1]) is None


def pitches():
    return pd.DataFrame(dict(pitcher=[111]*5+[222, 111], game_type=["R", "R", "P", "S", None, "R", "R"],
                             game_date=["2025-06-11"]*6+["2024-06-11"], pitch_type="FF",
                             release_speed=[90, 90, 100, 105, 105, 105, 105], release_spin_rate=2400,
                             delta_run_exp=0, launch_speed=94, launch_angle=12, stand="R",
                             description=["foul"]+["swinging_strike"]*6))


def test_da08_same_regular_sample_all_views(db, monkeypatch):
    players = PlayerService(db, None)
    sc = players.statcast
    monkeypatch.setattr(sc, "_pybaseball", lambda: SimpleNamespace(statcast_pitcher=lambda *_: pitches()))
    monkeypatch.setattr(sc, "_savant_csv", lambda *a, **kw: pd.DataFrame())
    for period in ("yearly", "monthly", "daily"):
        data = players.get_pitcher_statcast_period(111, 2025, period)
        row, = data["pitch_table"]
        assert (row["Avg Velocity"], row["Whiff %"]) == (90, 50)
        assert (row["Pitches"], row["Swings"], data["statcast"]["Swings"]) == (2, 2, 2)
        assert data["velocity_history"][0]["Pitches"] == 2
    assert players.get_pitch_analysis(111, 2025)["total"] == 2
    assert players.get_pitch_change(111, 2025, "2025-06-01", "daily")["total"] == 2


def test_da08_unknown_type_is_not_regular(db, monkeypatch):
    sc = StatcastService(db)
    frame = pitches().drop(columns="game_type")
    monkeypatch.setattr(sc, "_pybaseball", lambda: SimpleNamespace(statcast_pitcher=lambda *_: frame))
    assert not sc.get_pitch_arsenal(111, 2025)


@pytest.mark.parametrize("role", ["batter", "pitcher"])
@pytest.mark.parametrize("mode", ["empty", "failed", "partial", "wrong", "complete"])
def test_da09_only_official_expected_stats(db, monkeypatch, role, mode):
    sc = StatcastService(db)
    frame = pitches().iloc[:5].copy()
    frame["game_type"] = "R"
    frame["batter"] = 111
    frame["events"] = ["single", "strikeout", "walk", "hit_by_pitch", "sac_fly"]
    for metric in ("ba", "slg", "woba"):
        frame[f"estimated_{metric}_using_speedangle"] = [.8, None, None, None, None]
    monkeypatch.setattr(sc, "_pybaseball", lambda: SimpleNamespace(
        statcast_pitcher=lambda *_: frame, statcast_batter=lambda *_: frame))

    def csv(url, params, fallback):
        if "expected_statistics" not in url or mode == "empty":
            return pd.DataFrame()
        if mode == "failed":
            raise TimeoutError()
        row = dict(player_id=111, year=2025, type=role, est_ba=0)
        if mode == "wrong":
            row.update(year=2024, type="pitcher" if role == "batter" else "batter")
        if mode == "complete":
            row.update(est_slg=.5, est_woba=.4)
        return pd.DataFrame([row])

    monkeypatch.setattr(sc, "_savant_csv", csv)
    stats = getattr(sc, f"get_{role}_metrics")(111, 2025)
    assert stats.get("xBA") == (0 if mode in {"partial", "complete"} else None)
    assert stats.get("xSLG") == (.5 if mode == "complete" else None)
    assert stats.get("xwOBA") == (.4 if mode == "complete" else None)


def test_da10_rates_and_missing():
    b = PlayerBundle(PlayerProfile(1, "A", position="P"), basic={"battersFaced": 100},
                     fangraphs={"K%": 25, "BB%": 8})
    assert [CompareView._metric_value(b, k) for k in ("K%", "BB%")] == [25, 8]
    b.basic["strikeOuts"] = 0
    assert CompareView._metric_value(b, "K%") == 0
    for val in (None, "", float("inf"), "nan"):
        assert CompareView._num(val) is None
        assert CompareView._format_metric("OAA", val) == "—"


def test_da10_ties_and_uneven_samples(app):
    view = CompareView()
    for slot, name in enumerate(["A", "B"]):
        view._bundles[slot] = PlayerBundle(PlayerProfile(slot+1, name), fangraphs={"fWAR": -1})
    for slots in ([0, 1], [1, 0]):
        view._render_insights(slots)
        card = view.insights.itemAt(view.insights.count()-2).widget()
        assert isinstance(card, QGroupBox)
        assert not card.findChildren(QLabel, "insightWinner")
        assert sum("#1" in label.text() for label in card.findChildren(QLabel)) == 2
    view._bundles[1].fangraphs["OPS"] = .9
    view._render_insights([0, 1])
    assert not view.insights.itemAt(view.insights.count()-2).widget().findChildren(QLabel, "insightWinner")
    view.close()


def test_da15_standings(app, monkeypatch):
    async def response(*args, **kwargs):
        return {"records": [{"teamRecords": [dict(wins=0, gamesBack="6.0", wildCardRank=str(i+1),
                                              **({"wildCardGamesBack": gb} if gb is not None else {}))
                                              for i, gb in enumerate(["-", 0, "-0.5", "0.5", None])]}]}
    monkeypatch.setattr("services.mlb_api.async_get_json", response)
    rows = asyncio.run(MLBApiService().get_standings(2025))
    view = LeagueView()
    view.set_standings(rows)
    assert [view.wildcard_table.item(i, 4).text() for i in range(5)] == ["-", "0", "-0.5", "0.5", "—"]
    assert view.standings_table.item(0, 4).text() == "6.0"
    for table in (view.standings_table, view.wildcard_table):
        assert table.item(0, 1).text() == "0"
        assert table.item(0, 2).text() == "—"
    view.close()


def test_da15_no_guessed_or_reversed_scorer():
    runners = [dict(movement=dict(end="score"), details=dict(runner=dict(fullName=n))) for n in "AB"]
    play = dict(result=dict(eventType="single", rbi=1), matchup=dict(batter=dict(fullName="C")))
    plays = [play, dict(play, runners=runners), dict(play, result=dict(eventType="home_run", rbi=1)),
             dict(play, about={"isScoringPlay": False}, runners=runners)]
    rows = extract_scoring_plays(SimpleNamespace(raw={"liveData": {"plays": {"allPlays": plays}}}))
    assert [r["scorers"] for r in rows] == ["—", "A, B", "C"]


def test_da16_explicit_units():
    pct = StatcastService._percent_points
    assert pct("0.7%") == pytest.approx(.7)
    assert pct(.007, unit="fraction") == pytest.approx(.7)
    assert pct(1) == 1 and pct(0) == 0 and pct(1, unit="fraction") == 100
    assert FanGraphsService._pct(.007) == pytest.approx(.7)
    for invalid in (-1, 101, "nan", "inf", None):
        assert pct(invalid) is None
    assert FanGraphsService._pct(2) is None


@pytest.mark.parametrize("sb,cs,expected", [(9,None,None), (9,0,100), (0,0,None), (0,1,0),
                                             (-1,2,None), (1.5,2,None), (1,float("inf"),None)])
def test_da16_attempts(db, monkeypatch, sb, cs, expected):
    fg = FanGraphsService(db)
    monkeypatch.setattr(fg, "_season_frame", lambda *_: pd.DataFrame([dict(xMLBAMID=111, SB=sb, CS=cs)]))
    assert get_baserunning(fg, 111, "A", 2025)["SB Success %"] == expected


def test_da10_lower_is_better_permutations():
    a, b, c = [PlayerBundle(PlayerProfile(i, str(i), position="P"),
                            basic={"era": era}, fangraphs={"BB%": bb})
               for i, (era, bb) in enumerate([(2., 5), (2., 5), (3., 7)])]
    metrics = (("ERA", False), ("BB%", False))
    for order in ([a, b, c], [b, c, a], [c, a, b]):
        scores, sample, uneven = CompareView._category_scores(order, metrics)
        assert scores == [1 if x is c else 2.5 for x in order]
        assert sample == 2 and not uneven
