from __future__ import annotations

import logging
import pandas as pd
from services.stat_rules import finite, series as _series, WRC_PLUS
from services.populations import SPRINT, distributions as collect_feeds
from services.fangraphs_service import FG_LEADERS_URL
from services.running_metrics import SPRINT_SPEED_URL

LOGGER=logging.getLogger(__name__)
OAA_URL="https://baseballsavant.mlb.com/leaderboard/outs_above_average"

def _float(v):
    try: return finite(str(v).strip().replace("%","").replace(",","").split()[0])
    except (TypeError,ValueError,IndexError): return None

def percentile(value,population):
    v=_float(value); clean=[x for x in (_float(i) for i in population) if x is not None]
    if v is None or not clean: return None
    return max(0.0,min(100.0,sum(1 for x in clean if x<=v)/len(clean)*100.0))

def distributions(service, season, *, qual="y"):
    fg = service.fangraphs
    params = fg._api_params(season, season, False)
    params.update(qual=str(qual), pageitems="10000", pagenum="1")

    def qualified():
        data = fg._request_json(FG_LEADERS_URL, params)
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise ValueError("Invalid qualified leaderboard")
        return pd.DataFrame(data["data"])

    sc = service.statcast
    sprint = dict(min_season=season, max_season=season, position="", team="", min=1, csv="true")
    oaa = dict(type="Fielder", startYear=season, endYear=season, split="no", team="", range="year",
               min=1, pos="", roles="", viz="hide", csv="true")
    return collect_feeds([
        (fg, "FanGraphs", FG_LEADERS_URL, params, season, {"AVG": ("AVG",), "wRC+": WRC_PLUS}, qualified),
        (sc, "Savant", SPRINT_SPEED_URL, sprint, season, SPRINT,
         lambda: sc._savant_csv(SPRINT_SPEED_URL, sprint, fallback=None)),
        (sc, "Savant", OAA_URL, oaa, season, {"OAA": ("outs_above_average", "n_outs_above_average", "oaa")},
         lambda: sc._savant_csv(OAA_URL, oaa, fallback=None)),
    ])


def player_league_position(service,bundle,season):
    if bundle.profile.is_pitcher: return {}
    pops=distributions(service,season); values={"AVG":bundle.basic.get("avg",bundle.fangraphs.get("AVG")),"wRC+":bundle.fangraphs.get("wRC+"),"Sprint Speed":bundle.statcast.get("Sprint Speed Value",bundle.statcast.get("Sprint Speed")),"OAA":bundle.defense.get("OAA")}
    return {k: {**pops.metadata[k], "value": v, "percentile": percentile(v, pops[k])} for k, v in values.items()}

def install_compare_league_position():
    from controllers.app_controller import AppController
    # Keep one owner-aware controller path for bundle and distribution callbacks.
    AppController._compare_position_loader = staticmethod(player_league_position)
