# Distribution review

The repository has no top-level software license. Verify ownership and the terms for the application source before distributing binaries. The MIT notice in [the installer directory](../tools/installer/UPSTREAM.md) covers the adapted setup shell only.

The build uses the PyPI distribution of [PyQt6](https://pypi.org/project/PyQt6/). Review its GPL v3 terms or confirm applicable commercial licensing. Check Qt libraries and plugins separately. Inspect the collected license files and the exact build inventory. A list of package names alone does not establish permission to redistribute them.

The app contacts third parties. Review [MLB terms](https://www.mlb.com/official-information/terms-of-use) for MLB and Savant access, [Sports Reference data use](https://www.sports-reference.com/data_use.html) for Baseball-Reference, and permissions for [FanGraphs](https://www.fangraphs.com/) data. Check automated access, stored responses, screenshots, player names, test fixtures and exported reports separately. No data license is granted by this repository. Keep imported WAR tables, team logos, headshots and cache contents out of release payloads. Stop on access restrictions.

The project is independent of the leagues, teams and data providers. Review the source links in the player name files and the provenance of project artwork before publication.
