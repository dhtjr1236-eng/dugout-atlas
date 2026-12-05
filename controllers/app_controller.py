from __future__ import annotations

from config.i18n import tr
from config.preferences import read_preferences

import asyncio
import logging
from datetime import date
from typing import Any, Callable

from PyQt6.QtCore import QObject, QTimer

from database.sqlite_manager import SQLiteManager
from models.game import GameDetail, GameSummary
from services.league_service import LeagueService
from services.mlb_api import MLBApiService
from services.player_service import PlayerService
from ui.main_window import MainWindow
from workers.qt_worker import TaskThread

LOGGER = logging.getLogger(__name__)


class AppController(QObject):
    """Coordinates views and service calls without placing I/O on the UI thread."""

    def __init__(self, window: MainWindow, db: SQLiteManager) -> None:
        super().__init__(window)
        self.window = window
        self.db = db
        self.mlb = MLBApiService()
        self.players = PlayerService(db, self.mlb)
        self.league = LeagueService(self.mlb)
        self.season = date.today().year
        self.selected_game_pk: int | None = None
        self.selected_player_id: int | None = None
        self._threads: set[TaskThread] = set()
        self._portrait_threads: set[TaskThread] = set()
        self._portrait_source = read_preferences()['portrait_source']
        self._portrait_generation = 0
        self._home_request = 0
        self._schedule_busy = False
        self._game_busy = False
        self._player_busy = False
        self._trend_busy = False
        self._pending_trend_period: tuple[str, int | None] | None = None
        self._pitcher_statcast_busy = False
        self._pending_pitcher_statcast_period: str | None = None
        self._compare_request_ids: dict[int, int] = {0: 0, 1: 0}

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(30_000)
        self.refresh_timer.timeout.connect(self.refresh_live)

        self.player_refresh_timer = QTimer(self)
        self.player_refresh_timer.setInterval(300_000)
        self.player_refresh_timer.timeout.connect(self.refresh_selected_player)

        self.window.home_view.refresh_requested.connect(self.load_home)
        self.window.home_view.player_selected.connect(self.load_player)
        self.window.tabs.currentChanged.connect(
            lambda _index: self.load_home() if self.window.tabs.currentWidget() is self.window.home_view else None)
        self.window.game_selected.connect(self.select_game)
        self.window.date_changed.connect(self.load_schedule)
        self.window.search_requested.connect(self.search_players)
        self.window.search_player_selected.connect(self.load_player)
        self.window.league_refresh_requested.connect(self.load_league)
        self.window.team_stats_requested.connect(self.load_team_stats)
        self.window.bref_import_requested.connect(self.import_bref_file)
        self.window.refresh_requested.connect(self._refresh_requested)
        from ui.settings_dialog import open_settings
        self.window.settings_requested.connect(lambda: open_settings(self.window, self))
        self.window.player_view.pitch_analysis_requested.connect(self.load_pitch_analysis)
        self.window.player_view.pitch_analysis.change.requested.connect(self.load_pitch_change)
        self.window.player_view.trend_period_changed.connect(self.load_player_trend)
        self.window.player_view.trend_season_changed.connect(lambda _season: self.load_player_trend(self.window.player_view.current_trend_period))
        self.window.player_view.pitcher_statcast_period_changed.connect(
            self.load_pitcher_statcast_period
        )
        self.window.compare_view.search_requested.connect(self.search_compare_players)
        self.window.compare_view.player_selected.connect(self.load_compare_player)

    def start(self) -> None:
        self.load_home()
        self.load_schedule(date.today().isoformat())
        self.load_league()
        self.apply_preferences()

    def load_home(self) -> None:
        """Refresh the local overview off the GUI thread; ignore stale seasons."""
        from services.home_service import load_home_snapshot
        self._home_request += 1
        request = self._home_request
        season = self.window.home_view.season.value()
        self.window.home_view.set_state('loading')

        def success(snapshot) -> None:
            if request == self._home_request:
                self.window.home_view.set_snapshot(snapshot)

        def failure(_message: str) -> None:
            if request == self._home_request:
                LOGGER.warning('Home overview could not read local data')
                self.window.home_view.set_state('error')

        self._run(lambda: load_home_snapshot(self.db, season), success, on_error=failure)

    def apply_preferences(self) -> None:
        preferences = read_preferences()
        source = preferences['portrait_source']
        if source != self._portrait_source:
            self._portrait_source = source
            self._portrait_generation += 1
            portrait = self.window.player_view.portrait
            portrait.clear_photo()
            if self.selected_player_id is not None and portrait.player_id == self.selected_player_id:
                self.load_player_portrait(self.selected_player_id)
            advanced = getattr(self.window, '_advanced_compare_window', None)
            if advanced is not None:
                advanced.race.set_portrait_source(source)
        self.refresh_timer.start(preferences["refresh_seconds"] * 1000)
        self.player_refresh_timer.start(preferences["player_refresh_seconds"] * 1000)

    def _run(
        self,
        task: Callable[[], Any],
        on_success: Callable[[Any], None],
        *,
        on_error: Callable[[str], None] | None = None,
        portrait_request: bool = False,
    ) -> None:
        thread = TaskThread(task, self)
        if portrait_request:
            self._portrait_threads.add(thread)
        self._threads.add(thread)

        def cleanup() -> None:
            self._threads.discard(thread)
            self._portrait_threads.discard(thread)
            thread.deleteLater()

        thread.succeeded.connect(on_success)
        thread.succeeded.connect(lambda _value: cleanup())
        thread.failed.connect(on_error or self._default_error)
        thread.failed.connect(lambda _message: cleanup())
        thread.start()

    def load_schedule(self, date_text: str) -> None:
        if self._schedule_busy:
            return
        self._schedule_busy = True
        # Polling the same day must not reset the season chosen from Home.
        if date_text != getattr(self, '_last_schedule_date', None):
            try:
                self.season = int(date_text[:4])
            except ValueError:
                self.season = date.today().year
        self._last_schedule_date = date_text
        self.window.home_view.set_schedule_state("loading", date_text)
        self.window.set_busy(tr(f"Loading games for {date_text}…"))

        async def task() -> list[GameSummary]:
            games = await self.mlb.get_schedule(date_text)
            team_ids = [team.id for game in games for team in (game.away, game.home)]
            logos = await self.mlb.get_team_logos(team_ids)
            for game in games:
                away_path = logos.get(game.away.id)
                home_path = logos.get(game.home.id)
                game.away.logo_path = str(away_path) if away_path else None
                game.home.logo_path = str(home_path) if home_path else None
            return games

        def success(games: list[GameSummary]) -> None:
            self._schedule_busy = False
            self.window.home_view.set_schedule_state("ready" if games else "empty", date_text, len(games))
            self.window.set_games(games)
            self.window.set_busy(tr(f"{len(games)} games loaded"))

        def failure(message: str) -> None:
            self._schedule_busy = False
            self.window.home_view.set_schedule_state("error", date_text)
            self._default_error(message)

        self._run(task, success, on_error=failure)

    def select_game(self, game_pk: int) -> None:
        self.selected_game_pk = game_pk
        self.load_game_detail(game_pk)

    def load_game_detail(self, game_pk: int) -> None:
        if self._game_busy:
            return
        self._game_busy = True
        self.window.set_busy(tr(f"Loading game {game_pk}…"))

        async def task() -> GameDetail:
            detail = await self.mlb.get_live_game(game_pk)
            logos = await self.mlb.get_team_logos([detail.away.id, detail.home.id])
            away_path = logos.get(detail.away.id)
            home_path = logos.get(detail.home.id)
            detail.away.logo_path = str(away_path) if away_path else None
            detail.home.logo_path = str(home_path) if home_path else None
            return detail

        def success(detail: GameDetail) -> None:
            self._game_busy = False
            if detail.game_pk and self.selected_game_pk not in (None, detail.game_pk):
                return
            self.window.set_game_detail(detail)
            self.window.set_busy(tr(f"Updated game {game_pk}"))

        def failure(message: str) -> None:
            self._game_busy = False
            self._default_error(message)

        self._run(task, success, on_error=failure)

    def refresh_live(self) -> None:
        qdate = self.window.date_edit.date().toString("yyyy-MM-dd")
        self.load_schedule(qdate)
        if self.selected_game_pk:
            self.load_game_detail(self.selected_game_pk)

    def _refresh_requested(self) -> None:
        self.refresh_live()
        self.refresh_selected_player()

    def search_players(self, query: str) -> None:
        expected = query.strip()

        async def task() -> tuple[str, list[dict[str, Any]]]:
            return expected, await self.players.search(expected)

        def success(payload: tuple[str, list[dict[str, Any]]]) -> None:
            original, rows = payload
            if self.window.search.text().strip() == original:
                self.window.update_search_results(rows)

        self._run(task, success, on_error=lambda _message: None)

    def search_compare_players(self, slot: int, query: str) -> None:
        expected = query.strip()

        async def task() -> tuple[int, str, list[dict[str, Any]]]:
            return slot, expected, await self.players.search(expected)

        def success(payload: tuple[int, str, list[dict[str, Any]]]) -> None:
            result_slot, original, rows = payload
            if self.window.compare_view.current_query(result_slot) == original:
                self.window.compare_view.update_search_results(result_slot, rows)

        self._run(task, success, on_error=lambda _message: None)

    def load_compare_player(self, slot: int, player_id: int) -> None:
        if slot not in self._compare_request_ids:
            return
        self._compare_request_ids[slot] += 1
        request_id = self._compare_request_ids[slot]
        season = self.season
        self.window.compare_view.set_loading(slot, player_id)
        self.window.set_busy(tr(f"Loading comparison player {player_id}…"))

        async def task() -> Any:
            return await self.players.get_bundle(player_id, season)

        def success(bundle: Any) -> None:
            if self._compare_request_ids.get(slot) != request_id:
                return
            self.window.compare_view.set_player(slot, bundle)
            self.window.set_busy(tr(f"Compare loaded: {bundle.profile.full_name}"))

        self._run(task, success)

    def load_player(self, player_id: int, season: int | None = None) -> None:
        requested_season = self.season if season is None else season
        request_key = (player_id, requested_season)
        if self._player_busy and getattr(self, '_player_request_key', None) == request_key:
            return
        self._player_request_key = request_key
        self._player_generation = getattr(self, '_player_generation', 0) + 1
        generation = self._player_generation
        self.season = requested_season
        self.selected_player_id = player_id
        self._player_busy = True
        self.window.show_player_loading(player_id)
        season = self.season

        async def task() -> Any:
            return await self.players.get_bundle(player_id, season)

        def success(bundle: Any) -> None:
            if generation != self._player_generation:
                return
            self._player_busy = False
            self.window.show_player(bundle)
            self.load_player_portrait(player_id)
            self.window.set_busy(tr(f"Player data loaded: {bundle.profile.full_name}"))
            if bundle.profile.is_pitcher:
                self.window.player_view.pitch_analysis.change.reset(season)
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
            self._default_error(message)

        self._run(task, success, on_error=failure)

    def refresh_selected_player(self) -> None:
        """Refresh selected-player data so current-season FanGraphs values advance."""
        if self.selected_player_id is not None and not self._player_busy:
            self.load_player(self.selected_player_id)

    def load_player_portrait(self, player_id: int) -> None:
        """Shared by the base loader and the installed season-selection loader."""
        from services.headshots import load_profile_portrait
        self._portrait_generation += 1
        generation, source = self._portrait_generation, self._portrait_source
        def loaded(data):
            if self.selected_player_id == player_id and generation == self._portrait_generation:
                self.window.player_view.portrait.set_photo(player_id, data, source=source)

        self._run(lambda: load_profile_portrait(player_id, saved_only=(source == 'saved')),
                  loaded, on_error=lambda _message: None, portrait_request=True)

    def load_player_trend(self, period: str) -> None:
        bundle = self.window.player_view.current_bundle
        if (
            bundle is None
            or bundle.profile.is_pitcher
            or self.selected_player_id != bundle.profile.id
        ):
            return
        if self._trend_busy:
            selected_season = getattr(self.window.player_view, "current_trend_season", None)
            self._pending_trend_period = (period, selected_season)
            self.window.player_view.set_trend_loading(period)
            return

        player_id = bundle.profile.id
        full_name = bundle.profile.full_name
        season = getattr(self.window.player_view, "current_trend_season", None) or self.season
        generation = getattr(self, '_player_generation', 0)
        self._trend_busy = True
        self._pending_trend_period = None
        self.window.player_view.set_trend_loading(period)

        def run_pending() -> None:
            pending = self._pending_trend_period
            self._pending_trend_period = None
            if pending and (pending[0] != period or pending[1] != season or generation != getattr(self, '_player_generation', 0)):
                self.load_player_trend(pending[0])

        if period == "yearly":
            def success(rows: list[dict[str, Any]]) -> None:
                self._trend_busy = False
                if self.selected_player_id == player_id and generation == getattr(self, '_player_generation', 0):
                    self.window.player_view.set_trend(period, rows)
                run_pending()

            def failure(message: str) -> None:
                self._trend_busy = False
                if self.selected_player_id == player_id and generation == getattr(self, '_player_generation', 0):
                    self.window.player_view.set_trend(period, [])
                    self._default_error(message)
                run_pending()

            self._run(lambda: self.players.get_fangraphs_trend(player_id, full_name, season, False, period), success, on_error=failure)
            return

        self._pending_trend_period = None

        def task() -> list[dict[str, Any]]:
            return self.players.get_fangraphs_trend(
                player_id, full_name, season, False, period
            )

        def success(rows: list[dict[str, Any]]) -> None:
            self._trend_busy = False
            if self.selected_player_id == player_id and generation == getattr(self, '_player_generation', 0):
                self.window.player_view.set_trend(period, rows)
                self.window.set_busy(
                    tr(f"FanGraphs {period} trend loaded · {len(rows)} periods")
                )
            run_pending()

        def failure(message: str) -> None:
            self._trend_busy = False
            if self.selected_player_id == player_id and generation == getattr(self, '_player_generation', 0):
                self.window.player_view.set_trend(period, [])
                self._default_error(message)
            run_pending()

        self._run(task, success, on_error=failure)

    def _load_selected_monthly_trend(self, season: int) -> None:
        self.load_player_trend("monthly")

    def load_pitch_change(self) -> None:
        """Run bounded raw-data reuse and aggregation off the GUI thread."""
        bundle = self.window.player_view.current_bundle
        if bundle is None or not bundle.profile.is_pitcher or bundle.profile.id != self.selected_player_id:
            return
        view = self.window.player_view.pitch_analysis.change
        player_id = bundle.profile.id
        key = view.key()
        season, cutoff, cadence, _revision = key
        page_season = self.season
        generation = getattr(self, '_player_generation', 0)
        request = getattr(self, '_change_request', 0) + 1
        self._change_request = request
        allow_download = view.download.isChecked()
        view.loading()
        def current():
            return (self.selected_player_id == player_id and self.season == page_season
                    and getattr(self, '_player_generation', 0) == generation
                    and self._change_request == request and view.key() == key)
        def success(payload):
            if current():
                view.set_result(payload)
        def failure(_message):
            LOGGER.warning('Pitch Change query failed for player %s season %s', player_id, season)
            if current():
                view.failed()
        self._run(lambda: self.players.get_pitch_change(player_id, season, cutoff, cadence, allow_download),
                  success, on_error=failure)

    def load_pitch_analysis(self) -> None:
        """Lazy summary request; discard late results after player/season changes."""
        bundle = self.window.player_view.current_bundle
        if bundle is None or not bundle.profile.is_pitcher or bundle.profile.id != self.selected_player_id:
            return
        player_id, season = bundle.profile.id, self.season
        generation = getattr(self, '_player_generation', 0)
        view = self.window.player_view.pitch_analysis
        view.loading()
        def current():
            return (self.selected_player_id == player_id and self.season == season
                    and getattr(self, '_player_generation', 0) == generation)
        def success(payload):
            if current():
                view.set_result(payload)
        def failure(_message):
            LOGGER.warning('Pitch analysis failed for player %s season %s', player_id, season)
            if current():
                view.failed()
        self._run(lambda: self.players.get_pitch_analysis(player_id, season), success, on_error=failure)

    def load_pitcher_statcast_period(self, period: str) -> None:
        bundle = self.window.player_view.current_bundle
        if (
            bundle is None
            or not bundle.profile.is_pitcher
            or self.selected_player_id != bundle.profile.id
        ):
            return
        if period == "yearly":
            self.window.player_view.set_pitcher_statcast_period(
                "yearly",
                {
                    "period": "yearly",
                    "label": str(self.season),
                    "statcast": bundle.statcast,
                    "pitch_table": bundle.pitch_table,
                    "velocity_history": bundle.velocity_history,
                },
            )
            return
        if self._pitcher_statcast_busy:
            self._pending_pitcher_statcast_period = period
            self.window.player_view.set_pitcher_statcast_loading(period)
            return

        player_id = bundle.profile.id
        season = self.season
        self._pitcher_statcast_busy = True
        generation = getattr(self, '_player_generation', 0)
        self._pending_pitcher_statcast_period = None
        self.window.player_view.set_pitcher_statcast_loading(period)

        def run_pending() -> None:
            pending = self._pending_pitcher_statcast_period
            self._pending_pitcher_statcast_period = None
            if pending and (pending != period or generation != getattr(self, '_player_generation', 0)):
                self.load_pitcher_statcast_period(pending)

        def task() -> dict[str, Any]:
            return self.players.get_pitcher_statcast_period(player_id, season, period)

        def success(payload: dict[str, Any]) -> None:
            self._pitcher_statcast_busy = False
            if self.selected_player_id == player_id and generation == getattr(self, '_player_generation', 0):
                self.window.player_view.set_pitcher_statcast_period(period, payload)
                self.window.set_busy(
                    tr(f"Pitcher Statcast {period} loaded · {payload.get('label', '')}")
                )
            run_pending()

        def failure(message: str) -> None:
            self._pitcher_statcast_busy = False
            if self.selected_player_id == player_id and generation == getattr(self, '_player_generation', 0):
                self._default_error(message)
            run_pending()

        self._run(task, success, on_error=failure)

    def import_bref_file(self, file_path: str) -> None:
        self.window.set_busy(tr("Importing Baseball-Reference WAR data…"))

        def task() -> dict[str, object]:
            return self.players.bref.import_local_file(file_path)

        def success(result: dict[str, object]) -> None:
            batting = int(result.get("batting_rows", 0) or 0)
            pitching = int(result.get("pitching_rows", 0) or 0)
            self.window.set_busy(
                tr(f"B-Ref import complete · batting {batting:,} rows · pitching {pitching:,} rows")
            )
            if self.selected_player_id:
                self.load_player(self.selected_player_id)

        self._run(task, success)

    def load_league(self) -> None:
        season = self.season
        self.window.set_busy(tr(f"Loading {season} standings…"))

        async def task() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            standings, league_stats = await asyncio.gather(
                self.league.standings(season), self.league.league_stats(season)
            )
            return standings, league_stats

        def success(payload: tuple[list[dict[str, Any]], list[dict[str, Any]]]) -> None:
            standings, league_stats = payload
            self.window.league_view.set_standings(standings)
            self.window.league_view.set_league_stats(league_stats)
            self.window.set_busy(tr(f"{season} standings updated"))

        self._run(task, success)

    def load_team_stats(self, team_id: int) -> None:
        season = self.season

        async def task() -> dict[str, Any]:
            return await self.league.team_stats(team_id, season)

        self._run(task, self.window.league_view.set_team_stats)

    def _default_error(self, trace: str) -> None:
        LOGGER.error("Worker failed:\n%s", trace)
        last_line = trace.strip().splitlines()[-1] if trace.strip() else "Unknown error"
        self.window.set_busy(tr(last_line))
        self.window.show_error("Dugout Atlas", last_line)

# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
