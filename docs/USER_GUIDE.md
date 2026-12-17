# Using Dugout Atlas on Windows

[한국어](WINDOWS_PACKAGING_GUIDE_KO.md) · [日本語](GUIDE.ja.md)

## Install or update

1. Open the [latest published release](https://github.com/dhtjr1236-eng/dugout-atlas/releases/latest). Choose the x64 Setup executable and its matching SHA256SUMS file. The installer includes Python. GitHub’s automatic source archives are for developers.
2. In PowerShell, run `Get-FileHash -Algorithm SHA256 .\DugoutAtlas-v2.0-Setup.exe` with the version you downloaded. Compare the full hash against the installer line. Stop if it differs. A checksum alone cannot authenticate a publisher.
3. Close all running copies. Back up the data folder before updating. Select the existing installation directory for an update. The default is `%LOCALAPPDATA%\Programs\Dugout Atlas`.
4. Start the app. On a new profile, open **설정** at the upper right, select your language, save and restart. Settings also includes theme, accent, reduced motion and refresh controls.

## Follow a game

Choose a date with the arrows or calendar. The visitor appears first. A dash indicates a missing score. Double-click a game or select it and press Enter. Gameday includes the line score, batting and pitching tables, plays and scoring plays. After the game, the top panel shows home runs, walks, strikeouts and steals. Opening a player here carries over the game season.

Use **Ctrl+K** to search in English, Korean or Japanese. Check the team and position, then use the arrows and Enter. Check the season beside the profile before reading the cards. The profile may contain current biographical details. The chart season is a separate control. A two-way player can switch roles when the season has both records.

## Check a result

Open **Data Sources** to inspect the player ID, season, role, sample and recorded date. A recorded date refers to local retrieval in UTC. Expand **Bat Tracking** for swing and contact denominators. Select the WAR heading to switch between providers. Use one provider across a comparison. An unavailable value is different from zero.

If Baseball-Reference declines a request, leave the field unavailable or use **B-Ref downloads** and **Import B-Ref file** with a permitted daily batting or pitching WAR file. Check the file date and role. A local WAR snapshot may lack OPS+ or ERA+. Do not repeatedly retry blocked requests.

**F5** invokes Refresh. To refresh one provider, wait for requests to finish and use Settings. Some results are cached only in memory. A cold start needs network access for fresh data.

## Keep your data

The installed app defaults to `%LOCALAPPDATA%\Dugout Atlas`. Source runs default to the project directory and can copy data to another location in Settings. Restart to use the new path. The original remains. The two editions have separate data path preferences.

Close the app. Back up `data/` including `favorites.json`, `bref/` and `mlb_advanced_gameday.sqlite3` with any `-wal` and `-shm` sidecars. Keep `config/player_names_override.json`, personal images and exports. Preferences use Qt user settings separately. Restore to an empty destination with the same relative paths and verify favorites and imported records before retiring the original. Never merge live database files.

If the app reports a damaged cache, preserve the original and recovery files before investigating. Use Settings for cache cleanup. Deleting the source checkout’s `cache/` directory also removes Python code. Review logs and diagnostics for personal information before sharing.
