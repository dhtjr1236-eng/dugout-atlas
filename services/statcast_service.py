from __future__ import annotations

import importlib
import logging
import threading
import time
from collections import OrderedDict
from datetime import UTC, date, datetime
from io import StringIO
from typing import Any
from urllib.parse import urlencode

import numpy as np
import pandas as pd

from cache.json_cache import JsonCache
from config.settings import SETTINGS
from database.sqlite_manager import SQLiteManager
from services.dataframe_utils import first_existing, numeric, row_to_dict
from services.base_http import sync_get_text
from services.freshness import source_ttl_days
from services import provider_cache
from services.stat_rules import metric, points, scoped

LOGGER = logging.getLogger(__name__)

PITCH_NAMES = {
    "FF": "Four-Seam Fastball",
    "SI": "Sinker",
    "FC": "Cutter",
    "SL": "Slider",
    "ST": "Sweeper",
    "CU": "Curveball",
    "KC": "Knuckle Curve",
    "CH": "Changeup",
    "FS": "Splitter",
    "FO": "Forkball",
    "SC": "Screwball",
    "KN": "Knuckleball",
    "EP": "Eephus",
}

SWING_DESCRIPTIONS = {
    "swinging_strike",
    "swinging_strike_blocked",
    "foul",
    "foul_tip",
    "hit_into_play",
    "hit_into_play_no_out",
    "hit_into_play_score",
    "missed_bunt",
    "foul_bunt",
}
WHIFF_DESCRIPTIONS = {"swinging_strike", "swinging_strike_blocked", "missed_bunt"}


EXPECTED = {
    "xBA": ("est_ba", "xba", "x_ba"),
    "xSLG": ("est_slg", "xslg", "x_slg"),
    "xwOBA": ("est_woba", "xwoba", "x_woba"),
}


def regular_pitches(frame, player_id, season, role="pitcher"):
    """Only verified regular-season pitches. Track incomplete downloads separately."""
    if frame is None:
        raise ValueError("Missing Statcast response")
    if frame.empty:
        return frame.copy()
    if not {role, "game_date", "game_type"} <= set(frame):
        result = frame.iloc[:0].copy()
        result.attrs["incomplete"] = True
        return result
    dates = pd.to_datetime(frame.game_date, format="ISO8601", errors="coerce")
    ids = pd.to_numeric(frame[role], errors="coerce")
    types = frame.game_type.astype("string").str.strip().str.upper()
    keep = ids.eq(player_id) & dates.dt.year.eq(season) & types.eq("R")
    if "game_year" in frame:
        keep &= pd.to_numeric(frame.game_year, errors="coerce").eq(season)
    result = frame.loc[keep].copy().reset_index(drop=True)
    if (ids.isna().any() or dates.isna().any() or not ids.eq(player_id).all()
            or not types.isin(["R", "S", "E", "A", "F", "D", "L", "W", "P", "C"]).all()
            or not dates.dt.year.eq(season).all()):
        result.attrs["incomplete"] = True
    return result


def numeric_column(frame, name):
    values = pd.to_numeric(frame.get(name, pd.Series(index=frame.index, dtype=float)), errors="coerce")
    return values.where(np.isfinite(values))


def arsenal(frame):
    if frame.empty or "pitch_type" not in frame:
        return []
    rows = []
    for code, group in frame.dropna(subset=["pitch_type"]).groupby("pitch_type"):
        velo = numeric_column(group, "release_speed")
        velo = velo[velo.gt(0)]
        spin = numeric_column(group, "release_spin_rate")
        spin = spin[spin.gt(0)]
        delta = numeric_column(group, "delta_run_exp")
        swings, whiff, _ = StatcastService._swing_metrics(group)
        rows.append({
            "pitch_type": PITCH_NAMES.get(str(code), str(code)),
            "pitch_code": str(code),
            "Pitches": len(group),
            "Swings": swings,
            "Velocity N": int(velo.count()),
            "Usage %": len(group) / len(frame) * 100,
            "Avg Velocity": float(velo.mean()) if len(velo) else None,
            "Max Velocity": float(velo.max()) if len(velo) else None,
            "Spin Rate": float(spin.mean()) if len(spin) else None,
            "Run Value": float(-delta.sum()) if delta.notna().any() else None,
            "Whiff %": whiff,
        })
    return sorted(rows, key=lambda row: -row["Pitches"])


class StatcastService:
    def __init__(self, db: SQLiteManager) -> None:
        self.db = db
        self.json_cache = JsonCache()
        self._pitch_frames = OrderedDict()
        self._pitch_lock = threading.Lock()

    @provider_cache.sourced("Savant")
    def pitcher_frame(self, player_id: int, season: int, *, allow_download: bool = True) -> pd.DataFrame:
        """Bounded in-process reuse; no persistent raw cache or schema changes."""
        start, end = self.season_dates(season)
        key = (int(player_id), int(season), start, end, "R", provider_cache.stamp("Savant"))
        ttl = source_ttl_days(season, savant=True) * 86400
        with self._pitch_lock:
            cached = self._pitch_frames.get(key)
            if cached and cached[1].attrs.get("incomplete"):
                ttl = min(ttl, 15)
            if cached and time.monotonic() - cached[0] < ttl:
                self._pitch_frames.move_to_end(key)
                return cached[1].copy()
            if not allow_download:
                raise LookupError("Raw pitch data is not in the active memory cache")
        def fetch():
            raw = self._pybaseball().statcast_pitcher(start, end, int(player_id))
            result = regular_pitches(raw, player_id, season)
            if not result.empty or not result.attrs.get("incomplete"):
                with provider_cache.publishing() as current:
                    if current:
                        with self._pitch_lock:
                            self._pitch_frames[key] = (time.monotonic(), result.copy())
                            self._pitch_frames.move_to_end(key)
                            while len(self._pitch_frames) > 2:
                                self._pitch_frames.popitem(last=False)
            return result

        return provider_cache.request(self, "Savant", ("pitcher", key), 0, fetch).copy()

    @staticmethod
    def _pybaseball() -> Any:
        try:
            return importlib.import_module("pybaseball")
        except ImportError as exc:
            raise RuntimeError(
                "pybaseball is not installed. Run install.bat or pip install -r requirements.txt"
            ) from exc

    @staticmethod
    def season_dates(season: int) -> tuple[str, str]:
        current = date.today()
        start = f"{season}-03-01"
        if season == current.year:
            end = current.isoformat()
        else:
            end = f"{season}-11-30"
        return start, end

    _percent_points = staticmethod(points)

    @provider_cache.sourced("Savant")
    def get_batter_metrics(self, player_id: int, season: int) -> dict[str, Any]:
        cached = self.db.get_player_stats(
            player_id,
            "statcast_batter_R_v6",
            season,
            "batter",
            source_ttl_days(season, savant=True),
        )
        if cached:
            return cached

        pb = self._pybaseball()
        start, end = self.season_dates(season)
        errors = []
        try:
            frame = provider_cache.request(
                self, "Savant", ("batter", player_id, season, "R", start, end), 0,
                lambda: regular_pitches(pb.statcast_batter(start, end, int(player_id)), player_id, season, "batter"),
            ).copy()
        except Exception as exc:
            errors.append(f"Statcast pitches: {exc}")
            frame = pd.DataFrame()
        result = self._aggregate_batter(frame)
        sources: list[dict[str, str]] = []

        # Use Savant's own contact-quality leaderboard for the headline EV,
        # Hard-Hit, Barrel and Sweet-Spot rates. These are the exact season
        # leaderboard values rather than locally re-derived approximations.
        contact_url = "https://baseballsavant.mlb.com/leaderboard/statcast"
        try:
            contact = self._savant_csv(
                contact_url,
                {
                    "type": "batter",
                    "year": season,
                    "position": "",
                    "team": "",
                    "min": 1,
                    "csv": "true",
                },
                fallback=lambda: pb.statcast_batter_exitvelo_barrels(season, minBBE=1),
            )
            row = self._find_expected_row(contact, player_id, season, False)
            if row is not None:
                raw = row_to_dict(row)
                overrides = {
                    "Average Exit Velocity": first_existing(raw, ("avg_hit_speed", "avg_exit_velocity")),
                    "Max Exit Velocity": first_existing(raw, ("max_hit_speed", "max_exit_velocity")),
                    "Hard Hit %": self._percent_points(first_existing(raw, ("ev95percent", "hard_hit_percent", "hardhit_percent"))),
                    "Barrel %": self._percent_points(first_existing(raw, ("brl_percent", "barrel_percent", "barrel_pct"))),
                    "Sweet Spot %": self._percent_points(first_existing(raw, ("anglesweetspotpercent", "sweet_spot_percent"))),
                }
                result.update({key: value for key, value in overrides.items() if value is not None})
                sources.append({
                    "name": "Baseball Savant Exit Velocity & Barrels",
                    "url": contact_url,
                    "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
                })
        except Exception as exc:
            errors.append(f"Savant contact: {exc}")
            LOGGER.warning("Savant contact leaderboard unavailable: %s", exc)

        # Expected statistics use Savant's season leaderboard because xBA/xSLG/
        # xwOBA incorporate strikeouts/walks/HBP and cannot be reproduced by a
        # simple average of batted-ball expected values.
        expected_url = "https://baseballsavant.mlb.com/leaderboard/expected_statistics"
        try:
            expected = self._savant_csv(
                expected_url,
                {
                    "type": "batter",
                    "year": season,
                    "position": "",
                    "team": "",
                    "filterType": "pa",
                    "min": 1,
                    "csv": "true",
                },
                fallback=lambda: pb.statcast_batter_expected_stats(season, minPA=1),
            )
            row = self._find_expected_row(expected, player_id, season, False)
            if row is not None:
                raw = row_to_dict(row)
                result.update({name: metric(raw, columns) for name, columns in EXPECTED.items()})
                sources.append({
                    "name": "Baseball Savant Expected Statistics",
                    "url": expected_url,
                    "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
                })
        except Exception as exc:
            errors.append(f"Savant expected stats: {exc}")
            LOGGER.warning("Savant expected-stat leaderboard unavailable: %s", exc)

        if frame is not None and not frame.empty:
            sources.append({
                "name": "Baseball Savant Statcast Search (pitch level)",
                "url": "https://baseballsavant.mlb.com/statcast_search",
                "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
            })
        if sources:
            result["_sources"] = sources
        if errors:
            result["_errors"] = errors
        if result and not errors and not frame.attrs.get("incomplete"):
            self.db.set_player_stats(player_id, "statcast_batter_R_v6", season, "batter", result)
        return result

    def _aggregate_batter(self, frame: pd.DataFrame) -> dict[str, Any]:
        if frame is None or frame.empty:
            return {}
        result: dict[str, Any] = {}
        launch_speed = numeric_column(frame, "launch_speed")
        launch_angle = numeric_column(frame, "launch_angle")
        bbe_mask = launch_speed.notna()
        bbe = launch_speed[bbe_mask]
        if not bbe.empty:
            result["Average Exit Velocity"] = float(bbe.mean())
            result["Max Exit Velocity"] = float(bbe.max())
            result["Hard Hit %"] = float((bbe >= 95.0).mean() * 100)
            if "launch_speed_angle" in frame.columns:
                quality = pd.to_numeric(
                    frame.loc[bbe_mask, "launch_speed_angle"], errors="coerce"
                )
                valid = quality.dropna()
                if not valid.empty:
                    result["Barrel %"] = float((valid == 6).mean() * 100)
            elif "barrel" in frame.columns:
                barrels = pd.to_numeric(
                    frame.loc[bbe_mask, "barrel"], errors="coerce"
                ).dropna()
                if not barrels.empty:
                    result["Barrel %"] = float((barrels == 1).mean() * 100)
            sweet = launch_angle[bbe_mask].dropna().between(8, 32, inclusive="both")
            if not sweet.empty:
                result["Sweet Spot %"] = float(sweet.mean() * 100)
            result["Exit Velocities"] = [float(v) for v in bbe.dropna().tolist()]


        swing, whiff, chase = self._swing_metrics(frame)
        result["Whiff %"] = whiff
        result["Chase %"] = chase
        result["Swings"] = swing
        return result

    @provider_cache.sourced("Savant")
    def get_pitcher_metrics(self, player_id: int, season: int) -> dict[str, Any]:
        cached = self.db.get_player_stats(
            player_id, "statcast_pitcher_R_v6", season, "pitcher", source_ttl_days(season, savant=True)
        )
        if cached is not None:
            return cached

        pb = self._pybaseball()
        start, end = self.season_dates(season)
        errors = []
        try:
            frame = self.pitcher_frame(player_id, season)
        except Exception as exc:
            errors.append(f"Statcast pitches: {exc}")
            frame = pd.DataFrame()
        result = self._aggregate_pitcher(frame)

        try:
            expected = self._savant_csv(
                "https://baseballsavant.mlb.com/leaderboard/expected_statistics",
                {"type": "pitcher", "year": season, "position": "", "team": "", "filterType": "pa", "min": 1, "csv": "true"},
                fallback=lambda: pb.statcast_pitcher_expected_stats(season, minPA=1),
            )
            row = self._find_expected_row(expected, player_id, season, True)
            if row is not None:
                raw = row_to_dict(row)
                result.update({name: metric(raw, columns) for name, columns in EXPECTED.items()})
                result["xERA"] = metric(raw, ("xera", "est_era"))
                result["_sources"] = [{
                    "name": "Baseball Savant Expected Statistics",
                    "url": "https://baseballsavant.mlb.com/leaderboard/expected_statistics",
                    "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
                }]
        except Exception as exc:
            errors.append(f"Savant expected stats: {exc}")
            LOGGER.warning("Expected-stats leaderboard unavailable: %s", exc)

        if errors:
            result["_errors"] = errors
        if not frame.empty:
            result["_source"] = {
                "name": "Baseball Savant Statcast pitch-level data",
                "url": "https://baseballsavant.mlb.com/statcast_search",
                "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        if result and not errors and not frame.attrs.get("incomplete"):
            self.db.set_player_stats(player_id, "statcast_pitcher_R_v6", season, "pitcher", result)
        return result

    def _aggregate_pitcher(self, frame: pd.DataFrame) -> dict[str, Any]:
        if frame is None or frame.empty:
            return {}
        swings, whiff, chase = self._swing_metrics(frame)
        launch_speed = numeric_column(frame, "launch_speed").dropna()
        result: dict[str, Any] = {
            "Whiff %": whiff,
            "Chase %": chase,
            "Swings": swings,
        }
        if not launch_speed.empty:
            result["Average Exit Velocity Allowed"] = float(launch_speed.mean())
        return result

    @staticmethod
    def _find_expected_row(frame, player_id, season, pitcher):
        frame = scoped(frame, season, pitcher)
        identity = "pitcher" if pitcher else "batter"
        cols = [c for c in ("player_id", "mlbam_id", "playerid", identity, "id") if c in frame]
        if not cols:
            return None
        ids = frame[cols].apply(pd.to_numeric, errors="coerce")
        rows = frame[ids.eq(player_id).any(axis=1) & (ids.isna() | ids.eq(player_id)).all(axis=1)]
        rows = rows.drop_duplicates()
        return rows.iloc[0] if len(rows) == 1 else None

    @staticmethod
    def _swing_metrics(frame: pd.DataFrame) -> tuple[int, float | None, float | None]:
        if "description" not in frame.columns:
            return 0, None, None
        desc = frame["description"].astype(str)
        swing_mask = desc.isin(SWING_DESCRIPTIONS)
        whiff_mask = desc.isin(WHIFF_DESCRIPTIONS)
        swings = int(swing_mask.sum())
        whiff = float(whiff_mask.sum() / swings * 100) if swings else None

        chase = None
        if "zone" in frame.columns:
            zone = pd.to_numeric(frame["zone"], errors="coerce")
            out_zone = zone.notna() & ~zone.between(1, 9, inclusive="both")
            out_zone_pitches = int(out_zone.sum())
            if out_zone_pitches:
                chase = float((swing_mask & out_zone).sum() / out_zone_pitches * 100)
        return swings, whiff, chase

    @provider_cache.sourced("Savant")
    def get_pitch_arsenal(self, player_id: int, season: int) -> list[dict[str, Any]]:
        cached = self.db.get_pitch_stats(player_id, season, source_ttl_days(season, savant=True))
        if cached is not None:
            return cached
        pb = self._pybaseball()
        start, end = self.season_dates(season)
        frame = self.pitcher_frame(player_id, season)
        if frame is None:
            raise ValueError("Missing pitch response")
        rows = arsenal(frame)
        complete = not frame.attrs.get("incomplete") and (
            frame.empty or ("pitch_type" in frame and frame.pitch_type.notna().all()
                            and frame.pitch_type.astype(str).str.strip().ne("").all()))
        if complete:
            self.db.set_pitch_stats(player_id, season, rows)
        return rows

    @provider_cache.sourced("Savant")
    def get_velocity_history(self, player_id: int, season: int) -> list[dict[str, Any]]:
        """Return a monthly primary-fastball velocity trend from Statcast."""
        cached = self.db.get_player_stats(
            player_id, "statcast_velocity_R_v4", season, "velocity_history", source_ttl_days(season, savant=True)
        )
        if cached and isinstance(cached.get("rows"), list) and cached["rows"]:
            return cached["rows"]

        pb = self._pybaseball()
        start, end = self.season_dates(season)
        frame = self.pitcher_frame(player_id, season)
        if frame is None or frame.empty or "release_speed" not in frame.columns:
            return []

        work = frame.copy()
        work["release_speed"] = numeric_column(work, "release_speed")
        work = work[work.release_speed.gt(0)].copy()
        work["game_date"] = pd.to_datetime(work.get("game_date"), errors="coerce")
        work = work.dropna(subset=["release_speed", "game_date"])
        if work.empty:
            return []

        pitch_name = "All Pitches"
        if "pitch_type" in work.columns:
            fastballs = work[work["pitch_type"].astype(str).isin({"FF", "SI", "FC"})]
            if not fastballs.empty:
                counts = fastballs["pitch_type"].astype(str).value_counts()
                primary_code = str(counts.index[0])
                work = fastballs[fastballs["pitch_type"].astype(str) == primary_code].copy()
                pitch_name = PITCH_NAMES.get(primary_code, primary_code)

        work["month"] = work["game_date"].dt.to_period("M").astype(str)
        grouped = work.groupby("month", sort=True)["release_speed"].agg(["mean", "count"])
        rows = [
            {
                "Period": str(month),
                "Avg Velocity": float(row["mean"]),
                "Pitches": int(row["count"]),
                "Pitch": pitch_name,
            }
            for month, row in grouped.iterrows()
            if pd.notna(row["mean"])
        ]
        if rows and not frame.attrs.get("incomplete"):
            self.db.set_player_stats(
                player_id, "statcast_velocity_R_v4", season, "velocity_history", {"rows": rows}
            )
        return rows

    @staticmethod
    def _pitch_whiff_percent(group: pd.DataFrame) -> float | None:
        if "description" not in group.columns:
            return None
        desc = group["description"].astype(str)
        swings = desc.isin(SWING_DESCRIPTIONS)
        count = int(swings.sum())
        if not count:
            return None
        whiffs = desc.isin(WHIFF_DESCRIPTIONS)
        return float(whiffs.sum() / count * 100)

    @staticmethod
    def _normalize_leaderboard_columns(frame: pd.DataFrame) -> pd.DataFrame:
        """Normalize Savant CSV headers without changing the underlying values."""
        if frame is None or frame.empty:
            return frame
        normalized = frame.copy()
        normalized.columns = [
            str(col).strip().lower().replace(" ", "_").replace("%", "pct")
            for col in normalized.columns
        ]
        return normalized

    def _savant_csv(
        self, url: str, params: dict[str, Any], *, fallback: Any | None = None
    ) -> pd.DataFrame:
        """Fetch an official Savant CSV directly, bypassing pybaseball's cache."""
        def fetch():
            text = sync_get_text(url, params=params)
            frame = self._normalize_leaderboard_columns(pd.read_csv(StringIO(text)))
            if len(frame.columns) < 2 or not frame.columns.is_unique:
                raise ValueError("Invalid Savant CSV headers")
            return frame

        try:
            season = params.get("year") or params.get("max_season") or params.get("endYear") or params.get("seasonEnd")
            ttl = source_ttl_days(season, savant=True) * 86400 if season else 300
            return provider_cache.request(self, "Savant", provider_cache.key(url, params), ttl, fetch).copy()
        except Exception as exc:
            LOGGER.warning("Direct Baseball Savant CSV failed: %s", exc)
            if fallback is None or getattr(exc, "status", None) in {403, 429}:
                raise
            return self._normalize_leaderboard_columns(fallback())

    @provider_cache.sourced("Savant")
    def get_defense(self, player_id: int, season: int, position: str) -> dict[str, Any]:
        """Return Baseball Savant defensive metrics for a fielder.

        OAA is sourced strictly from Baseball Savant's official
        Outs Above Average leaderboard in View=Fielder / All Positions mode.
        Player-page values, pitch-level re-aggregation, Runs Prevented, and
        pybaseball OAA fallbacks are never used as OAA. The numeric value from
        the leaderboard is preserved as a float, including decimal precision.
        """
        ttl_days = source_ttl_days(season, savant=True)
        cache_source = "statcast_defense_v7"
        cached = self.db.get_player_stats(
            player_id, cache_source, season, "defense", ttl_days
        )
        if cached:
            return cached

        result: dict[str, Any] = {}
        sources: list[dict[str, str]] = []
        defense_errors: list[str] = []

        # Canonical OAA source: official Savant OAA leaderboard, View=Fielder,
        # All Positions. Never substitute player pages or another metric.
        oaa_url = "https://baseballsavant.mlb.com/leaderboard/outs_above_average"
        oaa_params: dict[str, Any] = {
            "type": "Fielder",
            "startYear": season,
            "endYear": season,
            "split": "no",
            "team": "",
            "range": "year",
            "min": 1,
            "pos": "",
            "roles": "",
            "viz": "hide",
            "csv": "true",
        }
        try:
            # No fallback by design. If the official leaderboard is unavailable,
            # show OAA as unavailable rather than returning a stale/derived value.
            frame = self._savant_csv(oaa_url, oaa_params, fallback=None)
            row = self._find_player(frame, player_id)
            if row is None:
                defense_errors.append(
                    "Baseball Savant OAA leaderboard: no matching MLBAM player row"
                )
            else:
                raw = row_to_dict(row)
                oaa_value = first_existing(
                    raw,
                    (
                        "outs_above_average",
                        "n_outs_above_average",
                        "oaa",
                    ),
                )
                if oaa_value is None:
                    defense_errors.append(
                        "Baseball Savant OAA leaderboard: response did not contain an OAA column"
                    )
                else:
                    try:
                        # Keep Savant's decimal value; do not round to an integer.
                        result["OAA"] = float(oaa_value)
                    except (TypeError, ValueError):
                        defense_errors.append(
                            f"Baseball Savant OAA leaderboard: invalid OAA value {oaa_value!r}"
                        )

                runs_prevented = first_existing(
                    raw, ("fielding_runs_prevented", "runs_prevented")
                )
                if runs_prevented is not None:
                    try:
                        result["Runs Prevented"] = float(runs_prevented)
                    except (TypeError, ValueError):
                        result["Runs Prevented"] = runs_prevented

                exact_url = f"{oaa_url}?{urlencode(oaa_params)}"
                sources.append(
                    {
                        "name": "Baseball Savant OAA Leaderboard — Fielder / All Positions",
                        "url": exact_url,
                        "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
                    }
                )
        except Exception as exc:
            LOGGER.warning("OAA leaderboard unavailable for %s: %s", player_id, exc)
            defense_errors.append(f"Baseball Savant OAA leaderboard request failed: {exc}")

        # Fielding Run Value remains a separate Savant metric. It is never used
        # to fill or modify OAA.
        frv_url = "https://baseballsavant.mlb.com/leaderboard/fielding-run-value"
        frv_params: dict[str, Any] = {
            "gameType": "Regular",
            "seasonStart": season,
            "seasonEnd": season,
            "type": "fielder",
            "position": 0,
            "minInnings": 0.1,
            "minResults": 1,
            "csv": "true",
        }
        try:
            frame = self._savant_csv(
                frv_url,
                frv_params,
                fallback=lambda: self._pybaseball().statcast_fielding_run_value(
                    season, "ALL", min_inn=1
                ),
            )
            row = self._find_player(frame, player_id)
            if row is not None:
                raw = row_to_dict(row)
                result["Fielding Run Value"] = first_existing(
                    raw,
                    (
                        "fielding_run_value",
                        "total_runs",
                        "fielding_runs",
                        "fielding_run_value_total",
                    ),
                )
                result["Arm Value"] = first_existing(
                    raw,
                    (
                        "arm_runs",
                        "arm",
                        "fielder_throwing_runs",
                        "throwing_runs",
                    ),
                )
                sources.append(
                    {
                        "name": "Baseball Savant Fielding Run Value",
                        "url": f"{frv_url}?{urlencode(frv_params)}",
                        "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
                    }
                )
        except Exception as exc:
            LOGGER.warning("Fielding Run Value unavailable: %s", exc)

        if sources:
            result["_sources"] = sources
        if defense_errors:
            result["_errors"] = defense_errors
        if not defense_errors and any(not key.startswith("_") and value is not None for key, value in result.items()):
            self.db.set_player_stats(
                player_id, cache_source, season, "defense", result
            )
        return result

    @staticmethod
    def _find_player(frame: pd.DataFrame, player_id: int) -> pd.Series | None:
        if frame is None or frame.empty:
            return None
        for col in (
            "player_id",
            "playerid",
            "fielder_id",
            "mlbam_id",
            "id",
            "player_id_2",
        ):
            if col in frame.columns:
                matches = frame[pd.to_numeric(frame[col], errors="coerce") == int(player_id)]
                if not matches.empty:
                    return matches.iloc[0]
        return None

# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
