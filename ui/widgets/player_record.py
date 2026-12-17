"""A season-scoped, source-selectable scorebook for the player page.

Painting and switching sources only touches the loaded PlayerBundle. No ranking,
WAR substitution or additional provider requests are performed here.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from matplotlib.figure import Figure
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QTabBar, QVBoxLayout,
)

from config.i18n import tr
from config.theme_tokens import active_theme, chart_colors, tokens_for
from models.player import PlayerBundle
from services.stat_rules import finite, pitcher_rate, points
from ui.components import HudPanel


SOURCES = ("Season overview", "MLB.com", "FanGraphs", "Baseball-Reference", "Baseball Savant")
# Only the loaded, regular-season records are used. Keep the providers' own field
# names; in particular, don't confuse bat tracking's competitive swings with swings.
_MLB_BAT = (
    ("G", "gamesPlayed"), ("PA", "plateAppearances"), ("AB", "atBats"), ("R", "runs"),
    ("H", "hits"), ("2B", "doubles"), ("3B", "triples"), ("HR", "homeRuns"),
    ("RBI", "rbi"), ("BB", "baseOnBalls"), ("SO", "strikeOuts"), ("SB", "stolenBases"),
    ("AVG", "avg"), ("OBP", "obp"), ("SLG", "slg"), ("OPS", "ops"),
)
_MLB_PIT = (
    ("G", "gamesPlayed"), ("GS", "gamesStarted"), ("W", "wins"), ("L", "losses"),
    ("SV", "saves"), ("HLD", "holds"), ("IP", "inningsPitched"), ("BF", "battersFaced"),
    ("SO", "strikeOuts"), ("BB", "baseOnBalls"), ("H", "hits"), ("HR", "homeRuns"),
    ("ER", "earnedRuns"), ("ERA", "era"), ("WHIP", "whip"), ("AVG", "avg"),
)
_FG_BAT = ("fWAR", "wRC+", "wOBA", "ISO", "BABIP", "BB%", "K%", "PA",
           "AVG", "OBP", "SLG", "OPS", "HR", "RBI", "SB", "CS")
_FG_PIT = ("fWAR", "ERA", "WHIP", "FIP", "xFIP", "K%", "BB%")
_BAT_OVERVIEW = ("AVG", "OBP", "SLG", "HR", "RBI", "SB", "wRC+", "OPS+")
_PIT_OVERVIEW = ("IP", "WHIP", "K%", "BB%", "FIP", "xFIP", "ERA+", "xERA")
_RATIOS = {"AVG", "OBP", "SLG", "OPS", "wOBA", "ISO", "BABIP", "xBA", "xSLG", "xwOBA"}
_COUNTS = {"G", "GS", "W", "L", "SV", "HLD", "PA", "AB", "R", "H", "2B", "3B", "HR",
           "RBI", "BB", "SO", "SB", "CS", "BF", "ER", "Swings", "Pitches"}
_SPEEDS = {"Avg EV", "Avg EV Allowed", "Max EV"}


def display_metric(label: str, raw: object) -> str:
    """Keep baseball precision, including whole counts and IP in outs notation."""
    percent = label.endswith("%")
    number = points(raw) if percent else finite(raw)
    if number is None:
        return "N/A"
    if percent:
        return f"{number:.1f}%"
    if label in _COUNTS:
        return f"{int(number):,}" if number >= 0 and number.is_integer() else "N/A"
    if label == "IP":
        # .1 and .2 represent one or two outs, never decimal fractions of an inning.
        text = str(raw).strip()
        innings, _, outs = text.partition(".")
        if innings.isdecimal() and outs in ("", "0", "1", "2"):
            return f"{innings}.{outs or '0'}"
        return "N/A"
    if label in _RATIOS:
        return f"{number:.3f}"
    if label in {"wRC+", "OPS+", "ERA+"}:
        return f"{number:.0f}"
    if label in _SPEEDS:
        return f"{number:.1f} mph" if number > 0 else "N/A"
    return f"{number:.2f}"


@dataclass(frozen=True)
class Reading:
    label: str
    text: str
    source: str


def savant_readings(data: dict, pitching: bool) -> list[Reading]:
    metrics = (("Avg EV Allowed", "Average Exit Velocity Allowed"), ("xERA", "xERA")) if pitching else (
        ("Avg EV", "Average Exit Velocity"), ("Max EV", "Max Exit Velocity"),
        ("Hard Hit %", "Hard Hit %"), ("Barrel %", "Barrel %"), ("Sweet Spot %", "Sweet Spot %"),
    )
    metrics += tuple((key, key) for key in ("xBA", "xSLG", "xwOBA", "Chase %", "Whiff %", "Swings"))
    return [Reading(name, display_metric(name, data.get(key)), SOURCES[4]) for name, key in metrics]


def available_bundle(bundle: PlayerBundle) -> PlayerBundle:
    """Exclude stale values from explicitly unavailable providers without mutating the snapshot."""
    missing = {key: {} for key in ("basic", "fangraphs", "bref", "statcast", "defense")
               if getattr(bundle, key).get("_status") == "unavailable"}
    return replace(bundle, **missing) if missing else bundle


def pitch_distribution(pitches: list[dict]) -> Figure:
    """Report raw pitch mix without re-normalizing a partial sample into a whole pie."""
    palette = chart_colors()
    plot = Figure(figsize=(6.6, 2.6), facecolor=palette["figure"])
    rows = [(str(row.get("pitch_type") or "N/A"), rate, display_metric("Pitches", row.get("Pitches")))
            for row in pitches if (rate := points(row.get("Usage %"))) is not None]
    if not rows:
        return plot
    rows.sort(key=lambda row: row[1], reverse=True)
    plot.subplots_adjust(left=.10, right=.785, bottom=.17, top=.94)
    ax = plot.add_subplot(111, facecolor=palette["axes"])
    ax.set_xlim(0, 100)
    ax.set_xticks(range(0, 101, 25), [f"{rate}%" for rate in range(0, 101, 25)])
    ax.set_yticks(range(len(rows)), [code for code, _, _ in rows])
    ax.tick_params(axis="both", length=0, labelsize=9, colors=palette["muted"], pad=6)
    ax.spines[:].set_visible(False)
    ax.set_ylim(len(rows) - .5, -.5)
    thickness = min(.38, len(rows) * .10)
    for i, (_, rate, count) in enumerate(rows):
        ax.barh(i, 100, height=thickness, color=palette["border"], alpha=.35)
        ax.barh(i, rate, height=thickness, color=palette["primary"])
        label = f"{rate:.1f}%" + (f" · n={count}" if count != "N/A" else "")
        ax.text(1.02, i, label, transform=ax.get_yaxis_transform(), va="center",
                color=palette["text"], fontsize=9)
    return plot


def season_lines(bundle: PlayerBundle) -> list[list[Reading]]:
    """Return independent provider lines and a mixed overview with per-value attribution."""
    bundle = available_bundle(bundle)
    pitching = bundle.profile.is_pitcher
    mlb = {name: Reading(name, display_metric(name, bundle.basic.get(key)), SOURCES[1])
           for name, key in (_MLB_PIT if pitching else _MLB_BAT)}
    fg = {name: Reading(name, display_metric(name, bundle.fangraphs.get(name)), SOURCES[2])
          for name in (_FG_PIT if pitching else _FG_BAT)}
    bref = {name: Reading(name, display_metric(name, bundle.bref.get(name)), SOURCES[3])
            for name in ("bWAR", "ERA+" if pitching else "OPS+")}
    savant = savant_readings(bundle.statcast, pitching)
    # Prefer MLB for official scoring, then fall back to the separate FanGraphs line.
    selected = {**fg, **bref, **{item.label: item for item in savant}}
    for key, reading in mlb.items():
        if key not in selected or reading.text != "N/A":
            selected[key] = reading
    if pitching:
        for key in ("K%", "BB%"):
            rate, source = pitcher_rate(bundle, key)
            selected[key] = Reading(key, display_metric(key, rate), source)
    overview = [selected[key] for key in (_PIT_OVERVIEW if pitching else _BAT_OVERVIEW)]
    return [overview, list(mlb.values()), list(fg.values()), list(bref.values()), savant]


class _ReadingCell(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("seasonReading")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 2, 6, 2)
        layout.setSpacing(1)
        self.label = QLabel()
        self.label.setObjectName("scoreKey")
        self.label.setWordWrap(True)
        self.value = QLabel()
        self.value.setObjectName("metricValue")
        self.value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.source = QLabel()
        self.source.setObjectName("subtitle")
        for item in (self.label, self.value, self.source):
            layout.addWidget(item)
        layout.addStretch()

    def set_reading(self, item: Reading, mixed: bool):
        name = tr(item.label)
        self.label.setText(name)
        self.value.setText(item.text)
        self.value.setEnabled(item.text != "N/A")
        self.source.setVisible(mixed)
        short_name = {SOURCES[3]: "B-Ref", SOURCES[4]: "Savant"}
        source = "MLB.com" if item.source.startswith("MLB ·") else short_name.get(item.source, item.source)
        self.source.setText(source if item.text != "N/A" else tr("No data"))
        description = f"{name}  {item.text}" + (f" · {item.source}" if item.source else "")
        self.setToolTip(description)
        self.value.setAccessibleName(description)


class SeasonBook(HudPanel):
    """A single record line, rather than four permanent grids of repeated metrics."""

    def __init__(self):
        super().__init__()
        self.setObjectName("playerBook")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 4, 10, 10)
        outer.setSpacing(8)
        head = QHBoxLayout()
        self.tabs = QTabBar()
        self.tabs.setObjectName("playerSources")
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        for title in SOURCES:
            self.tabs.addTab(tr(title))
        self.scope = QLabel()
        self.scope.setObjectName("subtitle")
        head.addWidget(self.tabs, 1)
        head.addWidget(self.scope)
        outer.addLayout(head)
        self.grid = QGridLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(0)
        self.grid.setVerticalSpacing(8)
        outer.addLayout(self.grid)
        self.note = QLabel()
        self.note.setObjectName("subtitle")
        self.note.setWordWrap(True)
        self.note.hide()
        outer.addWidget(self.note)
        self.cells = [_ReadingCell() for _ in range(max(len(_MLB_BAT), len(_MLB_PIT), len(_FG_BAT)))]
        for cell in self.cells:
            cell.setParent(self)
            cell.hide()
        self._lines = []
        self._compact = None
        self._season = None
        self._pitching = False
        self._columns = 0
        self.tabs.currentChanged.connect(self._select)
        self.refresh_theme_style()
        self.refresh_presentation()
        self.hide()

    def bind(self, bundle: PlayerBundle, season: int | None):
        self._season = season
        self._pitching = bundle.profile.is_pitcher
        self._lines = season_lines(bundle)
        self._select(self.tabs.currentIndex())
        self.show()

    def refresh_theme_style(self):
        colors = tokens_for(active_theme())
        self.setStyleSheet(
            "QTabBar#playerSources, QTabBar#playerSources::tab { background: transparent; }"
            "QTabBar#playerSources::tab { padding: 7px 9px; border-bottom: 2px solid transparent; }"
            f"QTabBar#playerSources::tab:selected {{color: {colors['--color-primary']}; "
            f"border-bottom: 2px solid {colors['--color-primary']}; }}"
            f"QTabBar#playerSources::tab:hover {{background: {colors['--color-surface-selected']}; }}"
            "QFrame#seasonReading {background: transparent; border: 0; "
            f"border-left: 1px solid {colors['--color-border']}; }}"
            f"QFrame#seasonReading QLabel:disabled {{color: {colors['--color-text-subtle']};}}"
        )

    def refresh_presentation(self):
        self.tabs.setAccessibleName(tr("Data Sources"))
        self._compact = None
        self._tab_titles()
        self._select(self.tabs.currentIndex())

    def _tab_titles(self):
        full = [tr(name) for name in SOURCES]
        need = sum(self.tabs.fontMetrics().horizontalAdvance(title) + 25 for title in full)
        compact = self.width() - self.scope.sizeHint().width() - 35 < need
        if compact == self._compact:
            return
        self._compact = compact
        for index, title in enumerate(full):
            self.tabs.setTabToolTip(index, title)
            label = {0: tr("Overview"), 3: "B-Ref", 4: "Savant"}.get(index, title)
            self.tabs.setTabText(index, label if compact else title)

    def _select(self, index: int):
        if not self._lines or index < 0:
            return
        rows = self._lines[index]
        for cell, reading in zip(self.cells, rows):
            cell.set_reading(reading, not index)
        for cell in self.cells[len(rows):]:
            cell.hide()
        missing = all(row.text == "N/A" for row in rows)
        notice = tr("No data") if missing else ""
        if index == 3 and not missing:
            notice = tr("bWAR and fWAR use different methods. They are not added together.")
        self.note.setText(notice)
        self.note.setVisible(bool(notice))
        self._columns = 0
        self._reflow()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()

    def _reflow(self):
        if not self._lines:
            return
        role = tr("Pitching" if self._pitching else "Batting")
        year = str(self._season) if self._season else tr("Regular season")
        self.scope.setText(f"{year} · {role}")
        self._tab_titles()
        rows = self._lines[self.tabs.currentIndex()]
        if all(row.text == "N/A" for row in rows):
            for cell in self.cells:
                cell.hide()
            return
        width = self.contentsRect().width() - 20
        cells = self.cells[:len(rows)]
        minimum = max(92, *(max(c.value.sizeHint().width(),
                               c.source.sizeHint().width() if not self.tabs.currentIndex() else 0,
                               c.label.minimumSizeHint().width()) + 20 for c in cells))
        columns = min(len(cells), next((n for n in (8, 4, 2, 1) if n * minimum <= width), 1))
        if columns == self._columns:
            return
        self._columns = columns
        while self.grid.count():
            self.grid.takeAt(0)
        for pos, cell in enumerate(cells):
            self.grid.addWidget(cell, pos // columns, pos % columns)
            cell.show()
        for col in range(8):
            self.grid.setColumnStretch(col, int(col < columns))


# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
