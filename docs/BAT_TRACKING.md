# Bat Tracking in Dugout Atlas 2.0

The player screen reads official Baseball Savant regular-season hitter aggregates from
[Bat Tracking Leaderboard](https://baseballsavant.mlb.com/leaderboard/bat-tracking);
the app requests a single selected season from the same page's CSV export.
The regular-season filter is `R`; minimum swings is 1 so non-qualified players can
appear. Always compare the sample count when interpreting small samples.
Statcast bat tracking begins in the second half of 2023.

| Display | Savant CSV | Units / denominator |
| --- | --- | --- |
| Bat Speed | `avg_bat_speed` | mph, official competitive-swing average |
| Swing Length | `swing_length` | feet, official competitive-swing average |
| Fast Swing Rate | `hard_swing_rate` | %, 75 mph or faster per Savant |
| Squared-Up / Swing | `squared_up_per_swing` | %, per swing |
| Squared-Up / Contact | `squared_up_per_bat_contact` | %, per contact |
| Blast Rate | `blast_per_swing` | %, per swing |
| Competitive Swings | `swings_competitive` | count |

Rows are selected by MLBAM ID, never by player name. Only the rate units are
converted (fraction to percentage points). Missing, invalid, ambiguous duplicate,
and untracked records are never substituted with zero. There are no inferred
measurements, unofficial leaderboards, or swing-length rankings. Attack angles
are not available in this CSV and are not approximated.

The lookup runs on the existing Qt worker after the main player profile
appears. Per-season requests share the existing in-process Savant provider cache
and refresh boundary; switching players or seasons does not publish stale
responses. This feature does not change the SQLite schema or cache files.

Live source check: MLBAM 660271 (Shohei Ohtani) returned 74.69493026 mph,
7.885357873 ft and 1,039 competitive swings for 2026; 2022 correctly had no supported
data. This is a source snapshot, not a hardcoded display or a guaranteed
current value. Offline use can show cached data only while that cache is fresh
in the same process.
