# What the numbers measure

## Identity comes first

The MLBAM ID from a selected player is the join key. Search aliases help find a candidate. They do not establish identity. [Season selection](../services/mlb_api.py) checks the requested group and year. [Shared matching rules](../services/stat_rules.py) prefer an explicit MLBAM match and reject conflicts. A provider key can resolve rows without an MLBAM ID. A name fallback needs an independently stored birth date and exactly one matching row.

The shared season reducer removes duplicates and prefers a single unambiguous total over club splits. Without a total, distinct team or stint keys allow addition of complete count fields and WAR. Rates are left out of that sum. This prevents a trade from doubling a season or averaging two percentages with different denominators.

## Batting

[Statcast aggregation](../services/statcast_service.py) takes the mean and maximum of measured exit velocities in mph. Hard Hit% is the share at or above 95 mph. Barrel% uses classification 6 among nonmissing `launch_speed_angle` classifications for measured velocities. If that column is absent it uses `barrel == 1` among classified rows. Sweet Spot% uses angles from 8° through 32° inclusive among measured velocities with an angle.

Whiff% divides misses by recognized swings. Swinging strikes, blocked swinging strikes and missed bunts count as misses. The swing set also includes fouls, foul tips, foul bunts and listed balls in play. Chase% divides swings outside the zone by pitches with a numeric zone outside 1–9. A zero denominator leaves the rate unavailable. The separate [Bat Tracking](BAT_TRACKING.md) leaderboard has its own swing population.

Expected results (xBA, xSLG, xwOBA) come from provider fields. Averaging contact-only estimates would lose plate appearances that ended without a batted ball. The app also reads wRC+ and fWAR from FanGraphs and bWAR from Baseball-Reference. WAR estimates wins above replacement under each provider’s model. Keep the provider, season and role fixed when ranking players. The app does not reproduce these models.

## Pitching

[Pitch analysis](../services/pitch_analysis.py) filters to the requested pitcher, regular-season game type and date year. When present, game year must also match. Unclassified pitches are counted separately. For each pitch type, only positive finite speed (mph) and spin (rpm) measurements enter their respective distributions. The summaries include the median, quartiles, 10th and 90th percentiles and sample standard deviation when at least two values exist.

Usage in a handedness or count split is the share of classified pitches in that condition. Whiff% uses swings at that pitch type within the split. Missing outcomes reduce coverage. A distribution with fewer than 30 valid observations is flagged. Matchup flags also account for the condition size, swing count and missing descriptions.

[Change](../services/pitch_change.py) assigns the cutoff date to the later period. Daily or Monday-start weekly groups show median and interquartile range. These are descriptive comparisons. They cannot establish injury, intent or cause. The change analysis leaves IVB and horizontal break unverified.

For pitcher K% and BB%, the shared rate helper uses valid strikeouts or walks divided by batters faced, multiplied by 100. It can fall back to a labeled FanGraphs rate if counts are unusable.

## A season over time

[OPS Race](../services/ops_race.py) accumulates regular-season counts before computing each point. OBP = (H + BB + HBP) / (AB + BB + HBP + SF). SLG = TB / AB. OPS = OBP + SLG. Both denominators must be positive. [Season Race](../services/season_race.py) uses cumulative FanGraphs WAR at each observed cutoff. Adding daily cumulative WAR values would count earlier games repeatedly.

[Check the implementation with fixtures](DEVELOPMENT.md) before changing a denominator or source mapping.
