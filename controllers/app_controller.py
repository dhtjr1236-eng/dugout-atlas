from __future__ import annotations

from config.i18n import tr
from config.preferences import read_preferences

import asyncio
import logging
from dataclasses import replace
from datetime import date
from typing import Any, Callable

from PyQt6.QtCore import QDate, QObject, QTimer

from database.sqlite_manager import SQLiteManager
from models.game import GameDetail, GameSummary
from services import provider_cache
from services.bat_tracking_service import BatTrackingService
from services.game_replay import build_timeline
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
        self.bat_tracking = BatTrackingService()
        self.league = LeagueService(self.mlb)
        self.season = date.today().year
        self.selected_game_pk: int | None = None
        self._ranked_game_target = None
        self.selected_player_id: int | None = None
        self._closing = False
        self._threads: set[TaskThread] = set()
        self._portrait_threads: set[TaskThread] = set()
        self._portrait_source = read_preferences()['portrait_source']
        self._portrait_generation = 0
        self._home_request = 0
        self._active_reads: dict[str, tuple[object, object]] = {}
        self._queued_reads: dict[str, tuple] = {}
        self._role_choice = None
        self._player_busy = False
        self._trend_busy = False
        self._pending_trend_period: tuple[str, int | None] | None = None
        self._pitcher_statcast_busy = False
        self._pending_pitcher_statcast_period: str | None = None
        self._compare_requests: dict[int, tuple] = {}

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(30_000)
        self.refresh_timer.timeout.connect(self.refresh_live)

        self.player_refresh_timer = QTimer(self)
        self.player_refresh_timer.setInterval(300_000)
        self.player_refresh_timer.timeout.connect(self.refresh_selected_player)

        self.window.home_view.refresh_requested.connect(self.load_home)
        self.window.home_view.player_selected.connect(self.load_player)
        self.window.tabs.currentChanged.connect(self._tab_changed)
        self.window.game_selected.connect(self.select_game)
        self.window.date_changed.connect(self.load_schedule)
        self.window.search_requested.connect(self.search_players)
        self.window.search_player_selected.connect(self.load_player)
        self.window.league_refresh_requested.connect(self.load_league)
        self.window.team_stats_requested.connect(self.load_team_stats)
        self.window.league_view.team_players_requested.connect(self.load_team_players)
        self.window.league_view.ranked_player_requested.connect(self.load_player)
        self.window.league_view.rank_history_requested.connect(self.load_team_rank_history)
        self.window.league_view.ranked_game_requested.connect(self.open_ranked_game)
        self.window.bref_import_requested.connect(self.import_bref_file)
        self.window.refresh_requested.connect(self._refresh_requested)
        from ui.settings_dialog import open_settings
        self.window.settings_requested.connect(lambda: open_settings(self.window, self))
        self.window.player_view.role_requested.connect(self._select_player_role)
        self.window.player_view.pitch_analysis_requested.connect(self.load_pitch_analysis)
        self.window.player_view.pitch_analysis.change.requested.connect(self.load_pitch_change)
        self.window.player_view.trend_period_changed.connect(self.load_player_trend)
        self.window.player_view.trend_season_changed.connect(
            self._on_player_chart_season_changed
        )
        self.window.player_view.pitcher_statcast_period_changed.connect(
            self.load_pitcher_statcast_period
        )
        self.window.compare_view.search_requested.connect(self.search_compare_players)
        self.window.compare_view.player_selected.connect(self.load_compare_player)

    @property
    def season(self) -> int:
        return self._season

    @season.setter
    def season(self, value: int) -> None:
        old = getattr(self, '_season', None)
        self._season = value
        if old is None or old == value:
            return
        # Reissue only live selections, including an in-flight first load. An A→B→A
        # season round trip gets a fresh token, even if MLBAM and year repeat.
        view = getattr(getattr(self, "window", None), "compare_view", None)
        requests = getattr(self, "_compare_requests", None)
        if view is None or not requests:
            return
        for slot, (_, epoch, player_id, _) in list(requests.items()):
            if epoch == view.slot_epoch(slot):
                self.load_compare_player(slot, player_id)

    def _tab_changed(self, _index: int) -> None:
        if self._closing:
            return
        current = self.window.tabs.currentWidget()
        if current is self.window.home_view:
            self.load_home()
        elif current is self.window.league_view and current.displayed_season != self.season:
            self.load_league()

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

    def shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        self.refresh_timer.stop()
        self.player_refresh_timer.stop()
        self._active_reads.clear()
        self._queued_reads.clear()
        self._compare_requests.clear()
        self._pending_trend_period = self._pending_pitcher_statcast_period = None
        self._player_busy = False
        for thread in tuple(self._threads):
            thread.cancel()

    def _run(
        self,
        task: Callable[[], Any],
        on_success: Callable[[Any], None],
        *,
        on_error: Callable[[str], None] | None = None,
        portrait_request: bool = False,
    ) -> None:
        if self._closing:
            return
        thread = TaskThread(task, self)
        if portrait_request:
            self._portrait_threads.add(thread)
        self._threads.add(thread)

        def set_request_count() -> None:
            update = getattr(self.window, "set_request_count", None)
            if update is not None and not portrait_request:
                update(len(self._threads) - len(self._portrait_threads))

        set_request_count()

        def cleanup() -> None:
            self._threads.discard(thread)
            self._portrait_threads.discard(thread)
            set_request_count()
            thread.deleteLater()

        # Results are emitted inside run(), before Qt has finished the thread.
        # Check shutdown on the GUI thread too: a result may already be queued.
        thread.succeeded.connect(lambda value: None if self._closing else on_success(value))
        thread.failed.connect(lambda message: None if self._closing else (on_error or self._default_error)(message))
        thread.finished.connect(cleanup)
        thread.start()

    def _run_latest(self, channel, key, task, success, failure) -> None:
        """Bound each channel to one live worker and one replaceable latest intent."""
        if getattr(self, "_closing", False):
            return
        if channel in self._active_reads:
            if self._active_reads[channel][0] == key:
                self._queued_reads.pop(channel, None)
            else:
                self._queued_reads[channel] = (key, task, success, failure)
            return
        ticket = object()
        self._active_reads[channel] = (key, ticket)

        def finish(callback, value):
            if getattr(self, "_closing", False) or self._active_reads.get(channel) != (key, ticket):
                return
            del self._active_reads[channel]
            queued = self._queued_reads.pop(channel, None)
            if queued is None:
                callback(value)
            else:
                self._run_latest(channel, *queued)

        self._run(task, lambda value: finish(success, value),
                  on_error=lambda message: finish(failure, message))

    def load_schedule(self, date_text: str) -> None:
        # Polling the same day must not reset the season chosen from Home.
        if date_text != getattr(self, '_last_schedule_date', None):
            self.selected_game_pk = None
            self._queued_reads.pop("game", None)
            try:
                self.season = int(date_text[:4])
            except ValueError:
                self.season = date.today().year
        target = getattr(self,"_ranked_game_target",None)
        if target is not None and target[0] != date_text:
            self._ranked_game_target = None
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
            self.window.home_view.set_schedule_state("ready" if games else "empty", date_text, len(games))
            target = getattr(self,"_ranked_game_target",None)
            if target is not None and target[0] == date_text:
                self._ranked_game_target = None
                self.window.set_games(games, preferred_game_pk=target[1])
                if not any(game.game_pk == target[1] for game in games):
                    self.select_game(target[1])
            else:
                self.window.set_games(games)
                self.window.set_busy(tr(f"{len(games)} games loaded"))
            if not games:
                self.load_latest_game_day(date_text)

        def failure(message: str) -> None:
            self.window.home_view.set_schedule_state("error", date_text)
            target = getattr(self,"_ranked_game_target",None)
            if target is not None and target[0] == date_text:
                self._ranked_game_target = None
                self.select_game(target[1])
            else:
                self._default_error(message)

        self._run_latest("schedule", date_text, task, success, failure)

    def load_latest_game_day(self, date_text: str) -> None:
        """Offer the last completed games on a day without baseball."""
        found = getattr(self, "_latest_days", None)
        if found is None:
            found = self._latest_days = {}

        def success(latest) -> None:
            if isinstance(latest, dict):
                found[date_text] = latest
                self.window.home_view.set_latest_day(latest, date_text)

        if date_text in found:
            success(found[date_text])
            return
        self._run_latest("latest-day", date_text, lambda: self.mlb.get_latest_game_day(date_text), success,
                         lambda _message: LOGGER.warning("Could not look up the most recent game day"))

    def load_strategy_batter(self, player_id: int, season: int) -> None:
        """One MLB season line for the hitter placed in Strategy Lab."""
        if player_id <= 0:
            return
        view = self.window.strategy_view
        view.expect_batter(player_id)

        async def task():
            profile, line = await asyncio.gather(
                self.mlb.get_player_profile(player_id),
                self.mlb.get_player_season_stats(player_id, season, "hitting"))
            return profile.full_name, line

        def deliver(payload) -> None:
            from services.player_name_localization import localized_player_name
            name, line = payload
            view.set_batter(player_id, localized_player_name(player_id, name, read_preferences()["language"]), season, line)

        self._run_latest("strategy-batter", (player_id, season), task, deliver,
                         lambda _message: deliver((f"MLB {player_id}", None)))

    def open_ranked_game(self, game_pk: int, date_text: str) -> None:
        day = QDate.fromString(date_text,"yyyy-MM-dd")
        if not day.isValid() or game_pk <= 0:
            return
        self.window.tabs.setCurrentWidget(self.window.game_view)
        self._ranked_game_target = (date_text, game_pk)
        if self.window.date_edit.date() != day:
            self.window.date_edit.setDate(day)  # dateChanged -> load_schedule
        else:
            self.load_schedule(date_text)

    def select_game(self, game_pk: int) -> None:
        self._ranked_game_target = None  # A newer manual game selection wins.
        self.selected_game_pk = game_pk
        self.load_game_detail(game_pk)

    def load_game_detail(self, game_pk: int) -> None:
        game_day = getattr(self, "_last_schedule_date", None)
        self.window.set_busy(tr(f"Loading game {game_pk}…"))

        async def task() -> GameDetail:
            detail = await self.mlb.get_live_game(game_pk)
            try:
                detail.timeline = build_timeline(detail.raw)
            except (ArithmeticError, LookupError, TypeError, ValueError):
                # A malformed play log must never hide the box score.
                LOGGER.exception("Could not build the replay for game %s", game_pk)
            logos = await self.mlb.get_team_logos([detail.away.id, detail.home.id])
            away_path = logos.get(detail.away.id)
            home_path = logos.get(detail.home.id)
            detail.away.logo_path = str(away_path) if away_path else None
            detail.home.logo_path = str(home_path) if home_path else None
            return detail

        def success(detail: GameDetail) -> None:
            if (detail.game_pk != game_pk or self.selected_game_pk != game_pk
                    or game_day != getattr(self, "_last_schedule_date", None)):
                return
            self.window.set_game_detail(detail)
            self.window.set_busy(tr(f"Updated game {game_pk}"))
            if detail.names_pending:
                self._complete_game_names(detail)

        def failure(message: str) -> None:
            if self.selected_game_pk == game_pk and game_day == getattr(self, "_last_schedule_date", None):
                self._default_error(message)

        self._run_latest("game", (game_day, game_pk), task, success, failure)

    def _complete_game_names(self, detail: GameDetail) -> None:
        """Fill in localized names behind a game that is already on screen."""
        from services.player_name_localization import LOCALIZER, _apply_localized_game_detail, complete_game_names

        def success(changed: bool) -> None:
            shown = self.window.game_detail
            # A poll may have replaced the detail meanwhile; name what is shown.
            if changed and shown is not None and shown.game_pk == detail.game_pk == self.selected_game_pk:
                _apply_localized_game_detail(shown, LOCALIZER.language())
                self.window.set_game_detail(shown)
                self.window.replay_view.refresh_presentation()

        self._run_latest("game-names", detail.game_pk, lambda: complete_game_names(detail), success,
                         lambda _message: LOGGER.warning("Could not complete the player names"))

    def refresh_live(self) -> None:
        qdate = self.window.date_edit.date().toString("yyyy-MM-dd")
        self.load_schedule(qdate)
        if self.selected_game_pk:
            self.load_game_detail(self.selected_game_pk)

    def _refresh_requested(self) -> None:
        self.refresh_live()
        self.refresh_selected_player()

    def search_players(self, query: str) -> None:
        field = self.window.search
        revision = field.query_version
        expected = query.strip()

        def success(rows: list[dict[str, Any]]) -> None:
            if field.query_version == revision and field.query() == expected:
                self.window.update_search_results(rows)

        self._run(lambda: self.players.search(expected), success,
                  on_error=lambda _message: success([]))

    def search_compare_players(self, slot: int, query: str) -> None:
        view = self.window.compare_view
        epoch = view.slot_epoch(slot)
        if epoch is None:
            return
        revision = view.query_version(slot)
        expected = query.strip()

        def success(rows: list[dict[str, Any]]) -> None:
            if (view.slot_epoch(slot) == epoch and view.query_version(slot) == revision
                    and view.current_query(slot) == expected):
                view.update_search_results(slot, rows)

        self._run(lambda: self.players.search(expected), success,
                  on_error=lambda _message: success([]))

    def load_compare_player(self, slot: int, player_id: int) -> None:
        from services.provider_cache import snapshot
        view = self.window.compare_view
        epoch = view.slot_epoch(slot)
        if epoch is None:
            return
        season = self.season
        owner = (object(), epoch, player_id, season)
        self._compare_requests[slot] = owner
        versions = snapshot()
        view.set_loading(slot, player_id, season)
        self.window.set_busy(tr(f"Loading comparison player {player_id}…"))

        def current():
            if (self._compare_requests.get(slot) != owner or view.slot_epoch(slot) != epoch
                    or self.season != season):
                return False
            if versions != snapshot():
                # Invalidation interrupted this live slot. Replace the request rather
                # than publishing stale data or leaving its loading label stuck.
                self.load_compare_player(slot, player_id)
                return False
            return True

        async def task():
            return await self.players.get_bundle(player_id, season)

        def failure(message):
            if current():
                view.set_load_failed(slot)
                self._default_error(message)

        def success(bundle):
            if not current():
                return
            if bundle.profile.id != player_id:
                failure("Comparison player ID mismatch")
                return
            view.set_player(slot, bundle)
            self.window.set_busy(tr(f"Compare loaded: {bundle.profile.full_name}"))
            loader = getattr(self, "_compare_position_loader", None)
            if loader is None or bundle.profile.is_pitcher:
                return

            def league_success(payload):
                if current():
                    view.set_league_context(slot, payload)

            def league_failure(message):
                if current():
                    view.set_league_context(slot, {})
                    LOGGER.warning("League Position unavailable: %s", message)

            self._run(lambda: loader(self.players, bundle, season), league_success, on_error=league_failure)

        self._run(task, success, on_error=failure)

    def load_player(self, player_id: int, season: int | None = None, *, navigate: bool = True) -> None:
        requested_season = self.season if season is None else season
        request_key = (player_id, requested_season)
        if self._player_busy and getattr(self, '_player_request_key', None) == request_key:
            if navigate:
                self.window.tabs.setCurrentWidget(self.window.player_view)
            return
        self._player_request_key = request_key
        self._player_generation = getattr(self, '_player_generation', 0) + 1
        generation = self._player_generation
        if navigate:
            self.season = requested_season
        self.selected_player_id = player_id
        self._player_busy = True
        if navigate:
            self.window.show_player_loading(player_id)
        season = self.season

        async def task() -> Any:
            return await self.players.get_bundle(player_id, season)

        def success(bundle: Any) -> None:
            if generation != self._player_generation:
                return
            self._player_busy = False
            if getattr(bundle, "alternate_role", None) is not None:
                bundle = self._preferred_role(bundle)
            self.window.show_player(bundle)
            bat_tracking = getattr(self, '_load_bat_tracking', None)
            if bat_tracking is not None:
                bat_tracking(bundle.profile, season, generation)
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
            if navigate:
                self._default_error(message)
            else:
                LOGGER.warning("Background player refresh failed: %s", message)

        self._run(task, success, on_error=failure)

    def _preferred_role(self, bundle):
        alternate = bundle.alternate_role
        if (alternate is not None and bundle.profile.is_two_way
                and alternate.profile.id == bundle.profile.id and alternate.season == bundle.season
                and self._role_choice == (bundle.profile.id, bundle.season, alternate.profile.is_pitcher)):
            # Keep a one-way link only, never mutate the provider's cached snapshot.
            return replace(alternate, alternate_role=replace(bundle, alternate_role=None))
        return bundle

    def _select_player_role(self, pitching: bool) -> None:
        view = self.window.player_view
        bundle = view.current_bundle
        if (self._closing or bundle is None or bundle.profile.id != self.selected_player_id
                or not bundle.profile.is_two_way or bundle.profile.is_pitcher == pitching
                or bundle.alternate_role is None):
            return
        self._role_choice = (bundle.profile.id, bundle.season, pitching)
        selected = self._preferred_role(bundle)
        if selected is bundle:
            return
        self._player_generation = getattr(self, "_player_generation", 0) + 1
        self._player_busy = False
        self._pending_trend_period = self._pending_pitcher_statcast_period = None
        self.window.show_player(selected)
        season = selected.season or getattr(self, "selected_player_season", None) or self.season
        if pitching:
            view.pitch_analysis.change.reset(season)
        self._load_bat_tracking(selected.profile, season, self._player_generation)

    def _load_bat_tracking(self, profile, season: int, generation: int) -> None:
        """Fetch after the player bundle is shown, never delaying the main profile."""
        if profile.is_pitcher and profile.position.upper() != "TWP":
            return
        view = self.window.player_view
        player_id = profile.id
        if not hasattr(view, "set_bat_tracking"):
            return
        view.set_bat_tracking_loading(player_id, season)
        epoch = provider_cache.stamp("Savant")

        delivered = False

        def result(data, *, failed=False):
            nonlocal delivered
            if delivered or generation != self._player_generation or self.selected_player_id != player_id:
                return
            delivered = True
            if provider_cache.stamp("Savant") != epoch:
                view.set_bat_tracking(player_id, season, {}, failed=True)
            else:
                view.set_bat_tracking(player_id, season, data, failed=failed)

        self._run_latest("bat-tracking", (player_id, season, generation, epoch),
                         lambda: self.bat_tracking.fetch_player(season, player_id),
                         result, lambda _error: result({}, failed=True))

    def refresh_selected_player(self) -> None:
        """Refresh selected-player data so current-season FanGraphs values advance."""
        if self.selected_player_id is not None and not self._player_busy:
            self.load_player(self.selected_player_id, navigate=False)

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
        season = (getattr(self.window.player_view, "current_trend_season", None)
                  or getattr(self, "selected_player_season", None) or self.season)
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

    def _on_player_chart_season_changed(self, season: int) -> None:
        self.load_player_trend(self.window.player_view.current_trend_period)
        self.load_player_chart_statcast(season)

    def load_player_chart_statcast(self, season: int) -> None:
        view = self.window.player_view
        bundle = view.current_bundle
        if (
            bundle is None
            or bundle.profile.is_pitcher
            or self.selected_player_id != bundle.profile.id
            or view.current_chart_statcast_season == season
        ):
            return

        player_id = bundle.profile.id
        generation = getattr(self, "_player_generation", 0)
        epoch = provider_cache.stamp("Savant")

        def success(data: dict[str, Any]) -> None:
            if (
                self.selected_player_id == player_id
                and generation == getattr(self, "_player_generation", 0)
                and view.current_trend_season == season
                and provider_cache.stamp("Savant") == epoch
            ):
                view.set_chart_statcast(season, data)

        def failure(message: str) -> None:
            if (
                self.selected_player_id == player_id
                and generation == getattr(self, "_player_generation", 0)
                and view.current_trend_season == season
            ):
                self._default_error(message)

        self._run_latest(
            "player-chart-statcast",
            (player_id, season, generation, epoch),
            lambda: self.players.statcast.get_batter_metrics(player_id, season),
            success,
            failure,
        )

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
        season = getattr(self, "selected_player_season", None) or self.season
        if period == "yearly":
            self.window.player_view.set_pitcher_statcast_period(
                "yearly",
                {
                    "period": "yearly",
                    "label": str(season),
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
        view = self.window.league_view
        view.begin_refresh()
        self.window.set_busy(tr(f"Loading {season} standings…"))

        async def task() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            standings, league_stats = await asyncio.gather(
                self.league.standings(season), self.league.league_stats(season)
            )
            return standings, league_stats

        def success(payload: tuple[list[dict[str, Any]], list[dict[str, Any]]]) -> None:
            if season != self.season:
                view.cancel_refresh()
                return
            standings, league_stats = payload
            view.set_standings(standings, season)
            view.set_league_stats(league_stats)
            self.window.set_busy(tr(f"{season} standings updated"))

        def failure(message: str) -> None:
            if season != self.season:
                view.cancel_refresh()
                return
            view.refresh_failed()
            self._default_error(message)

        self._run_latest("standings", season, task, success, failure)

    def load_team_players(self, team_id: int, season: int) -> None:
        from services.team_player_leaders import team_fangraphs_war, team_player_board
        view = self.window.league_view
        key = (team_id, season)

        async def task():
            return await team_player_board(self.mlb, self.players.bref.local_store, team_id, season)

        def failed(_trace):
            empty = {"rows": [], "mlb_ok": False, "has_war": False, "as_of": ""}
            view.set_team_players(key, {"hitting": empty, "pitching": empty})

        self._run_latest("team-player-board", key, task,
                         lambda data: view.set_team_players(key, data), failed)

        async def fg_task():
            return await team_fangraphs_war(self.players.fangraphs, team_id, season)

        def fg_failed(_trace):
            empty = {"status":"error","rows":{},"as_of":""}
            view.set_team_fangraphs(key, {"hitting":empty,"pitching":empty})

        self._run_latest("team-fangraphs-war", key, fg_task,
                         lambda data: view.set_team_fangraphs(key, data), fg_failed)

    def load_team_rank_history(self, team_id: int, season: int, role: str) -> None:
        from services.team_rank_history import METRICS, team_rank_history
        if role not in METRICS:
            return
        view = self.window.league_view
        key = (team_id,season)

        async def task():
            return await team_rank_history(self.mlb,team_id,season,role)

        def success(data):
            view.set_rank_history(key, role, data)

        self._run_latest(f"team-rank-history-{role}", key, task, success,
                         lambda _trace: success({"status":"unavailable","rows":[],"games":0}))

    def load_team_stats(self, team_id: int) -> None:
        view = self.window.league_view
        # The active schedule may have changed since the last standings load.
        # Always fetch details for the season on screen, not an unrelated tab.
        season = view.displayed_season or self.season

        async def task() -> dict[str, Any]:
            return await self.league.team_stats(team_id, season)

        def current() -> bool:
            return view.detail_team_id == team_id and (view.displayed_season or self.season) == season

        def success(data):
            if current():
                view.set_team_stats(data)

        def failure(message: str):
            if current():
                view.set_team_stats({}, failed=True)
                self._default_error(message)

        self._run_latest("team-stats", (team_id, season), task, success, failure)

    def _default_error(self, trace: str) -> None:
        LOGGER.error("Worker failed:\n%s", trace)
        last_line = trace.strip().splitlines()[-1] if trace.strip() else "Unknown error"
        self.window.set_busy(tr(last_line))
        self.window.show_error("Dugout Atlas", last_line)

# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
