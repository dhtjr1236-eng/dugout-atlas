# ⚾ Dugout Atlas v2.0

A Windows desktop app for exploring MLB games and player data. Follow games and lineups during the season, or compare favorite players and past seasons during the offseason.

**[What's new in v2.0](docs/PATCH_v2.0.md)** · [한국어](README.ko.md) · [User guide](docs/USER_GUIDE.md) · [Changelog](CHANGELOG.md) · [All releases](https://github.com/dhtjr1236-eng/dugout-atlas/releases)

**This checkout is v2.0.** Public builds may differ from these sources. Check the version on the release page before installing.

[Bat Tracking](docs/BAT_TRACKING.md) · [Multilingual player search](docs/PLAYER_SEARCH_KO.md)

Windows 10/11 x64 · The packaged installer does not require Python.

## Features

- **Player profiles:** MLB portraits, summary cards, batting and pitching metrics, and season trends.
- **Advanced Compare:** Choose a season for each of two to four players, compare metrics and percentiles, and export the tables to CSV.
- **Season Race:** Compare same-season fWAR or OPS trends for players A and B, optionally including player C, and save an animation.
- **Games and lineups:** Explore schedules, scores, base runners, and player records.
- **Offseason home:** Filter favorites by player name or team and browse saved season records. Collapse the games sidebar when it is not needed.
- **Themes and languages:** Light and dark themes, a Neon accent, and Korean, English, and Japanese interfaces.

## Run v2.0 on Windows

- **Source:** Open the complete project folder or extract the matching source archive. With Python 3.12 or newer, run `install.bat` once, then `run.bat`. The installer script creates a virtual environment and runs the tests.
- **Local installer:** If you have `DugoutAtlas-v2.0-Setup.exe`, close any running instance and follow the wizard. No separate Python installation is needed. User data is kept outside the program directory.
- **Downloads:** Check [GitHub Releases](https://github.com/dhtjr1236-eng/dugout-atlas/releases) for available versions. Verify the checksum against the file from the same build. See the [packaging guide](docs/WINDOWS_PACKAGING_GUIDE_KO.md).

Internet access is required for live statistics, games and photos. Some records may be unavailable.

## Data and sources

Dugout Atlas uses MLB Stats API, FanGraphs, Baseball-Reference, and Baseball Savant / Statcast. Partial source failures do not hide successful data from other sources.

For storage locations and source behavior, see [USER_GUIDE.md](docs/USER_GUIDE.md) and [ARCHITECTURE.md](ARCHITECTURE.md).

---

Not an official client of MLB, FanGraphs, Baseball-Reference, or Baseball Savant.
