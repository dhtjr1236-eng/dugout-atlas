# How Dugout Atlas loads a player

[main.py](main.py) reads preferences, configures logging and creates the data directories. It installs the running, player, scoring, convenience, comparison and localization extensions **before** constructing the Qt window and controller. Some extensions replace class methods at startup. In particular, [player enhancements](services/player_enhancements.py) installs the season-aware version of `AppController.load_player`. Test both the underlying method and the assembled application when changing navigation.

1. [MainWindow](ui/main_window.py) sends a selected MLBAM ID and game season to [AppController](controllers/app_controller.py). The controller records a request generation and the current provider versions.
2. [TaskThread](workers/qt_worker.py) runs work off the Qt event loop. [PlayerService](services/player_service.py) gets a profile and regular-season splits. Two-way players can receive separate batting and pitching bundles. The other role is linked in one direction.
3. Blocking provider reads run through `asyncio.to_thread`. Progress callbacks send copies of intermediate results and source states. One failed source can leave the others usable.
4. The controller checks the generation, player and provider versions before updating the screen. If a refresh invalidates the result, the season-aware load can retry once. Bat Tracking has a separate request after the bundle arrives.
5. [PlayerView](ui/player_view.py) renders cards, provider records and charts. [Data Sources](ui/source_guide.py) presents the selected record’s source context. A late reply must not navigate back to a player who is no longer selected.

## Provider contracts

- [MLB Stats API](services/mlb_api.py) supplies schedules, game feeds, lineups, profiles, season splits and standings. A game uses `gamePk`. Standings selection uses team ID across sorting.
- [Statcast](services/statcast_service.py) combines pitch-level data accessed through pybaseball with Savant leaderboards. [Bat Tracking](docs/BAT_TRACKING.md) has a separate CSV parser.
- [FanGraphs](services/fangraphs_service.py) reads major-league leaderboards and game logs. The season path can try pybaseball for empty responses or some failures. HTTP 403 and 429 stop that fallback.
- [Baseball-Reference](services/bref_service.py) prefers an [imported daily WAR file](services/bref_local_store.py) when resolving an uncached result. Otherwise it can read a daily table and a verified player page. A local snapshot skips the page request. Restricted access can disable subsequent requests.

See [identity and calculation rules](docs/ANALYSIS.md) for ambiguous records, split seasons and sample definitions.

## Freshness and failure

[Provider cache](services/provider_cache.py) shares in-flight work and tracks invalidation per provider. [Season TTLs](services/freshness.py) are 15 minutes for current-year Savant reads, one hour for other current-year reads and 30 days for other years where that helper is used. Live schedules and provider-specific caches follow their own paths. TTLs describe reuse, not a guarantee that new data exists.

[SQLiteManager](database/sqlite_manager.py) opens short-lived connections for persistent records and pitch snapshots. On detected corruption it preserves the original and uses a separate recovery database. JSON and binary caches, favorites and local imports have distinct lifetimes. [Paths](config/paths.py) separates bundled resources from writable storage. See [backup instructions](docs/USER_GUIDE.md).

[HTTP helpers](services/base_http.py) limit response sizes, restrict redirects to provider groups and handle retryable statuses with bounded delays. These checks apply to requests through those helpers. Third-party libraries have their own transports. The controller coalesces pending reads on selected channels, stops timers during shutdown and waits for workers before Qt objects are released.

[Development and verification](docs/DEVELOPMENT.md) · [Version 1 archive](docs/history/README.md)
