from __future__ import annotations

import importlib
import json
import logging
import re
import unicodedata
from calendar import monthrange
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlencode

import pandas as pd

from database.sqlite_manager import SQLiteManager
from services.base_http import HttpError, sync_get_json
from services import provider_cache
from services.dataframe_utils import first_existing, row_to_dict
from services.freshness import source_ttl_days
from services.stat_rules import FG_IDS, MLB_IDS, WRC_PLUS, finite, metric, player_rows, points, scoped, season_row

LOGGER = logging.getLogger(__name__)
FG_LEADERS_URL = "https://www.fangraphs.com/api/leaders/major-league/data"
FG_GAME_LOG_URL = "https://www.fangraphs.com/api/players/game-log"
FG_USER_AGENT = "okhttp/4.12.0"
FG_CACHE_SOURCE = "fangraphs_v7"
CURRENT_FG_TTL_MINUTES = 5
DAILY_TREND_GAME_LIMIT = 14


class FanGraphsService:
    """FanGraphs JSON adapter with current-season and period trend support.

    The FanGraphs site currently permits the mobile-app HTTP client while generic
    clients can be challenged by Cloudflare. All direct FanGraphs calls therefore
    use the mobile-app User-Agent, and current-season summary/trend data is cached
    for only a few minutes.
    """

    def __init__(self, db: SQLiteManager) -> None:
        self.db = db
        self._id_epoch = provider_cache.stamp("FanGraphs")
        self._ids: dict[int, int] = {}

    @property
    def _fg_id_cache(self):
        epoch = provider_cache.stamp("FanGraphs")
        if self._id_epoch != epoch:
            self._ids = {}
            self._id_epoch = epoch
        return self._ids

    @staticmethod
    def _pybaseball() -> Any:
        try:
            return importlib.import_module("pybaseball")
        except ImportError as exc:
            raise RuntimeError(
                "pybaseball is not installed. Run install.bat or pip install -r requirements.txt"
            ) from exc

    @staticmethod
    def _normalize_name(value: str) -> str:
        folded = unicodedata.normalize("NFKD", value)
        asciiish = "".join(ch for ch in folded if not unicodedata.combining(ch))
        return "".join(ch.casefold() for ch in asciiish if ch.isalnum())

    @staticmethod
    def _pct(value: Any) -> Any:
        return points(value, unit="fraction")

    @staticmethod
    def _cache_ttl_days(season: int) -> float:
        if int(season) == date.today().year:
            return CURRENT_FG_TTL_MINUTES / (24.0 * 60.0)
        return source_ttl_days(season)

    @staticmethod
    def _api_params(
        start: int,
        end: int,
        pitcher: bool,
        *,
        start_date: str = "",
        end_date: str = "",
        ind: int = 1,
    ) -> dict[str, Any]:
        custom_range = bool(start_date or end_date)
        return {
            "age": "",
            "pos": "all",
            "stats": "pit" if pitcher else "bat",
            "lg": "all",
            "qual": "0",
            "season": end,
            "season1": start,
            "startdate": start_date,
            "enddate": end_date,
            "month": "1000" if custom_range else "0",
            "team": "0",
            "pageitems": "10000",
            "pagenum": "1",
            "ind": str(ind),
            "rost": "0",
            "players": "",
            "type": "8",
            "postseason": "",
            "sortdir": "default",
            "sortstat": "WAR",
        }

    @staticmethod
    def _request_json(url: str, params: dict[str, Any]) -> dict[str, Any]:
        # The shared provider cache owns 429 cooldowns; avoid a second request.
        return sync_get_json(url, params=params, user_agent=FG_USER_AGENT, retry_rate_limit=False)

    def _leaderboard_url(
        self,
        start: int,
        end: int,
        pitcher: bool,
        *,
        start_date: str = "",
        end_date: str = "",
        ind: int = 1,
    ) -> str:
        params = self._api_params(
            start,
            end,
            pitcher,
            start_date=start_date,
            end_date=end_date,
            ind=ind,
        )
        return f"{FG_LEADERS_URL}?{urlencode(params)}"

    def _fetch_api(
        self,
        start: int,
        end: int,
        pitcher: bool,
        *,
        start_date: str = "",
        end_date: str = "",
        ind: int = 1,
    ) -> pd.DataFrame:
        params = self._api_params(
            start,
            end,
            pitcher,
            start_date=start_date,
            end_date=end_date,
            ind=ind,
        )
        def fetch():
            payload = self._request_json(FG_LEADERS_URL, params)
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                raise HttpError("Malformed FanGraphs leaderboard")
            frame = pd.DataFrame(payload["data"])
            if not frame.empty and not set(frame).intersection((*FG_IDS, *MLB_IDS, "Name", "PlayerName")):
                raise HttpError("Missing FanGraphs identity columns")
            return frame

        return provider_cache.request(
            self, "FanGraphs", provider_cache.key(FG_LEADERS_URL, params),
            min(300, self._cache_ttl_days(end) * 86400), fetch, limit=16,
        ).copy()

    @provider_cache.sourced("FanGraphs")
    def get_team_stint_war(self, fg_team_id: int, season: int, pitcher: bool) -> dict:
        """Team-filtered player leaderboard, never the default MLB-wide total."""
        if not 1 <= fg_team_id <= 30:
            return {"rows": {}, "as_of": ""}
        params = self._api_params(season, season, pitcher)
        params.update(team=str(fg_team_id), pageitems="250")

        def fetch():
            payload = self._request_json(FG_LEADERS_URL, params)
            rows = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(rows, list) or payload.get("totalCount") != len(rows):
                raise HttpError("Incomplete FanGraphs team leaderboard")
            out, duplicates = {}, set()
            for row in rows:
                if (not isinstance(row, dict) or finite(row.get("teamid")) != fg_team_id
                        or finite(row.get("Season")) != season):
                    continue
                pid = finite(row.get("xMLBAMID"))
                # Zero-PA pitchers returned by the hitters endpoint do not count.
                # A pitcher can have 0 IP and still have faced batters.
                if (pid is None or not pid.is_integer() or pid <= 0
                        or (not pitcher and (finite(row.get("PA")) or 0) <= 0)):
                    continue
                pid = int(pid)
                if pid in out:
                    duplicates.add(pid)
                else:
                    out[pid] = finite(row.get("WAR"))
            return {"rows": {pid: war for pid, war in out.items() if pid not in duplicates and war is not None},
                    "as_of": datetime.now(UTC).date().isoformat()}

        return provider_cache.request(
            self, "FanGraphs", provider_cache.key(FG_LEADERS_URL, params),
            self._cache_ttl_days(season) * 86400, fetch, limit=32,
        )

    def _fangraphs_id(self, player_id: int) -> int | None:
        """Best-effort Chadwick lookup used only after direct MLBAM matching."""
        cached = self._fg_id_cache.get(int(player_id))
        if cached is not None:
            return cached
        try:
            pb = self._pybaseball()
            frame = pb.playerid_reverse_lookup([int(player_id)], key_type="mlbam")
            if frame is None or frame.empty:
                return None
            if "key_mlbam" in frame:
                frame = frame[pd.to_numeric(frame.key_mlbam, errors="coerce").eq(player_id)]
            keys = pd.to_numeric(frame["key_fangraphs"], errors="coerce").dropna().unique()
            if len(keys) == 1 and keys[0] > 0 and float(keys[0]).is_integer():
                return int(keys[0])
            return None
        except Exception as exc:
            LOGGER.info("FanGraphs ID lookup unavailable for %s: %s", player_id, exc)
            return None

    @provider_cache.guarded_write
    def _remember_fangraphs_id(self, player_id: int, raw: dict[str, Any]) -> None:
        for key in ("playerid", "IDfg", "PlayerId"):
            value = raw.get(key)
            try:
                if value is not None and str(value).strip():
                    key_id = float(value)
                    if key_id.is_integer() and key_id > 0:
                        self._fg_id_cache.setdefault(int(player_id), int(key_id))
                    return
            except (TypeError, ValueError):
                continue

    def _find_player_row(
        self, frame: pd.DataFrame, player_id: int, full_name: str
    ) -> pd.Series | None:
        return season_row(self._filter_player_rows(frame, player_id, full_name))

    def _filter_player_rows(
        self, frame: pd.DataFrame, player_id: int, full_name: str
    ) -> pd.DataFrame:
        if frame is None or frame.empty:
            return pd.DataFrame()
        rows = player_rows(frame, player_id, full_name, FG_IDS, self._fangraphs_id,
                           self.db, self._fg_id_cache.get(int(player_id)))
        for col in FG_IDS:
            if col in rows:
                ids = set(pd.to_numeric(rows[col], errors="coerce").dropna())
                if any(pid != player_id and fg in ids for pid, fg in self._fg_id_cache.items()):
                    return rows.iloc[:0]
        return rows

    def _season_frame(self, season: int, pitcher: bool) -> pd.DataFrame:
        try:
            frame = self._fetch_api(season, season, pitcher)
            if frame is not None and not frame.empty:
                return frame
        except Exception as exc:
            if getattr(exc, "status", None) in {403, 429}:
                raise
            LOGGER.warning("Direct FanGraphs API failed: %s", exc)

        pb = self._pybaseball()
        func = pb.pitching_stats if pitcher else pb.batting_stats
        return func(season, season, qual=0, ind=1)

    @staticmethod
    def _has_metrics(result: dict[str, Any]) -> bool:
        return any(
            value is not None
            for key, value in result.items()
            if not key.startswith("_")
        )

    @provider_cache.sourced("FanGraphs")
    def get_batter(self, player_id: int, full_name: str, season: int) -> dict[str, Any]:
        cached = self.db.get_player_stats(
            player_id,
            FG_CACHE_SOURCE,
            season,
            "batter",
            self._cache_ttl_days(season),
        )
        if cached:
            return cached
        frame = scoped(self._season_frame(season, False), season, False)
        row = self._find_player_row(frame, player_id, full_name)
        if row is None:
            return {}
        raw = row_to_dict(row)
        self._remember_fangraphs_id(player_id, raw)
        result = {
            "fWAR": metric(raw, ("WAR",)),
            "wRC+": metric(raw, WRC_PLUS),
            "OPS": first_existing(raw, ("OPS",)),
            "ISO": first_existing(raw, ("ISO",)),
            "BABIP": first_existing(raw, ("BABIP",)),
            "BB%": self._pct(first_existing(raw, ("BB%", "BB_pct"))),
            "K%": self._pct(first_existing(raw, ("K%", "K_pct"))),
            "wOBA": first_existing(raw, ("wOBA",)),
            "AVG": first_existing(raw, ("AVG",)),
            "OBP": first_existing(raw, ("OBP",)),
            "SLG": first_existing(raw, ("SLG",)),
            "PA": first_existing(raw, ("PA",)),
            "HR": first_existing(raw, ("HR",)),
            "RBI": first_existing(raw, ("RBI",)),
            "SB": first_existing(raw, ("SB",)),
            "_status": "ok",
            "_source": {
                "name": "FanGraphs Major League Leaderboards",
                "url": self._leaderboard_url(season, season, False),
                "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
            },
        }
        if self._has_metrics(result):
            self.db.set_player_stats(player_id, FG_CACHE_SOURCE, season, "batter", result)
        return result

    @provider_cache.sourced("FanGraphs")
    def get_pitcher(self, player_id: int, full_name: str, season: int) -> dict[str, Any]:
        cached = self.db.get_player_stats(
            player_id,
            FG_CACHE_SOURCE,
            season,
            "pitcher",
            self._cache_ttl_days(season),
        )
        if cached:
            return cached
        frame = scoped(self._season_frame(season, True), season, True)
        row = self._find_player_row(frame, player_id, full_name)
        if row is None:
            return {}
        raw = row_to_dict(row)
        self._remember_fangraphs_id(player_id, raw)
        result = {
            "fWAR": metric(raw, ("WAR",)),
            "ERA": first_existing(raw, ("ERA",)),
            "FIP": first_existing(raw, ("FIP",)),
            "xFIP": first_existing(raw, ("xFIP",)),
            "WHIP": first_existing(raw, ("WHIP",)),
            "K%": self._pct(first_existing(raw, ("K%", "K_pct"))),
            "BB%": self._pct(first_existing(raw, ("BB%", "BB_pct"))),
            "_status": "ok",
            "_source": {
                "name": "FanGraphs Major League Leaderboards",
                "url": self._leaderboard_url(season, season, True),
                "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
            },
        }
        if self._has_metrics(result):
            self.db.set_player_stats(player_id, FG_CACHE_SOURCE, season, "pitcher", result)
        return result

    @provider_cache.sourced("FanGraphs")
    def get_history(
        self,
        player_id: int,
        full_name: str,
        start_season: int,
        end_season: int,
        pitcher: bool,
    ) -> list[dict[str, Any]]:
        role = f"{'pitcher' if pitcher else 'batter'}_history:R:{start_season}:{end_season}"
        cached = self.db.get_player_stats(
            player_id,
            FG_CACHE_SOURCE,
            end_season,
            role,
            self._cache_ttl_days(end_season),
        )
        if cached and isinstance(cached.get("rows"), list) and cached["rows"]:
            return cached["rows"]

        frame = pd.DataFrame()
        try:
            direct = self._fetch_api(start_season, end_season, pitcher)
            if direct is not None and not direct.empty and any(
                col in direct.columns for col in ("Season", "season")
            ):
                frame = direct
        except Exception as exc:
            if getattr(exc, "status", None) in {403, 429}:
                raise
            LOGGER.warning("Direct FanGraphs history API failed: %s", exc)

        filtered = self._filter_player_rows(scoped(frame, pitcher=pitcher), player_id, full_name)
        if frame.empty:
            try:
                pb = self._pybaseball()
                func = pb.pitching_stats if pitcher else pb.batting_stats
                fallback = func(start_season, end_season, qual=0, ind=1)
                filtered = self._filter_player_rows(scoped(fallback, pitcher=pitcher), player_id, full_name)
            except Exception as exc:
                LOGGER.warning("pybaseball FanGraphs history failed: %s", exc)
                return []

        final_rows = []
        for year in range(start_season, end_season + 1):
            if not {"Season", "season"}.intersection(filtered.columns):
                break
            row = season_row(scoped(filtered, year, pitcher))
            if row is None:
                continue
            raw = row_to_dict(row)
            self._remember_fangraphs_id(player_id, raw)
            final_rows.append({
                "Season": year,
                "WAR": metric(raw, ("WAR",)),
                "wRC+": metric(raw, WRC_PLUS) if not pitcher else None,
                "K%": metric(raw, ("K%", "K_pct"), self._pct),
                "BB%": metric(raw, ("BB%", "BB_pct"), self._pct),
                "ERA": metric(raw, ("ERA",)) if pitcher else None,
                "SwStr%": metric(raw, ("SwStr%", "SwStr_pct"), self._pct),
            })
        if final_rows:
            self.db.set_player_stats(
                player_id,
                FG_CACHE_SOURCE,
                end_season,
                role,
                {"rows": final_rows},
            )
        return final_rows

    def _resolve_fangraphs_id(
        self, player_id: int, full_name: str, season: int, pitcher: bool
    ) -> int | None:
        cached = self._fg_id_cache.get(int(player_id))
        if cached is not None:
            return cached
        try:
            frame = scoped(self._fetch_api(season, season, pitcher), season, pitcher)
            row = self._find_player_row(frame, player_id, full_name)
            if row is not None:
                raw = row_to_dict(row)
                self._remember_fangraphs_id(player_id, raw)
                cached = self._fg_id_cache.get(int(player_id))
                if cached is not None:
                    return cached
        except Exception as exc:
            LOGGER.info("Could not resolve FanGraphs ID directly: %s", exc)
        return self._fangraphs_id(player_id)

    def _game_log_frame(
        self, player_id: int, full_name: str, season: int, pitcher: bool
    ) -> pd.DataFrame:
        fg_id = self._resolve_fangraphs_id(player_id, full_name, season, pitcher)
        if fg_id is None:
            return pd.DataFrame()
        params = {
            "playerid": str(fg_id),
            "position": "P" if pitcher else "",
            "type": "0",
            "gds": "",
            "gde": "",
            "season": str(season),
        }
        payload = self._request_json(FG_GAME_LOG_URL, params)
        rows = payload.get("mlb", [])
        return pd.DataFrame(rows if isinstance(rows, list) else [])

    @staticmethod
    def _extract_date(value: Any) -> date | None:
        text = re.sub(r"<[^>]+>", "", str(value or "")).strip()
        if not text:
            return None
        match = re.search(r"\d{4}-\d{2}-\d{2}", text)
        if match:
            try:
                return date.fromisoformat(match.group(0))
            except ValueError:
                return None
        try:
            parsed = pd.to_datetime(text, errors="raise")
            return parsed.date()
        except Exception:
            return None

    def _game_dates(
        self, player_id: int, full_name: str, season: int, pitcher: bool
    ) -> list[date]:
        frame = self._game_log_frame(player_id, full_name, season, pitcher)
        if frame.empty:
            return []
        date_col = next(
            (col for col in ("Date", "gamedate", "GameDate", "game_date") if col in frame.columns),
            None,
        )
        if date_col is None:
            return []
        values = {
            parsed
            for parsed in (self._extract_date(value) for value in frame[date_col].tolist())
            if parsed is not None and parsed.year == int(season)
        }
        return sorted(values)

    def _range_row(
        self,
        player_id: int,
        full_name: str,
        season: int,
        pitcher: bool,
        start_date: date,
        end_date: date,
    ) -> dict[str, Any] | None:
        frame = self._fetch_api(
            season,
            season,
            pitcher,
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            ind=0,
        )
        frame = scoped(frame, season, pitcher)
        row = self._find_player_row(frame, player_id, full_name)
        if row is None:
            return None
        raw = row_to_dict(row)
        self._remember_fangraphs_id(player_id, raw)
        return {
            "WAR": metric(raw, ("WAR",)),
            "wRC+": metric(raw, WRC_PLUS),
        }

    def _monthly_history(
        self, player_id: int, full_name: str, season: int, pitcher: bool
    ) -> list[dict[str, Any]]:
        today = date.today()
        end_limit = today if int(season) == today.year else date(int(season), 10, 31)
        first = date(int(season), 3, 1)
        if end_limit < first:
            return []

        rows: list[dict[str, Any]] = []
        cursor = first
        while cursor <= end_limit:
            last_day = monthrange(cursor.year, cursor.month)[1]
            month_end = min(date(cursor.year, cursor.month, last_day), end_limit)
            try:
                metrics = self._range_row(
                    player_id,
                    full_name,
                    season,
                    pitcher,
                    cursor,
                    month_end,
                )
            except Exception as exc:
                LOGGER.warning("FanGraphs monthly trend failed for %s: %s", cursor, exc)
                metrics = None
            if metrics and any(value is not None for value in metrics.values()):
                rows.append({"Period": cursor.strftime("%Y-%m"), **metrics})
            if cursor.month == 12:
                cursor = date(cursor.year + 1, 1, 1)
            else:
                cursor = date(cursor.year, cursor.month + 1, 1)
        return rows

    def _daily_history(
        self, player_id: int, full_name: str, season: int, pitcher: bool
    ) -> list[dict[str, Any]]:
        dates = self._game_dates(player_id, full_name, season, pitcher)
        dates = dates[-DAILY_TREND_GAME_LIMIT:]
        rows: list[dict[str, Any]] = []
        for game_date in dates:
            try:
                metrics = self._range_row(
                    player_id,
                    full_name,
                    season,
                    pitcher,
                    game_date,
                    game_date,
                )
            except Exception as exc:
                LOGGER.warning("FanGraphs daily trend failed for %s: %s", game_date, exc)
                metrics = None
            if metrics and any(value is not None for value in metrics.values()):
                rows.append({"Period": game_date.isoformat(), **metrics})
        return rows

    @provider_cache.sourced("FanGraphs")
    def get_period_history(
        self,
        player_id: int,
        full_name: str,
        season: int,
        pitcher: bool,
        period: str,
    ) -> list[dict[str, Any]]:
        """Return FanGraphs WAR/wRC+ grouped by year, month, or recent game-day.

        Daily mode is intentionally bounded to the most recent 14 games because
        FanGraphs exposes exact daily WAR through date-range leaderboard queries,
        not in its normal game-log payload. The bounded window avoids turning one
        chart click into a full-season crawl.
        """
        normalized = period.strip().lower()
        if normalized == "yearly":
            start, end = max(2002, int(season) - 5), int(season)
            history = self.get_history(player_id, full_name, start, end, pitcher)
            return [{**row, "Period": str(int(year))} for row in history
                    if (year := finite(row.get("Season"))) is not None
                    and year.is_integer() and start <= year <= end]
        if normalized not in {"monthly", "daily"}:
            raise ValueError(f"Unsupported FanGraphs trend period: {period}")

        role = f"{'pitcher' if pitcher else 'batter'}_trend_{normalized}"
        cached = self.db.get_player_stats(
            player_id,
            FG_CACHE_SOURCE,
            int(season),
            role,
            self._cache_ttl_days(int(season)),
        )
        if cached and isinstance(cached.get("rows"), list) and cached["rows"]:
            return cached["rows"]

        if normalized == "monthly":
            rows = self._monthly_history(player_id, full_name, season, pitcher)
        else:
            rows = self._daily_history(player_id, full_name, season, pitcher)

        if rows:
            self.db.set_player_stats(
                player_id,
                FG_CACHE_SOURCE,
                int(season),
                role,
                {"rows": rows},
            )
        return rows
