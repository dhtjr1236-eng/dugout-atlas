from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock
from time import sleep
from types import SimpleNamespace
import sqlite3

import pandas as pd
import pytest

from database.sqlite_manager import SQLiteManager
from models.player import PlayerBundle, PlayerProfile
from services import compare_league_context as league, settings_service
from services.advanced_compare_service import AdvancedCompareService, EXPECTED_URL
from services.bref_service import BaseballReferenceService
from services.fangraphs_service import FanGraphsService
from services.player_service import PlayerService
from services.running_metrics import get_baserunning
from services.statcast_service import StatcastService


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_service, "CACHE_DIR", tmp_path / "fake-cache")
    return SQLiteManager(tmp_path / "cache.sqlite")


def pitch(speed):
    return pd.DataFrame([dict(pitcher=111, game_date="2025-04-01", game_type="R", pitch_type="FF",
                              release_speed=speed, release_spin_rate=2400, delta_run_exp=0, description="foul")])


def feed(db, monkeypatch):
    calls = Counter()
    players = PlayerService(db, None)
    lock = Lock()

    def get(key):
        with lock:
            calls[key] += 1
        sleep(.01)

    def request(url, params):
        get(params["qual"])
        return {"data": [{"xMLBAMID": 111, "WAR": 2, "wRC+": 110, "AVG": .25, "SB": 9, "CS": 1}]}

    def csv(url, params, fallback):
        get(url.split("/")[-1])
        return pd.DataFrame([dict(sprint_speed=28, oaa=1, est_ba=.3, avg_hit_speed=92)])

    monkeypatch.setattr(players.fangraphs, "_request_json", request)
    monkeypatch.setattr(players.statcast, "_savant_csv", csv)
    return players, calls


def test_da04_shared_concurrent_and_warm(db, monkeypatch):
    players, calls = feed(db, monkeypatch)
    barrier = Barrier(4)
    def worker(_):
        barrier.wait()
        return league.distributions(players, 2025)

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(worker, range(4)))
    assert all(d["AVG"] == [.25] for d in results)
    league.distributions(players, 2025)
    assert calls == {"y": 1, "sprint_speed": 1, "outs_above_average": 1}
    advanced = AdvancedCompareService(players)
    advanced._distributions(2025)
    assert calls["sprint_speed"] == 1
    players.fangraphs.get_batter(111, "A", 2025)
    get_baserunning(players.fangraphs, 111, "A", 2025)
    advanced._core_distributions(2025, False)
    assert calls["0"] == 1
    league.distributions(players, 2025, qual="100")
    assert calls["100"] == 1 and calls["y"] == 1


def test_da04_failure_recovery_empty_bad_schema(db, monkeypatch):
    players, calls = feed(db, monkeypatch)
    attempts = iter([TimeoutError(), {"data": [{"AVG": .25}]}, {"data": []}])
    def request(*args):
        calls["fg"] += 1
        result = next(attempts)
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(players.fangraphs, "_request_json", request)
    assert not league.distributions(players, 2025)["AVG"]
    assert league.distributions(players, 2025)["AVG"] == [.25]
    assert league.distributions(players, 2026)["AVG"] == []
    assert league.distributions(players, 2026)["AVG"] == []
    assert calls["fg"] == 3 and calls["sprint_speed"] == 2


def test_da04_advanced_partial_failure_and_ttl(db, monkeypatch):
    players, calls = feed(db, monkeypatch)
    advanced = AdvancedCompareService(players)
    csv = players.statcast._savant_csv
    def intermittent(url, params, fallback):
        if url == EXPECTED_URL and not calls["attempt"]:
            calls["attempt"] += 1
            raise TimeoutError()
        return csv(url, params, fallback)
    monkeypatch.setattr(players.statcast, "_savant_csv", intermittent)
    assert not advanced._distributions(2025).get("xBA")
    assert advanced._distributions(2025)["xBA"] == [.3]
    assert calls["statcast"] == 1 and calls["sprint_speed"] == 1
    settings_service.clear_cache(db, "Savant")
    advanced._distributions(2025)
    assert calls["expected_statistics"] == 2


def test_da04_ttl_stale_and_backoff(db, monkeypatch):
    from services import provider_cache
    now = [0.]
    monkeypatch.setattr(provider_cache, "clock", lambda: now[0])
    players, calls = feed(db, monkeypatch)
    b = PlayerBundle(PlayerProfile(111, "A"), basic={"avg": .25})
    def lookup():
        return league.player_league_position(players, b, 2025)["AVG"]
    assert lookup()["status"] == "ok"
    now[0] += 31*86400
    def invalid(*_):
        calls["bad"] += 1
        return {"not_data": []}
    monkeypatch.setattr(players.fangraphs, "_request_json", invalid)
    stale = lookup()
    assert stale["status"] == "stale" and stale["as_of"] and stale["percentile"] == 100
    lookup()
    lookup()
    assert calls["bad"] == 2
    now[0] += 61
    lookup()
    assert calls["bad"] == 3
    settings_service.clear_cache(db, "FanGraphs")
    assert lookup()["status"] == "failed"
    assert calls["sprint_speed"] == 2


def test_da11_replace_and_empty(db):
    ff, sl = {"pitch_type": "FF"}, {"pitch_type": "SL"}
    for pid, season in ((111, 2025), (222, 2025), (111, 2024)):
        db.set_pitch_stats(pid, season, [ff, sl])
    db.set_pitch_stats(111, 2025, [ff])
    assert db.get_pitch_stats(111, 2025, 1) == [ff]
    db.set_pitch_stats(111, 2025, [sl], game_type="P")
    db.set_pitch_stats(111, 2025, [], complete=False)
    assert db.get_pitch_stats(111, 2025, 1) == [ff]
    db.set_pitch_stats(111, 2025, [])
    assert db.get_pitch_stats(111, 2025, 1) == []
    assert db.get_pitch_stats(111, 2025, 1, game_type="P") == [sl]
    assert db.get_pitch_stats(111, 2024, 1) == [ff, sl]
    assert db.get_pitch_stats(222, 2025, 1) == [ff, sl]


def test_da11_rollback_and_concurrent_snapshot(db):
    original = [{"pitch_type": "FF"}]
    db.set_pitch_stats(111, 2025, original)
    db.initialize()
    with db.connection() as c:
        c.execute("""CREATE TRIGGER reject_update BEFORE UPDATE ON pitch_snapshots
                     BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        db.set_pitch_stats(111, 2025, [])
    assert db.get_pitch_stats(111, 2025, 1) == original
    with db.connection() as c:
        c.execute("DROP TRIGGER reject_update")
    def replace(n):
        db.set_pitch_stats(111, 2025, [{"pitch_type": str(n)}, {"pitch_type": str(n+1)}])
        rows = db.get_pitch_stats(111, 2025, 1)
        assert len(rows) == 2 and int(rows[1]["pitch_type"]) == int(rows[0]["pitch_type"])+1
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(replace, range(12)))
    with db.connection() as c:
        c.execute("UPDATE pitch_snapshots SET data_json='[null]'")
    assert db.get_pitch_stats(111, 2025, 1) is None


def test_da11_download_failure_partial_and_empty(db, monkeypatch):
    old = [{"pitch_type": "FF"}]
    db.set_pitch_stats(111, 2025, old)
    sc = StatcastService(db)
    monkeypatch.setattr(sc, "_pybaseball", lambda: None)
    monkeypatch.setattr(sc, "pitcher_frame", lambda *_: (_ for _ in ()).throw(TimeoutError()))
    with db.connection() as c:
        c.execute("UPDATE pitch_snapshots SET updated_at='2024-01-01T00:00:00+00:00'")
    with pytest.raises(TimeoutError):
        sc.get_pitch_arsenal(111, 2025)
    assert db.get_pitch_stats(111, 2025, 9999) == old
    partial = pitch(92)
    partial.attrs["incomplete"] = True
    monkeypatch.setattr(sc, "pitcher_frame", lambda *_: partial)
    sc.get_pitch_arsenal(111, 2025)
    assert db.get_pitch_stats(111, 2025, 9999) == old
    monkeypatch.setattr(sc, "pitcher_frame", lambda *_: pd.DataFrame())
    assert sc.get_pitch_arsenal(111, 2025) == []
    assert db.get_pitch_stats(111, 2025, 1) == []


def test_da14_range_and_source_refresh(db, monkeypatch):
    players, calls = feed(db, monkeypatch)
    fg = players.fangraphs
    def history(start, end, pit):
        return pd.DataFrame([dict(xMLBAMID=111, Season=y, WAR=1) for y in range(start, end+1)])
    monkeypatch.setattr(fg, "_fetch_api", history)
    for start in (2025, 2020, 2023):
        rows = fg.get_history(111, "A", start, 2025, False)
        assert [r["Season"] for r in rows] == list(range(start, 2026))
    sc = players.statcast
    responses = iter([pitch(91), pitch(99)])
    monkeypatch.setattr(sc, "_pybaseball", lambda: SimpleNamespace(statcast_pitcher=lambda *_: next(responses)))
    assert sc.get_pitch_arsenal(111, 2025)[0]["Avg Velocity"] == 91
    settings_service.clear_cache(db, "Savant")
    assert sc.get_pitch_arsenal(111, 2025)[0]["Avg Velocity"] == 99
    assert fg.get_history(111, "A", 2025, 2025, False)[0]["WAR"] == 1


def test_da14_late_old_response_cannot_repopulate(db, monkeypatch):
    sc = StatcastService(db)
    started, release = Event(), Event()
    def delayed(*_):
        started.set()
        assert release.wait(5)
        return pitch(91)
    monkeypatch.setattr(sc, "_pybaseball", lambda: SimpleNamespace(statcast_pitcher=delayed))
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(sc.get_pitch_arsenal, 111, 2025)
        assert started.wait(5)
        settings_service.clear_cache(db, "Savant")
        release.set()
        pending.result()
    assert db.get_pitch_stats(111, 2025, 1) is None
    monkeypatch.setattr(sc, "_pybaseball", lambda: SimpleNamespace(statcast_pitcher=lambda *_: pitch(99)))
    assert sc.get_pitch_arsenal(111, 2025)[0]["Avg Velocity"] == 99


def test_da14_legacy_poison_survives_but_is_never_displayed(db, monkeypatch):
    bad = {"fWAR": 99, "bWAR": 99, "xBA": .8, "SB Success %": 100, "rows": [{"WAR": 99}]}
    for source, role in [("fangraphs_v6", "batter"), ("fangraphs_v6", "batter_history"),
                         ("baseball_reference_v8", "batter"), ("running_metrics_v1", "baserunning"),
                         ("statcast_batter_v5", "batter"), ("statcast_pitcher_v5", "pitcher")]:
        db.set_player_stats(111, source, 2025, role, bad)
    with db.connection() as c:
        c.execute("INSERT INTO pitch_stats VALUES (111,2025,'SL','{}',?)", (db._now(),))
    for _ in range(2):
        players, _ = feed(db, monkeypatch)
        br = players.bref
        br._daily_source[False] = {"local_file": "test"}
        monkeypatch.setattr(br, "_war_frame", lambda *_: pd.DataFrame([dict(mlb_ID=111, year_ID=2025, WAR=3)]))
        sc = players.statcast
        monkeypatch.setattr(sc, "_pybaseball", lambda: SimpleNamespace(
            statcast_pitcher=lambda *_: pitch(92), statcast_batter=lambda *_: pd.DataFrame()))
        assert players.fangraphs.get_batter(111, "A", 2025)["fWAR"] == 2
        assert get_baserunning(players.fangraphs, 111, "A", 2025)["SB Success %"] == 90
        assert br.get_bwar(111, 2025, False)["bWAR"] == 3
        assert sc.get_batter_metrics(111, 2025).get("xBA") is None
        assert sc.get_pitcher_metrics(111, 2025).get("xBA") is None
        assert sc.get_pitch_arsenal(111, 2025)[0]["Avg Velocity"] == 92
        assert db.get_player_stats(111, "fangraphs_v6", 2025, "batter", 1) == bad


def test_da04_basic_before_slow_and_partial_recovery(db, monkeypatch):
    import asyncio
    from services.player_service import observe_bundle
    from PyQt6.QtWidgets import QApplication
    from ui.player_view import PlayerView

    app = QApplication.instance() or QApplication([])
    view = PlayerView()
    order = []
    seen = Event()

    async def profile(pid):
        return PlayerProfile(pid, "Test", position="CF")

    async def basic(*args):
        return {"avg": ".250", "ops": ".800"}

    def slow(*args):
        assert seen.wait(2)
        raise TimeoutError("offline")

    def show(season, bundle, states):
        order.append((season, bundle, states))
        view.show_preview(season, bundle, states)
        if states.get("fangraphs") == "ok":
            seen.set()

    svc = PlayerService(db, SimpleNamespace(get_player_profile=profile, get_player_season_stats=basic))
    monkeypatch.setattr(svc.fangraphs, "get_batter", lambda *_: {"fWAR": 3})
    monkeypatch.setattr(svc.fangraphs, "get_history", lambda *_: [])
    monkeypatch.setattr(svc.statcast, "get_defense", lambda *_: {})
    monkeypatch.setattr(svc.statcast, "get_batter_metrics", lambda *_: {"xBA": .3})
    monkeypatch.setattr(svc.bref, "get_bwar", slow)
    with observe_bundle(show):
        result = asyncio.run(svc.get_bundle(111, 2025))
    assert order[0][1].basic["avg"] == ".250" and not order[0][1].fangraphs
    assert order[-1][2]["bref"] == "failed" and seen.is_set()
    assert result.fangraphs["fWAR"] == 3 and result.statcast["xBA"] == .3
    assert ".250" in view.preview.text() and "2025" in view.preview.text()
    view.close()
    app.processEvents()


def test_da04_real_transport_status_and_retry(db, monkeypatch):
    from services import fangraphs_service as fg
    from services.base_http import HttpError
    import requests
    svc = FanGraphsService(db)
    attempts = []
    def get(*args, **kwargs):
        response = requests.Response()
        response.status_code = [503, 200, 429][len(attempts)]
        response.headers["Retry-After"] = "3"
        response._content = b'{"data":[{"xMLBAMID":111,"WAR":2}]}'
        response._content_consumed = True
        attempts.append(kwargs["timeout"])
        return response
    from services import base_http
    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.setattr(base_http.time, "sleep", lambda *_: None)
    assert svc.get_batter(111, "A", 2025)["fWAR"] == 2
    for _ in range(2):
        with pytest.raises(HttpError) as error:
            svc.get_batter(111, "A", 2024)
        assert error.value.status == 429
    assert len(attempts) == 3


def test_da14_late_fangraphs_refresh_and_isolation(db, monkeypatch):
    fg = FanGraphsService(db)
    started, release = Event(), Event()
    def delayed(*_):
        started.set()
        assert release.wait(5)
        return {"data": [dict(xMLBAMID=111, playerid=55, WAR=1)]}
    monkeypatch.setattr(fg, "_request_json", delayed)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(fg.get_batter, 111, "A", 2025)
        assert started.wait(5)
        settings_service.clear_cache(db, "FanGraphs")
        monkeypatch.setattr(fg, "_request_json", lambda *_: {"data": [dict(xMLBAMID=111, playerid=66, WAR=2)]})
        assert fg.get_batter(111, "A", 2025)["fWAR"] == 2
        release.set()
        pending.result()
    assert fg._fg_id_cache == {111: 66}
    assert fg.get_batter(111, "A", 2025)["fWAR"] == 2
