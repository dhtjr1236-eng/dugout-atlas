"""Current player, four independent providers. No API calls or cache operations."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

from PyQt6.QtCore import QUrl, Qt
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout,
)

from config.i18n import tr
from config.theme_tokens import active_theme, tokens_for
from models.player import PlayerBundle
from services.player_name_localization import localized_player_name
from services.stat_rules import finite
from ui.scorebook import line_icon


_HOSTS = frozenset({
    "www.mlb.com", "statsapi.mlb.com", "baseballsavant.mlb.com",
    "fangraphs.com", "www.fangraphs.com", "library.fangraphs.com",
    "www.baseball-reference.com", "baseball-reference.com",
})


def safe_source_url(url: object) -> str:
    """Treat cached metadata as text unless both parsers agree on a known HTTPS origin."""
    if not isinstance(url, str) or "\\" in url or any(ord(c) < 33 or ord(c) == 127 for c in url):
        return ""
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc.lower() not in _HOSTS:
            return ""
        target = QUrl(url, QUrl.ParsingMode.StrictMode)
        if target.isValid() and target.host() == parsed.hostname and target.scheme() == "https":
            return url
    except ValueError:
        pass
    return ""


@dataclass(frozen=True, slots=True)
class SourceLine:
    name: str
    url: str
    metrics: str
    note: str


def _date_stamp(sources: list[dict]) -> str:
    # A cached record's as_of is not the source's own publication time.
    days = set()
    for entry in sources:
        try:
            stamp = datetime.fromisoformat(str(entry.get("as_of", "")))
        except ValueError:
            continue
        if stamp.tzinfo is not None:
            days.add(stamp.astimezone(UTC).date().isoformat())
    return next(iter(days)) if len(days) == 1 else ""


def _metric(value, precision: int, suffix: str, key: str) -> str:
    number = finite(value)
    if number is None or (key in {"PA", "G"} and (number < 0 or not number.is_integer())):
        return "N/A"
    if suffix == "%" and not 0 <= number <= 100:
        return "N/A"
    return f"{number:,.{precision}f}{suffix}"


def _line(name, url, data, fields, failed=False) -> SourceLine:
    sources = [data.get("_source")]
    if isinstance(data.get("_sources"), (tuple, list)):
        sources.extend(data["_sources"])
    sources = [s for s in sources if isinstance(s, dict)]
    if name == "Baseball-Reference":
        for source in sources:
            candidate = safe_source_url(source.get("url"))
            if candidate.startswith("https://www.baseball-reference.com/players/"):
                url = candidate
                break
    status = data.get("_status")
    values = [_metric(data.get(k), precision, suffix, key) if status != "unavailable" else "N/A"
              for k, key, precision, suffix in fields]
    metrics = "    ".join(f"{key} {value}" for (_, key, _, _), value in zip(fields, values))
    notes = []
    if all(v == "N/A" for v in values):
        notes.append(tr("Unavailable" if failed or data.get("_errors") or status == "unavailable"
                        else "No matching metrics"))
    else:
        if failed or "N/A" in values or status == "partial" or data.get("_errors"):
            notes.append(tr("Partial data"))
        if name == "MLB.com":
            notes.append(tr("Regular season"))
        if name == "Baseball Savant" and values[1] != "N/A":
            count = finite(data.get("Swings"))
            if count and count > 0 and count.is_integer():
                notes.append(f"Whiff%  n={count:,.0f}")
        local = [s for s in sources if s.get("local_file")] if name == "Baseball-Reference" else []
        stamp = _date_stamp(local or sources)
        if local:
            notes.append(f"{tr('File import')} {stamp}".rstrip())
        elif stamp:
            notes.append(f"{tr('Recorded')} {stamp}")
    return SourceLine(name, url, metrics, "  ·  ".join(notes) or tr("Season overview"))


def source_lines(bundle: PlayerBundle | None) -> list[SourceLine]:
    """Headline pairs only. Missing partners never borrow a value from another source."""
    mlb = "https://www.mlb.com/stats"
    savant = "https://baseballsavant.mlb.com/leaderboard/expected_statistics"
    fg = "https://www.fangraphs.com/leaders/major-league"
    bref = "https://www.baseball-reference.com/"
    if bundle is None:
        return [
            SourceLine("MLB.com", mlb, tr("Schedule and box scores"), "MLB Stats API"),
            SourceLine("Baseball Savant", savant, tr("Contact and pitching"), "Statcast  ·  Bat Tracking"),
            SourceLine("FanGraphs", fg, tr("Batting and pitching value"), "fWAR  ·  wRC+  ·  FIP"),
            SourceLine("Baseball-Reference", bref, tr("Season value and context"), "bWAR  ·  OPS+  ·  ERA+"),
        ]
    pitcher = bundle.profile.is_pitcher
    player_id = bundle.profile.id
    if type(player_id) is int and player_id > 0:
        mlb = f"https://www.mlb.com/player/{player_id}"
        savant = f"https://baseballsavant.mlb.com/savant-player/{player_id}"
    if type(bundle.season) is int and 1876 <= bundle.season <= 9999:
        fg += f"?stats={'pit' if pitcher else 'bat'}&season={bundle.season}&season1={bundle.season}"
    failures = {message.partition(":")[0] for message in bundle.errors if isinstance(message, str)}
    plus_key = "ERA+" if pitcher else "OPS+"
    return [
        _line("MLB.com", mlb, bundle.basic, (
            ("era", "ERA", 2, "") if pitcher else ("ops", "OPS", 3, ""),
            ("gamesPlayed", "G", 0, "") if pitcher else ("plateAppearances", "PA", 0, ""),
        ), "MLB basic stats" in failures),
        _line("Baseball Savant", savant, bundle.statcast, (
            ("xERA", "xERA", 2, "") if pitcher else ("xwOBA", "xwOBA", 3, ""),
            ("Whiff %", "Whiff", 1, "%"),
        ), "statcast" in failures),
        _line("FanGraphs", fg, bundle.fangraphs, (
            ("fWAR", "fWAR", 2, ""),
            ("FIP", "FIP", 2, "") if pitcher else ("wRC+", "wRC+", 0, ""),
        ), "fangraphs" in failures),
        _line("Baseball-Reference", bref, bundle.bref, (
            ("bWAR", "bWAR", 2, ""), (plus_key, plus_key, 0, ""),
        ), "bref" in failures),
    ]


class SourceGuide(QFrame):
    """An expandable score strip; the old import controls remain one click away."""

    def __init__(self, download: QPushButton, import_file: QPushButton):
        super().__init__()
        self.setObjectName("referenceDrawer")
        self._bundle = None
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 9, 16, 13)
        root.setSpacing(9)
        header = QHBoxLayout()
        self.context = QLabel()
        self.context.setTextFormat(Qt.TextFormat.PlainText)
        self.context.setWordWrap(True)
        self.context.setObjectName("sourceContext")
        header.addWidget(self.context, 1)
        header.addWidget(download)
        header.addWidget(import_file)
        root.addLayout(header)
        strip = QGridLayout()
        strip.setHorizontalSpacing(16)
        strip.setVerticalSpacing(2)
        self.fields = []
        for column in range(4):
            link = QToolButton()
            link.setObjectName("sourceLink")
            link.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            link.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            link.setCursor(Qt.CursorShape.PointingHandCursor)
            link.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            link.clicked.connect(lambda checked=False, i=column: self._open(i))
            strip.addWidget(link, 0, column, Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignLeft)
            metrics, note = QLabel(), QLabel()
            metrics.setObjectName("sourceMetrics")
            note.setObjectName("sourceNote")
            for row, label in enumerate((metrics, note), 1):
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                strip.addWidget(label, row, column)
            strip.setColumnStretch(column, 1)
            self.fields.append((link, metrics, note))
        root.addLayout(strip)
        self.refresh_theme_style()
        self.refresh_presentation()

    def bind(self, bundle: PlayerBundle | None):
        self._bundle = bundle
        self.refresh_presentation()

    def refresh_theme_style(self):
        color = tokens_for(active_theme())["--color-primary"]
        for button, _, _ in self.fields:
            button.setIcon(line_icon("external", color))

    def refresh_presentation(self):
        bundle = self._bundle
        if bundle is None:
            heading = tr("Select a player to see season stats by source.")
        else:
            profile = bundle.profile
            name = localized_player_name(profile.id, profile.full_name)
            role = tr("Pitching" if profile.is_pitcher else "Batting")
            heading = "  ·  ".join(filter(None, (
                name, str(bundle.season) if bundle.season else "", role, f"MLBAM {profile.id}",
            )))
        self.context.setText(heading)
        self.lines = source_lines(bundle)
        for (button, metrics, note), line in zip(self.fields, self.lines):
            button.setText(line.name)
            button.setToolTip(f"{tr('Open in browser')}\n{line.url}")
            button.setAccessibleName(f"{line.name}, {tr('Open in browser')}")
            metrics.setText(line.metrics)
            note.setText(line.note)
            if line.name in ("FanGraphs", "Baseball-Reference"):
                metrics.setToolTip(tr("fWAR and bWAR use different methods. Do not add them."))

    def _open(self, index):
        url = safe_source_url(self.lines[index].url)
        if url:
            QDesktopServices.openUrl(QUrl(url))
