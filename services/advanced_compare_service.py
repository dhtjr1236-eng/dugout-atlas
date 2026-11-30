from __future__ import annotations

from typing import Any
import asyncio
import logging
import math
import pandas as pd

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

    def _core_distributions(self, season: int, pitcher: bool) -> None:
        key = (season, pitcher)
        if key in self._core_cache:
            return
        try:
            frame = self.players.fangraphs._fetch_api(season, season, pitcher)
        except Exception:
            LOGGER.warning("Could not load comparison population for %s", key, exc_info=True)
            return
        columns = dict(CORE_COLUMNS[pitcher])
        columns["fWAR"] = ("WAR", "fWAR")
        if pitcher:
            columns.update({"K%": ("K%", "K_pct"), "BB%": ("BB%", "BB_pct")})
        else:
            columns["wRC+"] = ("wRC+", "wRC_plus")
        populations = {}
        for metric, aliases in columns.items():
            column = next((name for name in aliases if name in frame), None)
            if column is not None:
                series = frame[column]
                if metric in {"K%", "BB%"}:
                    series = series.map(self.players.fangraphs._pct)
                values = [_num(value) for value in series]
                clean = [value for value in values if value is not None]
                if clean:
                    populations[metric] = clean
        if populations:
            self._core_cache[key] = populations

    def core_percentiles(self, bundle, season: int) -> dict[str, float | None]:
        pitcher = bundle.profile.is_pitcher
        populations = self._core_cache.get((season, pitcher), {})
        if not pitcher:
            populations = {**populations, **self._dist_cache.get(season, {})}
        values = self.core_metrics(bundle)
        return {
            metric: percentile(values.get(metric), population, lower_is_better=metric in LOWER_IS_BETTER)
            for metric, population in populations.items()
        }

    def _distributions(self,season:int)->dict[str,list[float]]:
        if season in self._dist_cache:
            return self._dist_cache[season]
        out={k:[] for k in ("xwOBA","xBA","xSLG","Avg EV","Sprint Speed")}
        try:
            frame=self.players.statcast._savant_csv(EXPECTED_URL,{
                "type":"batter","year":season,"position":"","team":"",
                "filterType":"pa","min":1,"csv":"true",
            },fallback=None)
            if frame is not None and not frame.empty:
                mapping={"xwOBA":("est_woba","xwoba","x_woba"),"xBA":("est_ba","xba","x_ba"),"xSLG":("est_slg","xslg","x_slg")}
                for metric,cols in mapping.items():
                    col=next((c for c in cols if c in frame.columns),None)
                    if col:
                        out[metric]=pd.to_numeric(frame[col],errors="coerce").dropna().astype(float).tolist()
        except Exception:
            pass
        try:
            frame=self.players.statcast._savant_csv(CONTACT_URL,{
                "type":"batter","year":season,"position":"","team":"","min":1,"csv":"true",
            },fallback=None)
            if frame is not None and not frame.empty:
                col=next((c for c in ("avg_hit_speed","avg_exit_velocity") if c in frame.columns),None)
                if col:
                    out["Avg EV"]=pd.to_numeric(frame[col],errors="coerce").dropna().astype(float).tolist()
        except Exception:
            pass
        try:
            frame=self.players.statcast._savant_csv(SPRINT_SPEED_URL,{
                "min_season":season,"max_season":season,"position":"","team":"","min":1,"csv":"true",
            },fallback=None)
            if frame is not None and not frame.empty:
                col=next((c for c in ("sprint_speed","sprint_speed_value") if c in frame.columns),None)
                if col:
                    out["Sprint Speed"]=pd.to_numeric(frame[col],errors="coerce").dropna().astype(float).tolist()
        except Exception:
            pass
        if any(out.values()):
            self._dist_cache[season]=out
        return out

    def core_metrics(self,bundle)->dict[str,Any]:
        fg=bundle.fangraphs or {}; sc=bundle.statcast or {}; br=bundle.bref or {}; basic=bundle.basic or {}; defense=bundle.defense or {}
        if bundle.profile.is_pitcher:
            return {
                "fWAR":fg.get("fWAR"),"bWAR":br.get("bWAR"),"ERA":fg.get("ERA",basic.get("era")),
                "FIP":fg.get("FIP"),"xFIP":fg.get("xFIP"),"WHIP":fg.get("WHIP",basic.get("whip")),
                "K%":fg.get("K%"),"BB%":fg.get("BB%"),"xERA":sc.get("xERA"),
            }
        return {
            "AVG":basic.get("avg",fg.get("AVG")),"OBP":basic.get("obp",fg.get("OBP")),"SLG":basic.get("slg",fg.get("SLG")),
            "OPS":basic.get("ops",fg.get("OPS")),"wRC+":fg.get("wRC+"),"fWAR":fg.get("fWAR"),"bWAR":br.get("bWAR"),
            "xBA":sc.get("xBA"),"xSLG":sc.get("xSLG"),"xwOBA":sc.get("xwOBA"),
            "Avg EV":sc.get("Average Exit Velocity"),"Sprint Speed":sc.get("Sprint Speed Value",sc.get("Sprint Speed")),"OAA":defense.get("OAA"),
        }

    def statcast_percentiles(self,bundle,season:int)->dict[str,float|None]:
        if bundle.profile.is_pitcher:
            return {}
        values=self.core_metrics(bundle)
        dists=self._dist_cache.get(season, {})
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
