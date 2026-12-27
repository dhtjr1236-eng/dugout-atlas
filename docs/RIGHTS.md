# Distribution review

The original application code is licensed under [GPL-3.0-only](../LICENSE). Preserve the copyright and reasonable author attribution in [NOTICE](../NOTICE) when redistributing copies or modified versions (GPLv3 section 7(b)). The MIT notice in [the installer directory](../tools/installer/UPSTREAM.md) covers the adapted setup shell only.

The build uses the PyPI distribution of [PyQt6](https://pypi.org/project/PyQt6/). The release uses PyQt6 under GPLv3. The matching application source archive and build inventory are provided alongside each release. For the exact dependency versions in BUILD-DEPENDENCIES.txt, source is available from [PyQt6](https://pypi.org/project/PyQt6/), [PyQt6-sip](https://pypi.org/project/PyQt6-sip/), and [Qt source archives](https://download.qt.io/archive/qt/). Check Qt libraries and plugins separately. Inspect the collected license files and the exact build inventory. A list of package names alone does not establish permission to redistribute them.

The app contacts third parties. Review [MLB terms](https://www.mlb.com/official-information/terms-of-use) for MLB and Savant access, [Sports Reference data use](https://www.sports-reference.com/data_use.html) for Baseball-Reference, and permissions for [FanGraphs](https://www.fangraphs.com/) data. Check automated access, stored responses, screenshots, player names, test fixtures and exported reports separately. No data license is granted by this repository. Keep imported WAR tables, team logos, headshots and cache contents out of release payloads. Stop on access restrictions.

The project is independent of the leagues, teams and data providers. Review the source links in the player name files and the provenance of project artwork before publication.
