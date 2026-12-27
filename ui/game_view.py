from __future__ import annotations

from config.i18n import bind_translation, tr, tr_list

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QTabWidget,
    QGridLayout,
    QHeaderView,
    QSizePolicy,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from models.game import GameDetail
from ui.game_snapshot import (BATTING, PITCHING, box_lines, game_context,
                              has_live_count, inning_text, section, value_text)
from ui.widgets.svg_logo import SvgLogoLabel
from ui.components.diamond_widget import BaseballDiamondWidget
from ui.motion import flash_score
from services.game_state import leverage_band

_AT_BAT = Qt.ItemDataRole.UserRole + 2


class _GameTable(QTableWidget):
    """An empty feed is a state, not a player with a blank MLBAM ID."""

    def __init__(self, columns: int):
        super().__init__(0, columns)
        self.empty = QLabel(tr("No data"), self.viewport())
        self.empty.setObjectName("subtitle")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.model().rowsInserted.connect(self._sync_empty)
        self.model().rowsRemoved.connect(self._sync_empty)

    def _sync_empty(self):
        self.empty.setVisible(self.rowCount() == 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.empty.setGeometry(self.viewport().rect())


class GameView(QWidget):
    player_selected = pyqtSignal(int)
    date_focus_requested = pyqtSignal()
    replay_requested = pyqtSignal(int)      # atBatIndex, or -1 for the whole game.
    strategy_requested = pyqtSignal(object, int)
    player_clicked = pyqtSignal(int)  # Compatibility for external consumers.

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("gamedayPage")
        self.player_selected.connect(self.player_clicked)
        self.game_date = None
        self.game_season = None
        self._schedule_date = ""
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        header = QFrame()
        header.setObjectName("panel")
        overview = QVBoxLayout(header)
        overview.setContentsMargins(16, 10, 16, 12)
        overview.setSpacing(8)
        self.game_metadata = QLabel()
        self.game_metadata.setObjectName("scoreKey")
        self.game_metadata.setTextFormat(Qt.TextFormat.PlainText)
        self.game_metadata.setWordWrap(True)
        self.game_metadata.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        meta = QHBoxLayout()
        meta.addWidget(self.game_metadata, 1)
        self.moment_button = QPushButton(tr("Strategy Lab"))
        self.moment_button.setToolTip(tr("Try this moment in Strategy Lab"))
        self.moment_button.clicked.connect(self._open_strategy)
        self.moment_button.hide()
        self.replay_button = QPushButton(tr("Watch replay"))
        self.replay_button.setProperty("primary", True)
        self.replay_button.clicked.connect(lambda: self.replay_requested.emit(-1))
        self.replay_button.hide()
        for button in (self.moment_button, self.replay_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            meta.addWidget(button)
        overview.addLayout(meta)
        self._header = header
        self._timeline = None
        self._last_score = None
        score = QHBoxLayout()
        self.away_logo = SvgLogoLabel(44)
        self.home_logo = SvgLogoLabel(44)
        self.away_label = QLabel(tr("Away"))
        self.home_label = QLabel(tr("Home"))
        self.score_label = QLabel("—")
        self.score_label.setObjectName("scoreValue")
        for team in (self.away_label, self.home_label):
            team.setObjectName("title")
            team.setTextFormat(Qt.TextFormat.PlainText)
            team.setWordWrap(True)
        score.addWidget(self.away_logo)
        score.addWidget(self.away_label, 1)
        score.addWidget(self.score_label)
        self.home_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        score.addWidget(self.home_label, 1)
        score.addWidget(self.home_logo)
        overview.addLayout(score)

        # A single score strip keeps game state, matchup and the latest play
        # together. Numeric placeholders are not live counts before selection.
        state = QGridLayout()
        state.setVerticalSpacing(0)
        self.status_label = QLabel(tr("Select a game"))
        self.status_label.setWordWrap(True)
        self.inning_label = QLabel("—")
        self.count_label = QLabel("—")
        self.outs_label = QLabel("—")
        self.bases_label = QLabel("—")
        self.baseball_diamond = BaseballDiamondWidget()
        self._state_fields = {}
        for column, (key, label) in enumerate((
            ("Status", self.status_label), ("Inning", self.inning_label),
            ("Count", self.count_label), ("Outs", self.outs_label),
            ("Runners", self.bases_label),
        )):
            caption = QLabel(tr(key))
            bind_translation(caption, key)
            caption.setObjectName("scoreKey")
            self._state_fields[key] = (caption, label)
            label.setObjectName("homeEyebrow" if key == "Status" else "homeSection")
            label.setTextFormat(Qt.TextFormat.PlainText)
            state.addWidget(caption, 0, column)
            state.addWidget(label, 1, column)
            state.setColumnStretch(column, 2 if column in (0, 4) else 1)
        state.addWidget(self.baseball_diamond, 0, 5, 2, 1)
        self.team_totals = {}
        for col, (name, key) in enumerate((
            ("HR", "homeRuns"), ("BB", "baseOnBalls"),
            ("SO", "strikeOuts"), ("SB", "stolenBases")
        ), 2):
            caption = QLabel(name)
            caption.setObjectName("scoreKey")
            value = QLabel()
            value.setObjectName("homeSection")
            for row, widget in enumerate((caption, value)):
                widget.hide()
                state.addWidget(widget, row, col)
            self.team_totals[key] = (caption, value)
        overview.addLayout(state)
        self._decisions = {}
        decisions = QHBoxLayout()
        for key, short in (("winner", "W"), ("loser", "L"), ("save", "SV")):
            button = QPushButton()
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda _checked=False, b=button: self._open_decision(b))
            decisions.addWidget(button, 1)
            button.hide()
            self._decisions[key] = (short, button)
        overview.addLayout(decisions)
        self.batter_button = QPushButton("—")
        self.pitcher_button = QPushButton("—")
        self.batter_button.clicked.connect(self._emit_batter)
        self.pitcher_button.clicked.connect(self._emit_pitcher)
        self._batter_id: int | None = None
        self._pitcher_id: int | None = None
        self._club_codes: tuple[str, str] | None = None
        matchup = QHBoxLayout()
        self._matchup = []
        for role, button in (("Batter", self.batter_button), ("Pitcher", self.pitcher_button)):
            label = QLabel(tr(role))
            bind_translation(label, role)
            label.setObjectName("scoreKey")
            label.setBuddy(button)
            self._matchup.extend((label, button))
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            matchup.addWidget(label)
            button.setEnabled(False)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            matchup.addWidget(button, 1)
        overview.addLayout(matchup)
        latest = QHBoxLayout()
        recent = QLabel(tr("Recent Play"))
        recent.setObjectName("scoreKey")
        latest.addWidget(recent, 0, Qt.AlignmentFlag.AlignTop)
        self.play_label = QLabel("—")
        self.play_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.play_label.setWordWrap(True)
        self.play_label.setTextFormat(Qt.TextFormat.PlainText)
        self._recent_label = recent
        latest.addWidget(self.play_label, 1)
        overview.addLayout(latest)
        self.moment_label = QLabel()
        self.moment_label.setObjectName("homeEyebrow")
        self.moment_label.setTextFormat(Qt.TextFormat.PlainText)
        self.moment_label.setWordWrap(True)
        self.moment_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.moment_label.hide()
        overview.addWidget(self.moment_label)
        root.addWidget(header)

        self.linescore = QTableWidget(2, 1)
        self.linescore.setAccessibleName(tr("Linescore"))
        self.linescore.setVerticalHeaderLabels(tr_list(["Away", "Home"]))
        self.linescore.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.linescore.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.linescore.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.linescore.horizontalScrollBar().rangeChanged.connect(lambda *_: self._size_linescore())
        self.linescore.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        root.addWidget(self.linescore)
        self.player_tables = QTabWidget()
        self.boxscore = self._box_table(BATTING)
        self.pitching = self._box_table(PITCHING)
        self.plays = self._player_table(['Inning', 'Batter', 'Pitcher', 'Recent Play'])
        self.player_tables.setAccessibleName(tr("Box Score"))
        self.player_tables.addTab(self.boxscore, tr('Batting'))
        self.player_tables.addTab(self.pitching, tr('Pitching'))
        self.player_tables.addTab(self.plays, tr('Play-by-play'))
        root.addWidget(self.player_tables, 1)
        self._size_linescore()
        self._game_content = header, self.linescore, self.player_tables
        self.empty = QFrame()
        self.empty.setObjectName("panel")
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setContentsMargins(30, 22, 30, 22)
        empty_layout.setSpacing(10)
        empty_layout.addStretch(2)
        self.empty_date = QLabel("MLB Stats API")
        self.empty_date.setObjectName("homeEyebrow")
        empty_layout.addWidget(self.empty_date)
        self.empty_message = QLabel(tr("Select a game"))
        self.empty_message.setWordWrap(True)
        self.empty_message.setObjectName("title")
        empty_layout.addWidget(self.empty_message)
        choose_date = QPushButton(tr("Game date"))
        choose_date.setCursor(Qt.CursorShape.PointingHandCursor)
        choose_date.setProperty("primary", True)
        choose_date.clicked.connect(self.date_focus_requested)
        empty_layout.addWidget(choose_date, 0, Qt.AlignmentFlag.AlignLeft)
        empty_layout.addStretch(3)
        root.addWidget(self.empty, 1)
        self.empty.hide()

    def set_schedule_state(self, state: str, date_text: str) -> None:
        # Preserve an existing scoreboard while polling that same date, but
        # never show yesterday's selected game beneath a new date.
        if date_text != self._schedule_date or state == "empty":
            self.clear_game()
        self._schedule_date = date_text
        self.empty_date.setText("   ·   ".join(filter(None, (date_text, "MLB Stats API"))))
        message = {
            "loading": "Checking the selected date…",
            "empty": "No MLB games found for this date",
            "error": "Schedule unavailable. Check your connection; local browsing is still available.",
        }.get(state, "Select a game")
        self.empty_message.setText(tr(message))

    def clear_game(self) -> None:
        """Do not leave a past matchup or a fabricated first inning on an empty date."""
        self.game_date = self.game_season = None
        self._batter_id = self._pitcher_id = None
        self._club_codes = None
        self._timeline = self._last_score = None
        self.baseball_diamond.update_runners(False, False, False)
        for widget in self._game_content:
            widget.hide()
        for _, button in self._decisions.values():
            button.hide()
            button.setEnabled(False)
            button.setProperty("mlbam_id", None)
        for button in (self.batter_button, self.pitcher_button):
            button.setEnabled(False)
            button.setProperty("mlbam_id", None)
        for i in range(self.player_tables.count()):
            self.player_tables.widget(i).setRowCount(0)
        self.empty.show()

    def _render_moment(self) -> None:
        """One line of context: who is ahead, by how much, and is it tense?"""
        timeline = self._timeline
        self.replay_button.setVisible(timeline is not None)
        live = timeline is not None and not timeline.final
        self.moment_button.setVisible(live)
        self.moment_label.setVisible(timeline is not None)
        if timeline is None:
            return
        last = timeline.plays[-1]
        if live:
            leader, chance = ((timeline.home, last.home_after) if last.home_after >= .5 else (timeline.away, 1 - last.home_after))
            text = f"{tr('Win probability')}  {leader} {chance:.0%}   ·   {tr('Leverage')} {last.leverage:.1f} · {tr(leverage_band(last.leverage))}"
        else:
            keys = timeline.key_moments(1)
            if not keys:
                self.moment_label.hide()
                return
            play = timeline.plays[keys[0]]
            team = timeline.home if play.home_after > play.home_before else timeline.away
            inning = tr(f"{'Bottom' if play.before.bottom else 'Top'} {play.before.inning}")
            text = (f"{tr('Biggest swing')}   {inning} · {tr(play.event)}   {team} +{abs(play.home_after - play.home_before) * 100:.0f}%p")
        self.moment_label.setText(text)

    def _open_strategy(self) -> None:
        if self._timeline is not None:
            play = self._timeline.plays[-1]
            self.strategy_requested.emit(play.before, play.batter_id)

    def link_replay(self, item: QTableWidgetItem, at_bat: object) -> None:
        """Descriptions open the replay; names keep opening the player."""
        if type(at_bat) is int and at_bat >= 0 and self._timeline is not None:
            item.setData(_AT_BAT, at_bat)
            item.setToolTip(f"{item.text()}\n{tr('Click to watch this play.')}")

    def refresh_presentation(self) -> None:
        self._render_moment()
        # Team abbreviations (notably San Diego's SD) are feed identifiers,
        # not metric labels that can be translated as standard deviation.
        if self._club_codes:
            away, home = self._club_codes
            self.away_label.setText(away)
            self.home_label.setText(home)
            self.linescore.setVerticalHeaderLabels([away, home])
            for table in (self.boxscore, self.pitching):
                for row in range(table.rowCount()):
                    item = table.item(row, 1)
                    if item and item.data(Qt.ItemDataRole.UserRole + 1):
                        item.setText(item.data(Qt.ItemDataRole.UserRole + 1))

    def _size_linescore(self) -> None:
        header = self.linescore.horizontalHeader()
        self.linescore.resizeRowsToContents()
        height = (header.sizeHint().height() + self.linescore.verticalHeader().length()
                  + self.linescore.frameWidth() * 2)
        if self.linescore.horizontalScrollBar().maximum() > 0:
            height += self.linescore.horizontalScrollBar().sizeHint().height()
        self.linescore.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._size_linescore()

    def refresh_theme_style(self) -> None:
        for table in (self.boxscore, self.pitching):
            self._size_stats(table)
        self._fit_score()
        self._size_linescore()

    def _fit_score(self) -> None:
        # This header is first laid out with a one-character dash. Re-measure
        # actual text after the asynchronous feed or a font change, even hidden.
        self.score_label.setMinimumWidth(
            self.score_label.fontMetrics().horizontalAdvance(self.score_label.text()) + 8
        )
        self.score_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for label in (self.away_label, self.home_label, self.score_label, self.play_label):
            label.setToolTip(label.text())
            label.updateGeometry()

    def _player_table(self, headers: list[str]) -> QTableWidget:
        table = _GameTable(len(headers))
        table.verticalHeader().hide()
        table.setShowGrid(False)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        table.setHorizontalHeaderLabels(tr_list(headers))
        for i, heading in enumerate(headers):
            bind_translation(table.horizontalHeaderItem(i), heading)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setMouseTracking(True)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setStretchLastSection(True)
        table.itemClicked.connect(self._select_item)
        table.cellEntered.connect(lambda r, c: table.viewport().setCursor(
            Qt.CursorShape.PointingHandCursor if table.item(r, c) and
            (table.item(r, c).data(Qt.ItemDataRole.UserRole) or table.item(r, c).data(_AT_BAT) is not None)
            else Qt.CursorShape.ArrowCursor))
        return table

    def _box_table(self, metrics) -> QTableWidget:
        table = self._player_table(["Player", "Team", "Position", *(name for name, _ in metrics)])
        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for col in range(3):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        for i, (_, source_field) in enumerate(metrics, 3):
            table.horizontalHeaderItem(i).setToolTip(f"MLB Stats API · {source_field}")
        self._size_stats(table)
        return table

    @staticmethod
    def _size_stats(table: QTableWidget) -> None:
        header = table.horizontalHeader()
        header.setMinimumSectionSize(max(44, header.fontMetrics().horizontalAdvance("000") + 20))
        table.verticalHeader().setDefaultSectionSize(max(30, table.fontMetrics().height() + 12))

    def _select_item(self, item: QTableWidgetItem) -> None:
        player_id = item.data(Qt.ItemDataRole.UserRole)
        if type(player_id) is int and player_id > 0:
            self.player_selected.emit(player_id)
        elif item.data(_AT_BAT) is not None:
            self.replay_requested.emit(item.data(_AT_BAT))

    @staticmethod
    def _person_item(name: str, player_id: object) -> QTableWidgetItem:
        item = QTableWidgetItem(name)
        if type(player_id) is int and player_id > 0:
            item.setData(Qt.ItemDataRole.UserRole, player_id)
        return item

    def _set_player_tables(self, detail: GameDetail) -> None:
        """Display only game totals, never season stats or a guessed zero."""
        for table, role, metrics in ((self.boxscore, "batting", BATTING),
                                     (self.pitching, "pitching", PITCHING)):
            lines = list(box_lines(detail, role))
            table.setRowCount(len(lines))
            for row, (team, player, stats) in enumerate(lines):
                summary = stats.get("summary")
                values = [player.name, team, player.position,
                          *(stats.get(field) for _, field in metrics)]
                for col, value in enumerate(values):
                    item = self._person_item(value_text(value), player.id)
                    if col == 1:
                        item.setData(Qt.ItemDataRole.UserRole + 1, team)
                    if col >= 1:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if summary:
                        item.setToolTip(f"{player.name}   ·   {summary}")
                    table.setItem(row, col, item)
        plays = section(detail.raw, "liveData", "plays").get("allPlays") or []
        self.plays.setRowCount(len(plays))
        for row, play in enumerate(plays):
            about = section(play, "about")
            half = str(about.get("halfInning") or "").title()
            inning = value_text(about.get("inning"))
            if half in ("Top", "Bottom") and inning != "—":
                inning = tr(f"{half} {inning}")
            self.plays.setItem(row, 0, QTableWidgetItem(inning))
            for col, role in ((1, "batter"), (2, "pitcher")):
                person = section(play, "matchup", role)
                name = person.get("fullName") or "—"
                self.plays.setItem(row, col, self._person_item(name, person.get("id")))
            description = section(play, "result").get("description") or "—"
            item = QTableWidgetItem(description)
            item.setToolTip(description)
            self.link_replay(item, about.get("atBatIndex"))
            self.plays.setItem(row, 3, item)
        self.plays.resizeColumnsToContents()

    def _open_decision(self, button: QPushButton) -> None:
        player_id = button.property("mlbam_id")
        if type(player_id) is int and player_id > 0:
            self.player_selected.emit(player_id)

    def _render_team_totals(self, detail: GameDetail) -> None:
        # Replace the now-stale count with batting totals in score order.
        # Use only the official team line, never the sum of current starters.
        complete = (section(detail.raw, "gameData", "status").get("abstractGameState") == "Final"
                    or detail.status in ("Final", "Game Over", "Completed Early"))
        teams = section(detail.raw, "liveData", "boxscore", "teams") if complete else {}
        away = section(teams, "away", "teamStats", "batting")
        home = section(teams, "home", "teamStats", "batting")
        for field, (caption, value) in self.team_totals.items():
            a, h = value_text(away.get(field)), value_text(home.get(field))
            message = f"{self._club_codes[0]}  {a}   ·   {self._club_codes[1]}  {h}"
            value.setText(f"{a}  –  {h}")
            value.setAccessibleName(f"{caption.text()}: {message}")
            for widget in (caption, value):
                widget.setToolTip(message)
                widget.setVisible((a, h) != ("—", "—"))

    def _render_decisions(self, detail: GameDetail) -> bool:
        # Only MLB can credit a win, loss or save. Never infer these from IP,
        # the score or a pitcher appearing last.
        reported = section(detail.raw, "liveData", "decisions")
        has_decisions = False
        for key, (short, button) in self._decisions.items():
            person = section(reported, key)
            name = person.get("fullName")
            player_id = person.get("id")
            button.setProperty("mlbam_id", player_id)
            button.setEnabled(type(player_id) is int and player_id > 0)
            button.setVisible(bool(name))
            if name:
                has_decisions = True
                text = f"{short}   {name}"
                button.setText(text)
                button.setToolTip(text)
        return has_decisions

    def set_game(self, detail: GameDetail) -> None:
        self.empty.hide()
        for widget in self._game_content:
            widget.show()
        data = section(detail.raw, "gameData")
        when = section(data, "datetime")
        self.game_date = when.get("officialDate") or str(when.get("dateTime") or "")[:10]
        self.game_metadata.setText(game_context(detail))
        try:
            self.game_season = int(section(data, "game").get("season") or self.game_date[:4])
        except (ValueError, TypeError):
            self.game_season = None
        self._timeline = detail.timeline
        score = detail.game_pk, detail.away.score, detail.home.score
        if self._last_score is not None and self._last_score[0] == score[0] and self._last_score != score:
            flash_score(self._header)
        self._last_score = score
        self._set_player_tables(detail)
        self._club_codes = detail.away.abbreviation or detail.away.name, detail.home.abbreviation or detail.home.name
        self.refresh_presentation()
        self.away_logo.set_logo(detail.away.logo_path)
        self.home_logo.set_logo(detail.home.logo_path)
        scores = (value_text(detail.away.score), value_text(detail.home.score))
        self.score_label.setText("  –  ".join(scores) if scores != ("—", "—") else "vs")
        self._render_team_totals(detail)
        self.status_label.setText(tr(detail.status))
        self.inning_label.setText(inning_text(detail) or "—")
        live = has_live_count(detail)
        for key in ("Count", "Outs", "Runners"):
            for widget in self._state_fields[key]:
                widget.setVisible(live)
        for widget in self._state_fields["Inning"]:
            widget.setVisible(bool(detail.inning))
        # The parser defaults missing live numbers to zero. Do not present
        # those defaults as an observed 0-0 count or an empty diamond.
        feed = section(detail.raw, "liveData")
        count = section(feed, "plays", "currentPlay", "count")
        line = section(feed, "linescore")
        have_count = not feed or all(count.get(key) is not None for key in ("balls", "strikes"))
        have_outs = not feed or count.get("outs") is not None or line.get("outs") is not None
        have_bases = not feed or isinstance(line.get("offense"), dict)
        self.count_label.setText(f"{detail.balls}-{detail.strikes}" if live and have_count else "—")
        self.outs_label.setText(str(detail.outs) if live and have_outs else "—")
        self.baseball_diamond.setVisible(live and have_bases)
        bases = (detail.on_first, detail.on_second, detail.on_third) if live and have_bases else (False,) * 3
        occupied = "  ".join(f"{base}B" for base, busy in enumerate(bases, 1) if busy)
        self.bases_label.setText((occupied or "0") if live and have_bases else "—")
        self.baseball_diamond.update_runners(*bases)
        has_decisions = self._render_decisions(detail)
        for widget in self._matchup:
            widget.setVisible(not has_decisions and bool(detail.batter or detail.pitcher))
        self._batter_id = detail.batter.id if detail.batter else None
        self._pitcher_id = detail.pitcher.id if detail.pitcher else None
        self.batter_button.setText(tr(detail.batter.name if detail.batter else "—"))
        self.pitcher_button.setText(tr(detail.pitcher.name if detail.pitcher else "—"))
        for button, player_id in ((self.batter_button, self._batter_id), (self.pitcher_button, self._pitcher_id)):
            button.setToolTip(button.text())
            button.setProperty('mlbam_id', player_id)
            button.setEnabled(type(player_id) is int and player_id > 0)
        self.play_label.setText(tr(detail.recent_play or "—"))
        self._recent_label.setVisible(bool(detail.recent_play))
        self.play_label.setVisible(bool(detail.recent_play))
        self._fit_score()
        self._set_linescore(detail)

    def _set_linescore(self, detail: GameDetail) -> None:
        innings = detail.linescore
        extra_cols = 3
        self.linescore.setColumnCount(len(innings) + extra_cols)
        headers = [str(item.get("num") or index + 1) for index, item in enumerate(innings)]
        headers.extend(["R", "H", "E"])
        self.linescore.setHorizontalHeaderLabels(tr_list(headers))

        for col, inning in enumerate(innings):
            for row, side in enumerate(("away", "home")):
                runs = inning.get(side)
                self.linescore.setItem(row, col, QTableWidgetItem("" if runs is None else str(runs)))
        run_col = len(innings)
        # The sum of a partial inning feed is not a safe replacement for R.
        totals = ((detail.away.score, detail.away_hits, detail.away_errors),
                  (detail.home.score, detail.home_hits, detail.home_errors))
        for row, values in enumerate(totals):
            for offset, value in enumerate(values):
                self.linescore.setItem(row, run_col + offset, QTableWidgetItem(value_text(value)))
        for row in range(2):
            for col in range(self.linescore.columnCount()):
                item = self.linescore.item(row, col)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == run_col:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
        header = self.linescore.horizontalHeader()
        header.setMinimumSectionSize(max(40, header.fontMetrics().horizontalAdvance("000") + 14))
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._size_linescore()

    def _emit_batter(self) -> None:
        if self._batter_id:
            self.player_selected.emit(self._batter_id)

    def _emit_pitcher(self) -> None:
        if self._pitcher_id:
            self.player_selected.emit(self._pitcher_id)
