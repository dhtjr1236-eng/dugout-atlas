# Reading the Bat Tracking panel

[BatTrackingService](../services/bat_tracking_service.py) requests the [Baseball Savant leaderboard](https://baseballsavant.mlb.com/leaderboard/bat-tracking) CSV with equal start and end seasons, `type=batter`, `gameType=R` and `minSwings=1`. The app skips seasons before 2023. A row does not imply a full season of coverage or qualification for a leaderboard.

| Panel | CSV field | Display |
| --- | --- | --- |
| Bat speed | `avg_bat_speed` | mph |
| Swing length | `swing_length` | feet |
| Competitive swings | `swings_competitive` | count |
| Fast swings | `hard_swing_rate` | % |
| Squared up per swing | `squared_up_per_swing` | % of swings |
| Squared up per contact | `squared_up_per_bat_contact` | % of contacts |
| Blasts per swing | `blast_per_swing` | % of swings |

The provider supplies these aggregates. The app converts fractions in [0, 1] to percentage points. Speed and length must be positive, counts must be nonnegative integers, and every value must be finite. The parser drops ambiguous duplicate IDs. A missing ID, empty record or invalid header cannot produce an invented zero.

The controller requests the panel separately after loading a profile. Players share a season response in the in-process Savant cache. The panel checks the active request and provider generation before display. A failed refresh is distinct from a season with no row.

Compare the competitive swing count to the [pitch-based Whiff% sample](ANALYSIS.md) only after checking their definitions. The app does not derive one from the other.
