"""Explicit offline benchmark. Run with pytest -s tests/p0_benchmark.py."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from threading import Barrier, Lock
from time import perf_counter, sleep
from types import SimpleNamespace

import pandas as pd
from PyQt6.QtWidgets import QApplication

from models.player import PlayerBundle, PlayerProfile
from services import compare_league_context as league
from services.fangraphs_service import FanGraphsService
from services.running_metrics import get_baserunning
from ui.compare_view import CompareView


def test_loading():
    app = QApplication.instance() or QApplication([])
    view = CompareView()
    lock = Lock()
    calls = Counter()
    timings = {}
    raw = [dict(xMLBAMID=i, AVG=.24 + i / 100, WAR=i, SB=9, CS=1, **{"wRC+": 99 + i})
           for i in range(1, 5)]

    def request(url, params):
        key = "FG-" + params["qual"]
        with lock:
            calls[key] += 1
        sleep(.010)
        return {"data": raw}

    def savant(url, params, fallback):
        with lock:
            calls[url.split("/")[-1]] += 1
        sleep(.010)
        return pd.DataFrame({"sprint_speed": [27, 28, 29, 30], "oaa": [0, 1, 2, 3]})

    def record(name, t):
        timings.setdefault(name, []).append(1000 * (perf_counter() - t))

    def run(i):
        barrier.wait()
        return league.player_league_position(players, bundles[i], 2025)

    with ThreadPoolExecutor(max_workers=4) as pool:
        for _ in range(30):
            db = SimpleNamespace(get_player_stats=lambda *a: None, set_player_stats=lambda *a: None)
            fg = FanGraphsService(db)
            fg._request_json = request
            players = SimpleNamespace(fangraphs=fg, statcast=SimpleNamespace(_savant_csv=savant))
            t = perf_counter()
            bat = fg.get_batter(1, "A", 2025)
            bases = get_baserunning(fg, 1, "A", 2025)
            record("bat+run", t)
            assert (bat["fWAR"], bat["wRC+"], bases["SB Success %"]) == (1, 100, 90)
            bundles = [PlayerBundle(PlayerProfile(i, str(i)), basic={"avg": row["AVG"]},
                                    fangraphs={"wRC+": row["wRC+"]},
                                    statcast={"Sprint Speed Value": 26+i}, defense={"OAA": i-1})
                       for i, row in enumerate(raw, 1)]
            for phase in ("cold", "warm"):
                barrier = Barrier(4)
                before = calls.copy()
                t = perf_counter()
                payloads = list(pool.map(run, range(4)))
                record(phase, t)
                for i, payload in enumerate(payloads, 1):
                    assert [(x["percentile"], x["population"]) for x in payload.values()] == [(25*i, 4)]*4
                    assert [x["value"] for x in payload.values()] == [raw[i-1]["AVG"], 99+i, 26+i, i-1]
                if phase == "warm":
                    assert before == calls
            view._bundles.update(enumerate(bundles))
            view._league_positions = dict(enumerate(payloads))
            t = perf_counter()
            view._render_insights([0, 1, 2, 3])
            app.processEvents()
            record("Qt insights", t)
    print("30 rounds", calls, "ms p50/p95",
          {k: (round(median(v), 2), round(sorted(v)[28], 2)) for k, v in timings.items()})
    view.close()
