from __future__ import annotations

from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from config import i18n
from config.i18n import tr, tr_list
from services.stat_rules import finite
from services.team_localization import localized_team_name
from ui.components.comparison_visuals import ComparisonBarDelegate, RANGE_ROLE, VALUE_ROLE


# Preserve provider order until the reader chooses a column. The two GB fields
# are intentionally separate: the division deficit is not the wild-card deficit.
_STANDINGS = {
    "team": "Team", "wins": "W", "losses": "L", "pct": "Pct", "games_back": "GB",
    "division": "Division", "division_rank": "Div Rank", "wild_card_rank": "WC Rank",
    "league_rank": "League Rank",
}
_WILD_CARD = {
    "team": "Team", "wins": "W", "losses": "L", "pct": "Pct", "wild_card_games_back": "GB",
    "league": "League", "wild_card_rank": "WC Rank",
}
_TEAM_STATS = {k: k for k in ("R", "HR", "AVG", "OBP", "SLG", "OPS", "ERA", "WHIP", "SO")}
_NAME_FIELDS = {"team", "division", "league"}
_TEAM_ID = Qt.ItemDataRole.UserRole
_TEAM_NAMES = int(_TEAM_ID) + 1
_DETAIL = {
    "hitting": ("Batting", (("G", "gamesPlayed"), ("PA", "plateAppearances"), ("R", "runs"),
                            ("HR", "homeRuns"), ("AVG", "avg"), ("OBP", "obp"), ("SLG", "slg"),
                            ("OPS", "ops"), ("SO", "strikeOuts"))),
    "pitching": ("Pitching", (("G", "gamesPlayed"), ("IP", "inningsPitched"), ("R", "runs"),
                              ("HR", "homeRuns"), ("ERA", "era"), ("WHIP", "whip"),
                              ("SO", "strikeOuts"), ("BB", "baseOnBalls"))),
}


def _team_id(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _stat(value):
    # Keep MLB's supplied spelling, including .500 and the leader marker "-".
    if value == "-":
        return "-"
    return str(value).strip() if finite(value) is not None else "—"


class _Cell(QTableWidgetItem):
    """Sort by number rather than formatted text, keeping missing values last."""

    def __init__(self, text, numeric):
        super().__init__(text)
        self.key = finite(text) if numeric else text.casefold()
        if numeric:
            self.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def __lt__(self, other):
        if self.key is None or other.key is None:
            if self.key is None and other.key is None:
                return self.text() < other.text()
            descending = self.tableWidget().horizontalHeader().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
            return (self.key is None) if descending else (other.key is None)
        return self.key < other.key


class LeagueView(QWidget):
    refresh_requested = pyqtSignal()
    team_selected = pyqtSignal(int)
    team_players_requested = pyqtSignal(int, int)
    ranked_player_requested = pyqtSignal(int, int)
    rank_history_requested = pyqtSignal(int, int, str)
    ranked_game_requested = pyqtSignal(int, str)

    def __init__(self) -> None:
        super().__init__()
        self.displayed_season = None
        self._rank_dialog = None
        self.rank_key = None
        self._standings = []
        self._stats = []
        self._loading = False
        self._failed = False
        self.detail_team_id = None
        self._detail = None
        self._detail_failed = False
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(9)
        controls = QHBoxLayout()
        self.title = QLabel(tr("Standings"))
        self.title.setObjectName("title")
        controls.addWidget(self.title)
        controls.addStretch()
        self.team_search = QLineEdit()
        self.team_search.setClearButtonEnabled(True)
        self.team_search.setPlaceholderText(tr("Search teams"))
        self.team_search.setAccessibleName(self.team_search.placeholderText())
        self.team_search.setMaximumWidth(290)
        controls.addWidget(self.team_search, 1)
        self.refresh_button = QPushButton(tr("Refresh Standings"))
        self.refresh_button.clicked.connect(self.refresh_requested)
        self.rank_button = QPushButton(tr("Team player rankings"))
        self.rank_button.setToolTip(tr("Right-click a team to see its players."))
        self.rank_button.clicked.connect(lambda: self._rank_row(self.tabs.currentWidget(), self.tabs.currentWidget().currentRow()))
        controls.addWidget(self.rank_button)
        controls.addWidget(self.refresh_button)
        root.addLayout(controls)

        self.meta = QLabel()
        self.meta.setObjectName("scoreKey")
        self.meta.setWordWrap(True)
        root.addWidget(self.meta)
        self.tabs = QTabWidget()
        self.standings_table = self._table(_STANDINGS, "Standings")
        self.wildcard_table = self._table(_WILD_CARD, "Wild Card")
        self.league_stats_table = self._table({"team": "Team", **_TEAM_STATS}, "League Stats")
        root.addWidget(self.tabs, 1)
        self.team_search.textChanged.connect(self._filter)
        self.tabs.currentChanged.connect(self._filter)

        detail = QFrame()
        detail.setObjectName("panel")
        panel = QVBoxLayout(detail)
        panel.setContentsMargins(14, 10, 14, 10)
        panel.setSpacing(5)
        self.team_title = QLabel()
        self.team_title.setObjectName("homeSection")
        self.team_title.setTextFormat(Qt.TextFormat.PlainText)
        self.team_title.setWordWrap(True)
        self.team_stats_label = QLabel()
        self.team_stats_label.setWordWrap(True)
        self.team_stats_label.setTextFormat(Qt.TextFormat.PlainText)
        self.team_stats_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        panel.addWidget(self.team_title)
        panel.addWidget(self.team_stats_label)
        root.addWidget(detail)
        self._filter()
        self._render_team()

    def _table(self, fields, title):
        table = QTableWidget(0, len(fields))
        table.fields = fields
        table.setAccessibleName(tr(title))
        table.setHorizontalHeaderLabels(tr_list(fields.values()))
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.verticalHeader().hide()
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        header = table.horizontalHeader()
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setMinimumSectionSize(54)
        for column, key in enumerate(fields):
            if key == "pct":
                table.setItemDelegateForColumn(column, ComparisonBarDelegate(table))
            if key in {"division", "league", "wild_card_rank", "division_rank", "league_rank"}:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
            item = table.horizontalHeaderItem(column)
            item.setToolTip(tr("Sort by column heading. A dash (—) means no data."))
        table.setSortingEnabled(True)
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(lambda p: self._rank_context(table, p))
        table.cellDoubleClicked.connect(lambda row, _: self._open_team(table, row))
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), table)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(lambda t=table: self._open_team(t, t.currentRow()))
        self.tabs.addTab(table, tr(title))
        return table

    def _populate(self, table, rows):
        # QTableWidget moves rows immediately on writing a sorted column. Fill
        # first, then restore the user's sort once, keeping the ID on the name.
        old = table.item(table.currentRow(), 0)
        selected = old.data(_TEAM_ID) if old else None
        table.setSortingEnabled(False)
        table.setRowCount(len(rows))
        table.verticalHeader().setDefaultSectionSize(max(36, table.fontMetrics().height() + 17))
        for row, record in enumerate(rows):
            tid = _team_id(record.get("team_id"))
            team = str(record.get("team") or "").strip()
            names = {lang: localized_team_name(tid, team, lang) for lang in i18n.LANGUAGES}
            for col, key in enumerate(table.fields):
                raw = record.get(key)
                if key == "team":
                    raw = names[i18n._language]
                text = str(raw or "—") if key in _NAME_FIELDS else _stat(raw)
                item = _Cell(text, key not in _NAME_FIELDS)
                if key == "team":
                    item.setData(_TEAM_ID, tid)
                    item.setData(_TEAM_NAMES, " ".join(names.values()).casefold())
                    item.setToolTip(team or text)
                if key == "pct" and item.key is not None and 0 <= item.key <= 1:
                    item.setData(VALUE_ROLE, item.key)
                    item.setData(RANGE_ROLE, (0., 1.))
                if key in {"team", "pct", "OPS", "ERA"}:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                table.setItem(row, col, item)
        table.setSortingEnabled(True)
        table.setCurrentCell(-1, -1)
        if selected:
            for row in range(table.rowCount()):
                if table.item(row, 0).data(_TEAM_ID) == selected:
                    table.setCurrentCell(row, 0)
                    break
        self._filter()

    def _filter(self):
        query = self.team_search.text().casefold().strip()
        table = self.tabs.currentWidget()
        shown = 0
        for row in range(table.rowCount()):
            item = table.item(row, 0)
            matched = query in item.data(_TEAM_NAMES)
            table.setRowHidden(row, not matched)
            shown += int(matched)
        parts = ["MLB Stats API"]
        if self.displayed_season is not None:
            parts.append(f"{self.displayed_season} {tr('Season')}")
        count = table.rowCount()
        if count:
            parts.append(f"{tr('Teams shown')}  {shown} / {count}")
        if self._loading:
            parts.append(tr("Loading…"))
        elif self._failed:
            parts.append(tr("조회 실패 · 다시 시도"))
        elif not shown:
            parts.append(tr("No matching teams.") if count else tr("No data"))
        self.meta.setText("     ·     ".join(parts))

    def begin_refresh(self):
        self._loading = True
        self._failed = False
        self._filter()

    def cancel_refresh(self):
        """A different season was selected. Keep the last labelled table intact."""
        self._loading = self._failed = False
        self._filter()

    def refresh_failed(self):
        self._loading = False
        self._failed = True
        self._filter()

    def set_standings(self, rows: list[dict[str, Any]], season=None) -> None:
        self._loading = self._failed = False
        if self._rank_dialog is not None and self.displayed_season != season:
            self._rank_dialog.close()
        self.displayed_season = season
        self._standings = rows
        self.detail_team_id = self._detail = None
        self._detail_failed = False
        self._render_team()
        self._fill_standings()

    def _fill_standings(self):
        self._populate(self.standings_table, self._standings)
        wc = [row for row in self._standings if row.get("wild_card_rank")]
        wc.sort(key=lambda row: (row.get("league") or "", self._rank(row.get("wild_card_rank"))))
        self._populate(self.wildcard_table, wc)

    def set_league_stats(self, rows: list[dict[str, Any]]) -> None:
        self._stats = rows
        self._populate(self.league_stats_table, rows)

    def _open_team(self, table, row):
        if row < 0 or row >= table.rowCount() or table.isRowHidden(row):
            return
        team_id = table.item(row, 0).data(_TEAM_ID)
        if team_id <= 0:
            return
        self.detail_team_id = team_id
        self._detail = None
        self._detail_failed = False
        self._render_team()
        self.team_selected.emit(team_id)


    def _rank_row(self, table, row):
        if row < 0 or row >= table.rowCount() or table.isRowHidden(row):
            return
        item = table.item(row, 0)
        team_id = item.data(_TEAM_ID) if item else None
        if not team_id or not self.displayed_season:
            return
        if self._rank_dialog is not None:
            self._rank_dialog.close()
        from ui.team_player_board import TeamPlayerBoard
        key = (team_id, self.displayed_season)
        dialog = TeamPlayerBoard(item.text(), self.displayed_season, self)
        dialog.player_open.connect(lambda pid, yr=key[1]: self.ranked_player_requested.emit(pid, yr))
        dialog.history_requested.connect(lambda role, k=key: self.rank_history_requested.emit(*k, role))
        dialog.game_open.connect(self.ranked_game_requested.emit)
        self._rank_dialog = dialog
        self.rank_key = key
        dialog.finished.connect(lambda _: self._rank_closed(dialog))
        dialog.show()
        self.team_players_requested.emit(*key)

    def _rank_closed(self, dialog):
        if self._rank_dialog is dialog:
            self._rank_dialog = None
            self.rank_key = None

    def set_team_players(self, key, data):
        if key == self.rank_key and self._rank_dialog is not None:
            self._rank_dialog.set_result(data)

    def set_team_fangraphs(self, key, data):
        if key == self.rank_key and self._rank_dialog is not None:
            self._rank_dialog.set_fangraphs(data)

    def set_rank_history(self, key, role, data):
        if key == self.rank_key and self._rank_dialog is not None:
            self._rank_dialog.set_history(role, data)

    def _rank_context(self, table, point):
        row = table.indexAt(point).row()
        # Keyboard context menu events do not necessarily carry a cell point.
        if row < 0 and point.x() < 0:
            row = table.currentRow()
        self._rank_row(table, row)

    def _standing_double_click(self, row, _column):
        self._open_team(self.standings_table, row)

    def set_team_stats(self, stats: dict[str, Any], *, failed=False) -> None:
        self._detail = stats
        self._detail_failed = failed
        self._render_team()

    def _render_team(self):
        team = next((row.get("team") for row in self._standings + self._stats
                     if _team_id(row.get("team_id")) == self.detail_team_id), "")
        name = localized_team_name(self.detail_team_id, team or "", i18n._language)
        self.team_title.setText(name or tr("Team Stats"))
        if self._detail_failed:
            self.team_stats_label.setText(tr("조회 실패 · 다시 시도"))
            return
        if self._detail is None:
            self.team_stats_label.setText(tr("Loading…") if self.detail_team_id else
                                          tr("Double-click a team or press Enter for season stats."))
            return
        lines = []
        for group, (caption, fields) in _DETAIL.items():
            data = self._detail.get(group)
            if not isinstance(data, dict):
                continue
            values = [f"{label}  {_stat(data[key])}" for label, key in fields if key in data]
            if values:
                lines.append(tr(caption) + "     " + "   ·   ".join(values))
        self.team_stats_label.setText("\n".join(lines) or tr("No team stats returned."))

    def refresh_presentation(self):
        self._fill_standings()
        self._populate(self.league_stats_table, self._stats)
        self._render_team()

    @staticmethod
    def _rank(value: Any) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 999
