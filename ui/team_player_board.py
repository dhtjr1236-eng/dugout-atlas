"""Nonmodal team player rankings; reads the season shown in LeagueView."""
from __future__ import annotations
from PyQt6.QtCore import Qt, pyqtSignal
from config import i18n
from PyQt6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QStackedWidget,
                            QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout)
from config.i18n import tr
from services.player_name_localization import localized_player_name
from services.stat_rules import finite
from services.team_rank_history import METRICS
from services.team_player_leaders import FIELDS

class RankCell(QTableWidgetItem):
    def __init__(self, value, field):
        self.key = finite(value)
        if self.key is None: text = "—"
        elif field in ("bWAR", "fWAR"): text = f"{self.key:.2f}"
        else: text = str(value)
        super().__init__(text)
        self.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    def __lt__(self, other):
        if self.key is None or other.key is None:
            desc = self.tableWidget().horizontalHeader().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
            if self.key is other.key: return False
            return (self.key is None) if desc else (other.key is None)
        return self.key < other.key

class TeamPlayerBoard(QDialog):
    player_open = pyqtSignal(int)
    history_requested = pyqtSignal(str)
    game_open = pyqtSignal(int, str)

    def __init__(self, team, season, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"{team} · {season} · {tr('Team player rankings')}")
        self.resize(900,490)
        root=QVBoxLayout(self)
        title=QLabel(f"{team}   {season}");title.setObjectName("homeSection")
        title.setTextFormat(Qt.TextFormat.PlainText);root.addWidget(title)
        rule=QLabel(tr("Regular season · contributions for this team only, not the current roster."));rule.setWordWrap(True);root.addWidget(rule)
        # Role tabs remain visible when switching between season and game views.
        self.tabs = QTabWidget()
        root.addWidget(self.tabs,1)
        self.tables, self.data, self.war, self.histories = {}, {}, {}, {}
        self.history_tables, self.role_stack = {}, {}
        self.showing_history = False
        self.sample=QCheckBox(tr("Sample filter: 50+ PA / 10+ IP")); self.sample.setChecked(False)
        self.history_button = QPushButton(tr("Rank-changing games"))
        self.history_button.clicked.connect(self._toggle_history)
        self.open_game_button = QPushButton(tr("Open GameDay"))
        self.open_game_button.hide()
        self.open_game_button.clicked.connect(self._open_history_selection)
        controls=QHBoxLayout();controls.addWidget(self.sample);controls.addStretch()
        controls.addWidget(self.history_button);controls.addWidget(self.open_game_button);root.addLayout(controls)
        self.note=QLabel(tr("Loading team players…"));self.note.setWordWrap(True);root.addWidget(self.note)
        for role in FIELDS:
            table=QTableWidget(0,3+len(FIELDS[role]));self.tables[role]=table
            table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            table.setAlternatingRowColors(True);table.setShowGrid(False)
            table.setHorizontalHeaderLabels([tr("Player"),"bWAR","fWAR",*FIELDS[role]])
            table.horizontalHeaderItem(1).setToolTip(tr("Baseball-Reference WAR · team stint only"))
            table.horizontalHeaderItem(2).setToolTip(tr("FanGraphs WAR · team stint only"))
            table.horizontalHeader().setStretchLastSection(True)
            table.cellActivated.connect(lambda row, _, t=table: self._player(t, row))
            table.setColumnWidth(0,180)
            history = QTableWidget(0,6)
            history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            history.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            history.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
            history.setAlternatingRowColors(True); history.setShowGrid(False)
            history.setHorizontalHeaderLabels([tr("Game date"),tr("Opponent"),tr("Player"),
                                               tr("Rank before → after"),METRICS[role][0],tr("Passed")])
            history.horizontalHeader().setStretchLastSection(True)
            for col,width in enumerate((104,165,140,110,80)):
                history.setColumnWidth(col,width)
            history.cellActivated.connect(lambda row, _, t=history: self._game(t,row))
            history.itemSelectionChanged.connect(self._update_game_button)
            stack = QStackedWidget(); stack.addWidget(table); stack.addWidget(history)
            self.role_stack[role] = stack; self.history_tables[role] = history
            self.tabs.addTab(stack,tr("Batting" if role=="hitting" else "Pitching"))
        self.sample.toggled.connect(self._fill)
        self.tabs.currentChanged.connect(self._sync_view)

    def _player(self, table, row):
        name = table.item(row, 0)
        if name is not None:
            self.player_open.emit(name.data(Qt.ItemDataRole.UserRole))
            self.accept()

    def set_result(self, data):
        self.data=data
        self._fill()
    def set_fangraphs(self, data):
        self.war = data
        self._fill()

    def _role(self):
        return ("hitting","pitching")[max(0,self.tabs.currentIndex())]

    def _toggle_history(self):
        self.showing_history = not self.showing_history
        if self.showing_history and self.histories.get(self._role(),{}).get("status") == "unavailable":
            self.histories.pop(self._role())
        self._sync_view()

    def _sync_view(self, *_):
        self.history_button.setText(tr("Back to rankings" if self.showing_history else "Rank-changing games"))
        self.sample.setVisible(not self.showing_history)
        self.open_game_button.setVisible(self.showing_history)
        self.role_stack[self._role()].setCurrentIndex(int(self.showing_history))
        if self.showing_history and self._role() not in self.histories:
            self.histories[self._role()] = {"status":"loading"}
            self.history_requested.emit(self._role())
        self._update_game_button()
        self._note()

    def set_history(self, role, data):
        self.histories[role] = data
        table = self.history_tables[role]
        # Keep a game's rows together. Latest dates first, DH game 2 before 1.
        rows = list(reversed(data["rows"]))
        table.setRowCount(len(rows))
        names = data.get("names",{})
        def name(pid):
            return localized_player_name(pid, names.get(pid,str(pid)), i18n._language)
        for i,event in enumerate(rows):
            day = event["day"]
            label = f"{day}  ({event['number']})" if event["double"] else day
            values = (label, event["opponent"], name(event["id"]),
                      f"{event['from_rank']} → {event['to_rank']}",
                      f"{event['before']} → {event['after']}",
                      ", ".join(sorted(name(pid) for pid in event["passed"])))
            for j,value in enumerate(values):
                item = QTableWidgetItem(value); item.setToolTip(value)
                if j == 0:
                    item.setData(Qt.ItemDataRole.UserRole, (event["pk"],day))
                    if event["double"]:
                        item.setToolTip(f"{day} · {tr('Doubleheader game')} {event['number']}")
                table.setItem(i,j,item)
        if rows:
            table.setCurrentCell(0,0)
        self._update_game_button()
        self._note()

    def _update_game_button(self):
        self.open_game_button.setEnabled(self.history_tables[self._role()].currentRow() >= 0)

    def _open_history_selection(self):
        table = self.history_tables[self._role()]
        self._game(table, table.currentRow())

    def _game(self, table, row):
        entry = table.item(row,0) if row >= 0 else None
        if entry is not None:
            self.game_open.emit(*entry.data(Qt.ItemDataRole.UserRole))
            self.accept()

    def _fill(self):
        for role,table in self.tables.items():
            first = not table.property("sortedOnce")
            hdr=table.horizontalHeader()
            index,order=hdr.sortIndicatorSection(),hdr.sortIndicatorOrder()
            table.setSortingEnabled(False)
            rows=list(self.data.get(role,{}).get("rows",[]))
            if self.sample.isChecked():
                key,minimum=("PA",50) if role=="hitting" else ("IP",10)
                rows=[r for r in rows if (finite(r.get(key)) or 0)>=minimum]
            table.setRowCount(len(rows))
            for i,row in enumerate(rows):
                name=QTableWidgetItem(localized_player_name(row["id"],row["name"],i18n._language))
                name.setData(Qt.ItemDataRole.UserRole,row["id"]);table.setItem(i,0,name)
                fg = self.war.get(role,{}).get("rows",{}).get(row["id"])
                for j,k in enumerate(("bWAR","fWAR",*FIELDS[role]),1):
                    table.setItem(i,j,RankCell(fg if k == "fWAR" else row.get(k),k))
            if first:
                if any(finite(r.get("bWAR")) is not None for r in rows): index=1
                elif any(self.war.get(role,{}).get("rows",{}).get(r["id"]) is not None for r in rows): index=2
                else: index=3
                order=Qt.SortOrder.DescendingOrder
            hdr.setSortIndicator(index,order);table.setSortingEnabled(True)
            if self.data:table.setProperty("sortedOnce",True)
            for j in range(1,table.columnCount()):table.setColumnWidth(j,64)
        self._note()
    def _note(self):
        role=self._role()
        if self.showing_history:
            result = self.histories.get(role,{"status":"loading"})
            state = result["status"]
            if state == "loading":
                self.note.setText(tr("Loading official game logs…"))
            elif state == "unavailable":
                self.note.setText(tr("Incomplete official game logs; no reversals shown."))
            elif state == "empty":
                self.note.setText(tr("No completed regular-season games."))
            else:
                msg = tr("After each game · ties alone do not count; all team players.")
                if not result["rows"]:
                    msg = tr("No strict reversals in completed games.")
                self.note.setText(f"{tr('Completed games')}: {result['games']}    ·    {msg}")
            return
        detail=self.data.get(role)
        if not detail:
            self.note.setText(tr("Loading team players…"))
            return
        source="MLB Stats API" if detail["mlb_ok"] else tr("MLB offline · partial local snapshot only")
        war=("Baseball-Reference bWAR · "+(detail["as_of"] or tr("snapshot date unknown"))) if detail["has_war"] else tr("No matching team bWAR snapshot")
        fg = self.war.get(role,{})
        matching = any(row["id"] in fg.get("rows",{}) for row in detail["rows"])
        if not fg: fwar = tr("FanGraphs fWAR loading…")
        elif fg.get("status") == "error": fwar = tr("FanGraphs unavailable")
        elif matching: fwar = tr("FanGraphs fWAR · retrieved") + " " + fg["as_of"]
        else: fwar = tr("No matching team fWAR")
        count=self.tables[role].rowCount()
        self.note.setText(f"{source}    ·    {war}    ·    {fwar}    ·    {tr('Players')}: {count}")
