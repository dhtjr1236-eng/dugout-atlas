from __future__ import annotations

from config.i18n import tr, tr_list
from services.stat_rules import metric, scoped
from services.provider_cache import sourced, stamp, snapshot, request, key as request_key

import asyncio
import logging
import math
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlencode

LOGGER = logging.getLogger(__name__)
PLATOON_CACHE_SOURCE = "fangraphs_platoon_v3"
FANGRAPHS_SPLIT_MONTHS = {"left": "13", "right": "14"}
MLB_SPLIT_CODES = {"left": "vl", "right": "vr"}


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip().replace(",", "")
        if not value or value in {"—", "-", "--", "---", "- - -"}:
            return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _extract_metrics(raw: dict[str, Any]) -> dict[str, float | None]:
    aliases = {
        "AVG": ("AVG", "avg", "batting_average"),
        "OBP": ("OBP", "obp", "on_base_percentage"),
        "SLG": ("SLG", "slg", "slugging_percentage"),
        "OPS": ("OPS", "ops", "on_base_plus_slugging"),
        "wRC+": ("wRC+", "wRC_plus", "wrc_plus", "wrcplus"),
    }
    result = {key: metric(raw, names, _safe_float) for key, names in aliases.items()}
    if result["OPS"] is None and result["OBP"] is not None and result["SLG"] is not None:
        result["OPS"] = float(result["OBP"] + result["SLG"])
    return result


def _merge_missing(primary: dict[str, Any], fallback: dict[str, Any]) -> dict[str, Any]:
    merged = dict(primary)
    for key in ("AVG", "OBP", "SLG", "OPS", "wRC+"):
        if merged.get(key) is None and fallback.get(key) is not None:
            merged[key] = fallback[key]
    if merged.get("OPS") is None and merged.get("OBP") is not None and merged.get("SLG") is not None:
        merged["OPS"] = float(merged["OBP"] + merged["SLG"])
    return merged


def _choose_default_season(seasons: list[int], current_year: int | None = None) -> int:
    year = int(current_year or date.today().year)
    valid = sorted({int(item) for item in seasons if int(item) > 0}, reverse=True)
    if year in valid:
        return year
    return valid[0] if valid else year


def _format_rate(value: Any, *, wrc: bool = False) -> str:
    number = _safe_float(value)
    if number is None:
        return "—"
    if wrc:
        return f"{number:.0f}" if abs(number - round(number)) < 0.05 else f"{number:.1f}"
    return f"{number:.3f}"


def _extract_years(payload: dict[str, Any]) -> set[int]:
    years: set[int] = set()
    for bucket in payload.get("stats", []) or []:
        for split in bucket.get("splits", []) or []:
            raw = split.get("season")
            try:
                years.add(int(raw))
            except (TypeError, ValueError):
                continue
    return years


async def _available_player_seasons(player_id: int) -> list[int]:
    from config.settings import SETTINGS
    from services.base_http import async_get_json

    base = SETTINGS.mlb_api_base.rstrip("/")

    async def fetch(group: str) -> dict[str, Any]:
        return await async_get_json(
            f"{base}/v1/people/{int(player_id)}/stats",
            params={"stats": "yearByYear", "group": group, "gameType": "R"},
        )

    responses = await asyncio.gather(fetch("hitting"), fetch("pitching"), return_exceptions=True)
    years: set[int] = set()
    for response in responses:
        if isinstance(response, Exception):
            LOGGER.info("선수 시즌 목록 조회 일부 실패 player_id=%s: %s", player_id, response)
            continue
        years.update(_extract_years(response))
    if not years:
        years.add(date.today().year)
    return sorted(years, reverse=True)


def _fetch_fangraphs_split(
    service: Any,
    player_id: int,
    full_name: str,
    season: int,
    pitcher: bool,
    month: str,
) -> tuple[dict[str, Any], str]:
    import pandas as pd

    from services.dataframe_utils import row_to_dict
    from services.fangraphs_service import FG_LEADERS_URL

    params = service._api_params(int(season), int(season), bool(pitcher))
    params["month"] = str(month)
    def fetch():
        payload = service._request_json(FG_LEADERS_URL, params)
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError("Invalid FanGraphs split response")
        return pd.DataFrame(payload["data"])

    frame = request(service, "FanGraphs", request_key(FG_LEADERS_URL, params), 300, fetch, limit=16)
    row = service._find_player_row(scoped(frame, season, pitcher), int(player_id), full_name)
    if row is None:
        return {}, f"{FG_LEADERS_URL}?{urlencode(params)}"
    raw = row_to_dict(row)
    return _extract_metrics(raw), f"{FG_LEADERS_URL}?{urlencode(params)}"


def _fetch_mlb_split(
    player_id: int,
    season: int,
    pitcher: bool,
    sit_code: str,
) -> tuple[dict[str, Any], str]:
    from config.settings import SETTINGS
    from services.base_http import sync_get_json
    from services.mlb_api import season_stat

    group = "pitching" if pitcher else "hitting"
    url = f"{SETTINGS.mlb_api_base.rstrip('/')}/v1/people/{int(player_id)}/stats"
    params = {
        "stats": "statSplits",
        "group": group,
        "gameType": "R",
        "sitCodes": sit_code,
        "season": int(season),
    }
    payload = sync_get_json(url, params=params)
    stat = season_stat(payload, int(player_id), int(season), group, sit_code)
    return (_extract_metrics(stat) if stat else {}), f"{url}?{urlencode(params)}"


@sourced("FanGraphs", "MLB")
def get_platoon_splits(
    service: Any,
    player_id: int,
    full_name: str,
    season: int,
    pitcher: bool,
) -> dict[str, Any]:
    role = "pitcher" if pitcher else "batter"
    cached = service.db.get_player_stats(
        int(player_id),
        PLATOON_CACHE_SOURCE,
        int(season),
        role,
        service._cache_ttl_days(int(season)),
    )
    if cached:
        return cached

    labels = (
        {"left": "vs LHB", "right": "vs RHB"}
        if pitcher
        else {"left": "vs LHP", "right": "vs RHP"}
    )
    result: dict[str, Any] = {}
    sources: list[dict[str, str]] = []
    errors: list[str] = []

    for side in ("left", "right"):
        fg_metrics: dict[str, Any] = {}
        fg_url = ""
        try:
            fg_metrics, fg_url = _fetch_fangraphs_split(
                service,
                int(player_id),
                full_name,
                int(season),
                bool(pitcher),
                FANGRAPHS_SPLIT_MONTHS[side],
            )
        except Exception as exc:
            errors.append(f"FanGraphs {labels[side]}: {exc}")
            LOGGER.info("FanGraphs platoon split failed player=%s season=%s side=%s: %s", player_id, season, side, exc)

        mlb_metrics: dict[str, Any] = {}
        mlb_url = ""
        if not all(fg_metrics.get(key) is not None for key in ("AVG", "OBP", "SLG", "OPS")):
            try:
                mlb_metrics, mlb_url = _fetch_mlb_split(
                    int(player_id), int(season), bool(pitcher), MLB_SPLIT_CODES[side]
                )
            except Exception as exc:
                errors.append(f"MLB {labels[side]}: {exc}")
                LOGGER.info("MLB platoon split failed player=%s season=%s side=%s: %s", player_id, season, side, exc)

        merged = _merge_missing(fg_metrics, mlb_metrics)
        merged["label"] = labels[side]
        result[side] = merged
        if fg_url:
            sources.append(
                {
                    "name": f"FanGraphs Platoon Split — {labels[side]}",
                    "url": fg_url,
                    "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
                }
            )
        if mlb_url:
            sources.append(
                {
                    "name": f"MLB Stats API Platoon Split — {labels[side]}",
                    "url": mlb_url,
                    "as_of": datetime.now(UTC).isoformat(timespec="seconds"),
                }
            )

    has_left = any(result.get("left", {}).get(key) is not None for key in ("AVG", "OBP", "SLG", "OPS", "wRC+"))
    has_right = any(result.get("right", {}).get(key) is not None for key in ("AVG", "OBP", "SLG", "OPS", "wRC+"))
    result["_status"] = "ok" if has_left and has_right else "partial" if has_left or has_right else "unavailable"
    result["_sources"] = sources
    if errors:
        result["_errors"] = errors
    if not errors and (has_left or has_right):
        service.db.set_player_stats(int(player_id), PLATOON_CACHE_SOURCE, int(season), role, result)
    return result


def install_player_enhancements() -> None:
    """검색 보강, 선수 시즌 선택, 좌우 플래툰 스플릿 UI를 기존 1.11에 최소 패치로 추가한다."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import (
        QComboBox,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget,
    )

    from controllers.app_controller import AppController
    from services.player_service import PlayerService
    from ui.player_view import PlayerView

    if getattr(PlayerService, "_player_enhancements_installed", False):
        return

    original_get_bundle = PlayerService.get_bundle
    original_player_init = PlayerView.__init__
    original_show_batter = PlayerView._show_batter
    original_show_pitcher = PlayerView._show_pitcher
    original_controller_init = AppController.__init__

    async def get_bundle_with_platoon(
        self: PlayerService, player_id: int, season: int
    ):
        bundle = await original_get_bundle(self, player_id, season)
        roles = (bundle, bundle.alternate_role) if bundle.alternate_role else (bundle,)
        await asyncio.gather(*(add_platoon(self, role, player_id, season) for role in roles))
        return bundle

    async def add_platoon(self: PlayerService, bundle, player_id: int, season: int) -> None:
        try:
            platoon = await asyncio.to_thread(
                get_platoon_splits,
                self.fangraphs,
                player_id,
                bundle.profile.full_name,
                season,
                bundle.profile.is_pitcher,
            )
            bundle.fangraphs["_platoon"] = platoon
            existing_sources = bundle.fangraphs.setdefault("_sources", [])
            if isinstance(existing_sources, list):
                for source in platoon.get("_sources", []) if isinstance(platoon, dict) else []:
                    if not isinstance(source, dict):
                        continue
                    if not any(
                        isinstance(item, dict) and item.get("url") == source.get("url")
                        for item in existing_sources
                    ):
                        existing_sources.append(source)
            for message in platoon.get("_errors", []) if isinstance(platoon, dict) else []:
                if message:
                    bundle.errors.append(f"Platoon: {message}")
        except Exception as exc:
            LOGGER.exception("Platoon split failed player=%s season=%s", player_id, season)
            bundle.errors.append(f"Platoon: {exc}")

    def handle_player_season_change(self: PlayerView) -> None:
        if self.player_season_combo.signalsBlocked():
            return
        raw = self.player_season_combo.currentData()
        try:
            selected = int(raw)
        except (TypeError, ValueError):
            return
        callback = getattr(self, "_season_change_callback", None)
        if callable(callback):
            callback(selected)

    def set_available_seasons(self: PlayerView, seasons: list[int], selected: int) -> None:
        values = sorted({int(item) for item in seasons if int(item) > 0}, reverse=True)
        if selected not in values:
            values.insert(0, int(selected))
        self.player_season_combo.blockSignals(True)
        self.player_season_combo.clear()
        for year in values:
            self.player_season_combo.addItem(tr(str(year)), year)
        index = self.player_season_combo.findData(int(selected))
        self.player_season_combo.setCurrentIndex(max(index, 0))
        self.player_season_combo.setEnabled(bool(values))
        self.player_season_combo.blockSignals(False)

    def fill_platoon_table(self: PlayerView, bundle: Any, pitcher: bool) -> None:
        platoon = bundle.fangraphs.get("_platoon", {}) if isinstance(bundle.fangraphs, dict) else {}
        rows = [platoon.get("left", {}), platoon.get("right", {})] if isinstance(platoon, dict) else [{}, {}]
        default_labels = ("vs LHB", "vs RHB") if pitcher else ("vs LHP", "vs RHP")
        for row_index, split in enumerate(rows):
            split = split if isinstance(split, dict) else {}
            label = str(split.get("label") or default_labels[row_index])
            values = [
                label,
                _format_rate(split.get("AVG")),
                _format_rate(split.get("OBP")),
                _format_rate(split.get("SLG")),
                _format_rate(split.get("OPS")),
                _format_rate(split.get("wRC+"), wrc=True),
            ]
            for col, value in enumerate(values):
                self.platoon_table.setItem(row_index, col, QTableWidgetItem(tr(value)))
        if pitcher and all(
            not isinstance(split, dict) or split.get("wRC+") is None for split in rows
        ):
            self.platoon_note.setText(
                tr("투수 상대 wRC+는 FanGraphs split 응답에 값이 제공되는 경우에만 표시됩니다.")
            )
        else:
            self.platoon_note.setText(
                tr("좌/우 상대 성적은 FanGraphs split을 우선 사용하고, 누락된 slash line은 MLB Stats API로 보완합니다.")
            )

    def init_player_with_season_and_platoon(self: PlayerView) -> None:
        original_player_init(self)

        identity_layout = getattr(self, 'identity_layout', self.layout)
        name_index = identity_layout.indexOf(self.name_label)
        identity_layout.removeWidget(self.name_label)
        self.player_name_row = QWidget(self.content)
        self.player_name_row.setObjectName('hudContent')
        name_layout = QHBoxLayout(self.player_name_row)
        name_layout.setContentsMargins(0, 0, 0, 0)
        name_layout.addWidget(self.name_label, 1)
        name_layout.addWidget(QLabel(tr("시즌")))
        self.player_season_combo = QComboBox()
        self.player_season_combo.setMinimumWidth(92)
        self.player_season_combo.setEnabled(False)
        self.player_season_combo.setToolTip(tr("선택한 시즌 기준으로 선수 페이지 전체 데이터를 다시 불러옵니다."))
        name_layout.addWidget(self.player_season_combo)
        identity_layout.insertWidget(max(name_index, 0), self.player_name_row)
        self._season_change_callback = None
        self.player_season_combo.currentIndexChanged.connect(self._handle_player_season_change)

        self.platoon_box = QGroupBox(tr("Platoon Splits"))
        platoon_layout = QVBoxLayout(self.platoon_box)
        self.platoon_table = QTableWidget(2, 6)
        self.platoon_table.setHorizontalHeaderLabels(tr_list(["상대", "AVG", "OBP", "SLG", "OPS", "wRC+"]))
        self.platoon_table.verticalHeader().setVisible(False)
        self.platoon_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.platoon_table.setAlternatingRowColors(True)
        self.platoon_table.setMaximumHeight(145)
        platoon_layout.addWidget(self.platoon_table)
        self.platoon_note = QLabel(tr(""))
        self.platoon_note.setObjectName("subtitle")
        self.platoon_note.setWordWrap(True)
        platoon_layout.addWidget(self.platoon_note)

        anchor = getattr(self, "running_box", self.defense_box)
        anchor_index = self.layout.indexOf(anchor)
        self.layout.insertWidget(anchor_index + 1, self.platoon_box)
        self.platoon_box.hide()

    def show_batter_with_platoon(self: PlayerView, bundle: Any) -> None:
        original_show_batter(self, bundle)
        self.platoon_box.show()
        self._fill_platoon_table(bundle, False)

    def show_pitcher_with_platoon(
        self: PlayerView, bundle: Any, period_payload: dict[str, Any] | None = None
    ) -> None:
        original_show_pitcher(self, bundle, period_payload)
        self.platoon_box.show()
        self._fill_platoon_table(bundle, True)

    def controller_init_with_season(self: AppController, window: Any, db: Any) -> None:
        original_controller_init(self, window, db)
        self.selected_player_season: int | None = None
        self._player_seasons: dict[int, list[int]] = {}
        self.window.player_view._season_change_callback = self._select_player_season

        def preview(payload):
            generation, versions, pid, target, pitcher, bundle, states = payload
            if (not self._closing and self._player_busy and generation == self._player_generation and versions == snapshot()
                    and self.selected_player_id == pid == bundle.profile.id
                    and self._player_request_key[1] in (None, target) and pitcher == bundle.profile.is_pitcher):
                self.window.player_view.show_preview(target, bundle, states)

        self.window.player_view.progress.connect(preview, Qt.ConnectionType.QueuedConnection)

    def select_player_season(self: AppController, season: int) -> None:
        if self.selected_player_id is None:
            return
        try:
            year = int(season)
        except (TypeError, ValueError):
            return
        if self.selected_player_season == year and not self._player_busy:
            return
        self.load_player(self.selected_player_id, year)

    def load_player_with_season(
        self: AppController, player_id: int, season: int | None = None, *, navigate: bool = True,
        _retry: bool = True
    ) -> None:
        if self._closing:
            return
        same_player = self.selected_player_id == player_id
        requested_season = int(season) if season is not None else (self.selected_player_season if same_player else None)
        request_key = (player_id, requested_season)
        if self._player_busy and getattr(self, '_player_request_key', None) == request_key:
            if navigate:
                self.window.tabs.setCurrentWidget(self.window.player_view)
            return
        self._player_request_key = request_key
        self._player_generation = getattr(self, '_player_generation', 0) + 1
        generation = self._player_generation
        if not same_player:
            self.selected_player_season = None
        self.selected_player_id = player_id
        self._player_busy = True
        if navigate:
            # A stale-cache retry must never steal focus from another tab.
            if _retry:
                self.window.show_player_loading(player_id)
            else:
                self.window.player_view.set_loading(player_id)
        versions = snapshot()
        progress = self.window.player_view.progress

        def report(target, bundle, states):
            if navigate and not self._closing:
                progress.emit((generation, versions, player_id, target, bundle.profile.is_pitcher, bundle, states))

        async def task() -> tuple[Any, list[int], int]:
            seasons = self._player_seasons.get(player_id)
            if not seasons:
                seasons = await _available_player_seasons(player_id)
            if requested_season is not None:
                target = requested_season
            else:
                target = _choose_default_season(seasons)
            from services.player_service import observe_bundle
            with observe_bundle(report):
                bundle = await self.players.get_bundle(player_id, target)
            return bundle, seasons, target

        def success(payload: tuple[Any, list[int], int]) -> None:
            if generation != self._player_generation:
                return
            self._player_busy = False
            bundle, seasons, target = payload
            if self._closing or self.selected_player_id != player_id:
                return
            if bundle.profile.id != player_id or requested_season not in (None, target):
                failure("Player or season mismatch")
                return
            if versions != snapshot():
                if _retry:
                    load_player_with_season(self, player_id, requested_season, navigate=navigate, _retry=False)
                elif navigate:
                    self.window.player_view.load_failed()
                    self.window.set_busy(tr("조회 실패 · 다시 시도"))
                return
            self._player_seasons[player_id] = seasons
            self.selected_player_season = target
            if navigate and self.window.tabs.currentWidget() is self.window.player_view:
                self.season = target
            self.window.player_view.set_available_seasons(seasons, target)
            bundle = self._preferred_role(bundle)
            self.window.show_player(bundle)
            bat_tracking = getattr(self, '_load_bat_tracking', None)
            if bat_tracking is not None:
                bat_tracking(bundle.profile, target, generation)
            self.load_player_portrait(player_id)
            self.window.set_busy(tr(f"Player data loaded: {bundle.profile.full_name} · {target}"))
            if bundle.profile.is_pitcher:
                self.window.player_view.pitch_analysis.change.reset(target)
                period = self.window.player_view.current_pitcher_statcast_period
                if period != "yearly":
                    self.load_pitcher_statcast_period(period)
            else:
                period = self.window.player_view.current_trend_period
                if period != "yearly":
                    self.load_player_trend(period)

        def failure(message: str) -> None:
            if generation != self._player_generation:
                return
            self._player_busy = False
            if navigate:
                self.window.player_view.load_failed()
                self._default_error(message)
            else:
                LOGGER.warning("Background player refresh failed: %s", message)

        self._run(task, success, on_error=failure)

    PlayerService.get_bundle = get_bundle_with_platoon  # type: ignore[method-assign]


    PlayerView.__init__ = init_player_with_season_and_platoon  # type: ignore[method-assign]
    PlayerView._handle_player_season_change = handle_player_season_change  # type: ignore[attr-defined]
    PlayerView.set_available_seasons = set_available_seasons  # type: ignore[attr-defined]
    PlayerView._fill_platoon_table = fill_platoon_table  # type: ignore[attr-defined]
    PlayerView._show_batter = show_batter_with_platoon  # type: ignore[method-assign]
    PlayerView._show_pitcher = show_pitcher_with_platoon  # type: ignore[method-assign]

    AppController.__init__ = controller_init_with_season  # type: ignore[method-assign]
    AppController._select_player_season = select_player_season  # type: ignore[attr-defined]
    AppController.load_player = load_player_with_season  # type: ignore[method-assign]

    PlayerService._player_enhancements_installed = True  # type: ignore[attr-defined]
