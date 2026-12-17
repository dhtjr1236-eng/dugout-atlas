# Dugout Atlas 2.0

## Follow a player from the box score

Open a game from Home with Enter or a double-click. The date controls step through the schedule one day at a time. Away and home scores stay aligned, including a real zero. When the game ends, home runs, walks, strikeouts and steals take the place of the live count. Open a player from that game to inspect the season in which it was played.

## Compare like with like

Open **Data Sources** to see which player, season and role each number describes. The player record now groups details by provider. The comparison screen can narrow the view to one provider. For two-way players with both records, switch between batting and pitching without combining their WAR values.

The existing fWAR/bWAR switch still works. If Baseball-Reference is unavailable, the app leaves its values missing. Import a permitted daily WAR file from the same panel.

## Look inside a swing

Bat Tracking adds regular-season bat speed, swing length and competitive swing count. Expand the panel to see fast swings, squared-up contact per swing and per contact, and blasts per swing. Coverage varies by season and player. The panel stays unavailable for unsupported seasons.

## Navigation and saved data

Use **Ctrl+K** to jump to search and **F5** to refresh. Sorting standings keeps the selected team by ID. Changing seasons discards late results for the previous selection. Reduced motion stops the request indicator animation and skips transitions.

Close the app and back up your data before updating. The Windows installer and source checkout keep separate default data folders. The installation does not migrate a source checkout automatically. Use the installer, source ZIP and SHA256SUMS from the same release.

The source ZIP includes installation and backup steps in `docs/USER_GUIDE.md` and the field definitions in `docs/BAT_TRACKING.md`.
