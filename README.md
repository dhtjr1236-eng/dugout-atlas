# Dugout Atlas

English · [한국어](README.ko.md) · [日本語](README.ja.md)

Dugout Atlas is a Windows desktop app for studying MLB games and player performance. Open a box score, follow a player into the season behind it, and compare the results with pitch and swing data.

**[Download for Windows x64](https://github.com/dhtjr1236-eng/dugout-atlas/releases/latest)** · [Installation and first game](docs/USER_GUIDE.md) · [What changed in 2.0](docs/PATCH_v2.0.md)

This branch documents **v2.0**. The download opens the latest published release. Check the version there before installing.

![Aaron Judge’s 2025 batting record, bat speed, swing length and exit velocity distribution in Dugout Atlas](docs/images/player.png)

## From a game to a season

Aaron Judge had one hit in four at-bats against Toronto on September 6, 2025. What does that line leave out? Open **Player** to see how often he hit the ball hard over the season. Then expand **Bat Tracking** to compare how often he squared up a pitch per swing and per contact. The difference is in which swings count.

The same workflow works for pitchers. Pick a pitch type, compare velocity and spin before and after a date, then check usage by count or batter side. The sample size for each measurement helps distinguish a shift in the distribution from a handful of pitches.

In **Compare**, select a source to keep the definitions consistent across players. Advanced comparison can export a CSV or show how a same-season race unfolded over time.

## Read the source behind a number

**Data Sources** shows the selected MLBAM ID, season and role. In [this capture](docs/images/sources.png), the app counted 1,149 swings for Whiff% and Savant reported 1,058 competitive swings for Bat Tracking. Those samples answer different questions. Baseball-Reference was unavailable, so bWAR stayed blank while FanGraphs fWAR remained visible.

[How the app counts pitches and swings](docs/ANALYSIS.md) · [Provider fields and units](docs/BAT_TRACKING.md)

## Run from source

Use a clean checkout with Python 3.13 x64. On Windows, `install.bat` prepares a virtual environment and runs the tests. Start the app with `run.bat`. The published installer includes its own runtime.

- [Architecture and data flow](ARCHITECTURE.md) covers Qt workers, player identity, caches and partial results.
- [Development and release checks](docs/DEVELOPMENT.md) covers environment setup, tests, packaging and artifact verification.
- [Change history](CHANGELOG.md) and [distribution review](docs/RIGHTS.md) cover earlier versions and third-party materials.

Dugout Atlas is independent of MLB, its clubs and the data providers. Live results depend on network access and provider availability.
