from __future__ import annotations

from typing import Any
import asyncio
import logging
import math
from services import provider_cache
from services.fangraphs_service import FG_LEADERS_URL, FanGraphsService
from services.populations import Population, SPRINT, load_feed, distributions as collect_feeds
from services.stat_rules import WRC_PLUS

from services.running_metrics import SPRINT_SPEED_URL

EXPECTED_URL="https://baseballsavant.mlb.com/leaderboard/expected_statistics"
CONTACT_URL="https://baseballsavant.mlb.com/leaderboard/statcast"
LOGGER = logging.getLogger(__name__)
CORE_COLUMNS = {
    False: {key: (key,) for key in ("AVG", "OBP", "SLG", "OPS", "wRC+")},
    True: {key: (key,) for key in ("ERA", "FIP", "xFIP", "WHIP", "K%", "BB%")},
}
LOWER_IS_BETTER = {"ERA", "FIP", "xFIP", "WHIP", "BB%"}

def _num(value:Any)->float|None:
    try:
        if value is None or value=="":
            return None
        if isinstance(value,str) and value.endswith("%"):
            value=value[:-1]
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError,ValueError):
        return None

def _first_numeric_value(*values: Any) -> Any:
    return next((value for value in values if _num(value) is not None), None)


def percentile(value:Any,population:list[float], *, lower_is_better=False)->float|None:
    number=_num(value)
    clean=[x for x in (_num(v) for v in population) if x is not None]
    if number is None or not clean:
        return None
    better_rank = sum(x >= number if lower_is_better else x <= number for x in clean)
    return 100.0 * better_rank / len(clean)

class AdvancedCompareService:
    def __init__(self, player_service) -> None:
        self.players=player_service
        self._versions = {s: provider_cache.stamp(s) for s in ("Savant", "FanGraphs")}
        self._core_status = {}
        self._dist_cache:dict[int,dict[str,list[float]]]={}
        self._core_cache: dict[tuple[int, bool], dict[str, list[float]]] = {}

    async def search(self,query:str)->list[dict[str,Any]]:
        return await self.players.search(query)

    async def load(self,player_id:int,season:int):
        bundle = await self.players.get_bundle(player_id,season)
        await asyncio.to_thread(self._core_distributions, season, bundle.profile.is_pitcher)
        if not bundle.profile.is_pitcher:
            await asyncio.to_thread(self._distributions, season)
        return bundle

    def _sync_refresh(self):
        for source, cache in (("Savant", self._dist_cache), ("FanGraphs", self._core_cache)):
            version = provider_cache.stamp(source)
            if version != self._versions[source]:
                cache.clear()
                if source == "FanGraphs":
                    self._core_status.clear()
                self._versions[source] = version

    @provider_cache.sourced("FanGraphs")
    def _core_distributions(self, season: int, pitcher: bool) -> None:
        self._sync_refresh()
        key = (season, pitcher)
        columns = dict(CORE_COLUMNS[pitcher])
        columns["fWAR"] = ("WAR", "fWAR")
        if pitcher:
            columns.update({"K%": ("K%", "K_pct"), "BB%": ("BB%", "BB_pct")})
        else:
            columns["wRC+"] = WRC_PLUS
        params = FanGraphsService._api_params(season, season, pitcher)
        out = Population()
        owner = self._core_cache.setdefault(key, Population())
        load_feed(out, owner, "FanGraphs", FG_LEADERS_URL, params, season, columns,
                  lambda: self.players.fangraphs._season_frame(season, pitcher), pitcher)
        with provider_cache.publishing() as current:
            if current:
                self._core_status[key] = out.metadata
                if any(out.values()):
                    owner.update(out)
                else:
                    self._core_cache.pop(key, None)

    def status(self, season, pitcher):
        self._sync_refresh()
        extra = {} if pitcher else getattr(self._dist_cache.get(season), "metadata", {})
        return {**self._core_status.get((season, pitcher), {}), **extra}

    def core_percentiles(self, bundle, season: int) -> dict[str, float | None]:
        self._sync_refresh()
        pitcher = bundle.profile.is_pitcher
        populations = self._core_cache.get((season, pitcher), {})
        if not pitcher:
            populations = {**populations, **self._dist_cache.get(season, {})}
        values = self.core_metrics(bundle)
        return {
            metric: percentile(values.get(metric), population, lower_is_better=metric in LOWER_IS_BETTER)
            for metric, population in populations.items()
        }

    @provider_cache.sourced("Savant")
    def _distributions(self, season: int) -> dict[str, list[float]]:
        self._sync_refresh()
        feeds = (
            (EXPECTED_URL, {
                "type": "batter", "year": season, "position": "", "team": "",
                "filterType": "pa", "min": 1, "csv": "true",
            }, {
                "xwOBA": ("est_woba", "xwoba", "x_woba"),
                "xBA": ("est_ba", "xba", "x_ba"),
                "xSLG": ("est_slg", "xslg", "x_slg"),
            }),
            (CONTACT_URL, {
                "type": "batter", "year": season, "position": "", "team": "",
                "min": 1, "csv": "true",
            }, {"Avg EV": ("avg_hit_speed", "avg_exit_velocity")}),
            (SPRINT_SPEED_URL, {
                "min_season": season, "max_season": season, "position": "", "team": "",
                "min": 1, "csv": "true",
            }, SPRINT),
        )
        cached = collect_feeds([
            (self.players.statcast, "Savant", url, params, season, mapping,
             lambda url=url, params=params: self.players.statcast._savant_csv(url, params, fallback=None))
            for url, params, mapping in feeds
        ])
        with provider_cache.publishing() as current:
            if current:
                self._dist_cache[season] = cached
        return cached

    def core_metrics(self,bundle)->dict[str,Any]:
        fg=bundle.fangraphs or {}; sc=bundle.statcast or {}; br=bundle.bref or {}; basic=bundle.basic or {}; defense=bundle.defense or {}
        if bundle.profile.is_pitcher:
            return {
                "fWAR":fg.get("fWAR"),"bWAR":br.get("bWAR"),"ERA":_first_numeric_value(fg.get("ERA"), basic.get("era")),
                "FIP":fg.get("FIP"),"xFIP":fg.get("xFIP"),"WHIP":_first_numeric_value(fg.get("WHIP"), basic.get("whip")),
                "K%":fg.get("K%"),"BB%":fg.get("BB%"),"xERA":sc.get("xERA"),
            }
        return {
            "AVG":_first_numeric_value(basic.get("avg"), fg.get("AVG")),"OBP":_first_numeric_value(basic.get("obp"), fg.get("OBP")),"SLG":_first_numeric_value(basic.get("slg"), fg.get("SLG")),
            "OPS":_first_numeric_value(basic.get("ops"), fg.get("OPS")),"wRC+":fg.get("wRC+"),"fWAR":fg.get("fWAR"),"bWAR":br.get("bWAR"),
            "xBA":sc.get("xBA"),"xSLG":sc.get("xSLG"),"xwOBA":sc.get("xwOBA"),
            "Avg EV":sc.get("Average Exit Velocity"),"Sprint Speed":_first_numeric_value(sc.get("Sprint Speed Value"), sc.get("Sprint Speed")),"OAA":defense.get("OAA"),
        }

    def statcast_percentiles(self,bundle,season:int)->dict[str,float|None]:
        if bundle.profile.is_pitcher:
            return {}
        values=self.core_metrics(bundle)
        self._sync_refresh()
        dists=self._dist_cache.get(season, {}).copy()
        return {metric:percentile(values.get(metric),population) for metric,population in dists.items() if population}

    @staticmethod
    def sources(bundle)->list[str]:
        names:list[str]=[]
        for payload in (bundle.fangraphs,bundle.bref,bundle.statcast,bundle.defense):
            if not isinstance(payload,dict): continue
            src=payload.get("_source")
            if isinstance(src,dict) and src.get("name"): names.append(str(src["name"]))
            for item in payload.get("_sources",[]) if isinstance(payload.get("_sources"),list) else []:
                if isinstance(item,dict) and item.get("name"): names.append(str(item["name"]))
        return list(dict.fromkeys(names))
