from __future__ import annotations

import asyncio
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import UTC, datetime
from typing import Any, Callable

import pandas as pd

from database.sqlite_manager import SQLiteManager
from models.player import PlayerBundle, PlayerProfile, season_roles
from services.bref_service import BaseballReferenceService
from services.fangraphs_service import FanGraphsService
from services.freshness import source_ttl_days
from services.mlb_api import MLBApiService
from services.provider_cache import shared_async, sourced, stamp
from services.player_search import search_players
from services.statcast_service import PITCH_NAMES, StatcastService, arsenal, numeric_column, regular_pitches

LOGGER = logging.getLogger(__name__)


_observer = ContextVar("bundle_progress", default=None)


@contextmanager
def observe_bundle(callback):
    """Only the requesting player page receives partial results."""
    token = _observer.set(callback)
    try:
        yield
    finally:
        _observer.reset(token)


class PlayerService:
    """Application-facing player facade.

    Network/pybaseball source failures are isolated so one source does not blank
    the whole player page.
    """

    def __init__(self, db: SQLiteManager, mlb_api: MLBApiService) -> None:
        self.db = db
        self.mlb_api = mlb_api
        self.fangraphs = FanGraphsService(db)
        self.bref = BaseballReferenceService(db)
        self.statcast = StatcastService(db)

    async def search(self, query: str) -> list[dict[str, Any]]:
        return await search_players(self.mlb_api, query)

    async def get_bundle(self, player_id: int, season: int) -> PlayerBundle:
        version = stamp("MLB")
        profile = await shared_async(self, "MLB", ("profile", player_id),
                                     lambda: self.mlb_api.get_player_profile(player_id))
        if profile.id != player_id or version != stamp("MLB"):
            raise ValueError("The requested MLB player changed during loading")
        self.db.upsert_player(player_id, asdict(profile))

        async def load_stat(group):
            return await shared_async(
                self, "MLB", ("season", player_id, season, group, "R"),
                lambda: self.mlb_api.get_player_season_stats(player_id, season, group),
            )

        groups = {"batter": "hitting", "pitcher": "pitching"}
        requested = tuple(groups) if profile.is_two_way else season_roles(profile.position)
        results = await asyncio.gather(*(load_stat(groups[r]) for r in requested), return_exceptions=True)
        stats, errors = {}, []
        for role, result in zip(requested, results, strict=True):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, Exception):
                errors.append(f"MLB basic stats ({groups[role]}): {result}")
            elif result:
                stats[role] = result
        roles = season_roles(profile.position, hitting="batter" in stats, pitching="pitcher" in stats)
        bundles = [
            PlayerBundle(profile=replace(profile, active_role=role) if profile.is_two_way else profile,
                         season=season, basic=stats.get(role, {}), errors=errors.copy())
            for role in roles
        ]
        await asyncio.gather(*(self._load_role(b, _observer.get() if i == 0 else None)
                               for i, b in enumerate(bundles)))
        if len(bundles) == 2:
            bundles[0].alternate_role = bundles[1]
        return bundles[0]

    async def _load_role(self, bundle: PlayerBundle, callback: Callable | None) -> None:
        profile = bundle.profile
        player_id, season = profile.id, bundle.season
        pitcher = profile.is_pitcher

        # pybaseball functions are blocking. Offload each source to a thread.
        tasks: list[tuple[str, Callable[[], Any]]] = []
        if pitcher:
            tasks.extend(
                [
                    (
                        "fangraphs",
                        lambda: self.fangraphs.get_pitcher(
                            player_id, profile.full_name, season
                        ),
                    ),
                    ("bref", lambda: self.bref.get_bwar(player_id, season, True, profile.full_name)),
                    (
                        "statcast",
                        lambda: self.statcast.get_pitcher_metrics(player_id, season),
                    ),
                    (
                        "pitch_table",
                        lambda: self.statcast.get_pitch_arsenal(player_id, season),
                    ),
                    (
                        "history",
                        lambda: self.fangraphs.get_history(
                            player_id,
                            profile.full_name,
                            max(2002, season - 5),
                            season,
                            True,
                        ),
                    ),
                    (
                        "velocity_history",
                        lambda: self.statcast.get_velocity_history(player_id, season),
                    ),
                ]
            )
        else:
            tasks.extend(
                [
                    (
                        "fangraphs",
                        lambda: self.fangraphs.get_batter(
                            player_id, profile.full_name, season
                        ),
                    ),
                    ("bref", lambda: self.bref.get_bwar(player_id, season, False, profile.full_name)),
                    (
                        "statcast",
                        lambda: self.statcast.get_batter_metrics(player_id, season),
                    ),
                    (
                        "defense",
                        lambda: self.statcast.get_defense(
                            player_id, season, profile.position
                        ),
                    ),
                    (
                        "history",
                        lambda: self.fangraphs.get_history(
                            player_id,
                            profile.full_name,
                            max(2002, season - 5),
                            season,
                            False,
                        ),
                    ),
                ]
            )

        states = {name: "loading" for name, _ in tasks}
        states["MLB"] = "failed" if bundle.errors else "ok" if bundle.basic else "empty"

        def publish():
            if callback:
                callback(season, deepcopy(bundle), states.copy())

        async def fetch(name, func):
            try:
                result = await asyncio.to_thread(func)
            except Exception as exc:
                LOGGER.warning("Source %s failed for player %s: %s", name, player_id, exc)
                bundle.errors.append(f"{name}: {exc}")
                states[name] = "failed"
            else:
                setattr(bundle, name, result)
                errors = result.get("_errors", []) if isinstance(result, dict) else []
                bundle.errors.extend(f"{name}: {message}" for message in errors if message)
                states[name] = "partial" if errors else "ok" if result else "empty"
            publish()

        publish()
        await asyncio.gather(*(fetch(name, func) for name, func in tasks))

    def get_fangraphs_trend(
        self,
        player_id: int,
        full_name: str,
        season: int,
        pitcher: bool,
        period: str,
    ) -> list[dict[str, Any]]:
        """Load FanGraphs WAR/wRC+ trend data for the requested granularity."""
        return self.fangraphs.get_period_history(
            player_id, full_name, season, pitcher, period
        )

    def get_pitch_change(self, player_id: int, season: int, cutoff: str,
                         cadence: str, allow_download: bool = False) -> dict[str, Any]:
        """Reuse the same season frame; never implicitly backfill missing raw history."""
        from services.pitch_change import analyze_change
        start, end = self.statcast.season_dates(season)
        try:
            frame = self.statcast.pitcher_frame(player_id, season, allow_download=allow_download)
        except LookupError:
            return dict(status='cache_miss', player_id=player_id, season=season,
                        cutoff=cutoff, cadence=cadence, pitches=[], start=start, end=end)
        result = analyze_change(frame, player_id, season, cutoff, cadence)
        result.update(start=start, end=end, source='Baseball Savant / pybaseball')
        return result

    def get_pitch_analysis(self, player_id: int, season: int) -> dict[str, Any]:
        """On-demand analysis: only summaries leave the service boundary."""
        from services.pitch_analysis import analyze_pitches
        return analyze_pitches(self.statcast.pitcher_frame(player_id, season), player_id, season)

    @sourced("Savant")
    def get_pitcher_statcast_period(
        self, player_id: int, season: int, period: str
    ) -> dict[str, Any]:
        """Return pitcher Statcast metrics/arsenal for year, latest month or latest day.

        Monthly and Daily are anchored to the pitcher's latest Statcast appearance in
        the selected season, so an off-day does not produce an artificial empty panel.
        Exact period aggregates are calculated from Baseball Savant pitch-level rows.
        """
        period = period.lower().strip()
        if period not in {"yearly", "monthly", "daily"}:
            raise ValueError(f"Unsupported Statcast period: {period}")

        if period == "yearly":
            return {
                "period": "yearly",
                "label": str(season),
                "statcast": self.statcast.get_pitcher_metrics(player_id, season),
                "pitch_table": self.statcast.get_pitch_arsenal(player_id, season),
                "velocity_history": self.statcast.get_velocity_history(player_id, season),
            }

        cache_group = f"pitcher_period_{period}"
        cached = self.db.get_player_stats(
            player_id,
            "statcast_pitcher_period_R_v2",
            season,
            cache_group,
            source_ttl_days(season, savant=True),
        )
        if cached:
            return cached

        pb = self.statcast._pybaseball()
        start, end = self.statcast.season_dates(season)
        frame = (self.statcast.pitcher_frame(player_id, season) if hasattr(self.statcast, "pitcher_frame")
                 else regular_pitches(pb.statcast_pitcher(start, end, int(player_id)), player_id, season))
        if frame is None or frame.empty:
            return {
                "period": period,
                "label": "No Statcast appearances",
                "statcast": {},
                "pitch_table": [],
                "velocity_history": [],
            }

        work = frame.copy()
        work["game_date"] = pd.to_datetime(work.get("game_date"), errors="coerce")
        work = work.dropna(subset=["game_date"])
        if work.empty:
            return {
                "period": period,
                "label": "No dated Statcast appearances",
                "statcast": {},
                "pitch_table": [],
                "velocity_history": [],
            }

        latest = work["game_date"].max()
        if period == "monthly":
            filtered = work[
                (work["game_date"].dt.year == int(latest.year))
                & (work["game_date"].dt.month == int(latest.month))
            ].copy()
            label = latest.strftime("%Y-%m")
        else:
            filtered = work[work["game_date"].dt.normalize() == latest.normalize()].copy()
            label = latest.strftime("%Y-%m-%d")

        statcast = self.statcast._aggregate_pitcher(filtered)
        statcast["_source"] = {
            "name": "Baseball Savant Statcast pitch-level data",
            "url": "https://baseballsavant.mlb.com/statcast_search",
            "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        statcast["_period"] = label

        pitch_table = arsenal(filtered)
        velocity_history = self._velocity_from_frame(filtered, period)
        result = {
            "period": period,
            "label": label,
            "statcast": statcast,
            "pitch_table": pitch_table,
            "velocity_history": velocity_history,
        }
        if frame.attrs.get("incomplete"):
            return result
        self.db.set_player_stats(
            player_id,
            "statcast_pitcher_period_R_v2",
            season,
            cache_group,
            result,
        )
        return result

    @staticmethod
    def _velocity_from_frame(frame: pd.DataFrame, period: str) -> list[dict[str, Any]]:
        if frame is None or frame.empty or "release_speed" not in frame.columns:
            return []
        work = frame.copy()
        work["release_speed"] = pd.to_numeric(work["release_speed"], errors="coerce")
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

        if period == "monthly":
            work["period_key"] = work["game_date"].dt.strftime("%m-%d")
        else:
            work["period_key"] = work["game_date"].dt.strftime("%Y-%m-%d")
        grouped = work.groupby("period_key", sort=True)["release_speed"].agg(["mean", "count"])
        return [
            {
                "Period": str(key),
                "Avg Velocity": float(row["mean"]),
                "Pitches": int(row["count"]),
                "Pitch": pitch_name,
            }
            for key, row in grouped.iterrows()
            if pd.notna(row["mean"])
        ]

# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
