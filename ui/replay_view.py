"""Watch a game back: win probability, decisive plays and real pitch flight."""
from __future__ import annotations

from PyQt6.QtCore import QRectF, QSignalBlocker, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter
from PyQt6.QtWidgets import (QBoxLayout, QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel,
                             QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QStyle,
                             QStyledItemDelegate, QVBoxLayout, QWidget)

from config.i18n import tr
from config.theme_tokens import active_theme, game_colors, tokens_for
from models.game import GameDetail
from services.game_replay import GameTimeline, ReplayPlay, build_timeline
from services.game_state import leverage_band
from services.player_name_localization import localized_player_name
from ui.motion import reduced_motion
from ui.replay_stage import CALLS, SPEEDS, ReplayStage, pitch_title
from ui.scorebook import line_icon
from ui.win_probability import WinProbabilityChart

_ROW = Qt.ItemDataRole.UserRole
FILTERS = (("key", "Decisive plays"), ("scoring", "Scoring plays"), ("all", "All plays"))


def shown_name(player_id: int, name: str) -> str:
    from config.preferences import read_preferences
    return localized_player_name(player_id, name, read_preferences()["language"]) if player_id else name


class PlayRows(QStyledItemDelegate):
    """Inning, result, score and the size of the swing on one glanceable row."""

    def sizeHint(self, option, index):
        return QSize(0, option.fontMetrics.height() * 2 + 16)

    def paint(self, painter, option, index):
        data = index.data(_ROW)
        if data is None:
            return super().paint(painter, option, index)
        play, batter, timeline = data
        colours, teams = tokens_for(active_theme()), game_colors()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        box = QRectF(option.rect)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(box, QColor(colours["--color-surface-selected" if selected else
                                             "--color-surface-muted" if hovered else "--color-surface"]))
        painter.fillRect(QRectF(box.left(), box.bottom() - 1, box.width(), 1), QColor(colours["--color-border"]))
        gaining = "home" if play.home_after >= play.home_before else "away"
        inner = box.adjusted(12, 6, -12, -6)
        bold = QFont(option.font)
        bold.setBold(True)
        middle, line = Qt.AlignmentFlag.AlignVCenter, inner.height() / 2
        top = QRectF(inner.left(), inner.top(), inner.width(), line)
        under = top.translated(0, line)
        # Right column: signed change for the side that gained, bar = size.
        change = abs(play.home_after - play.home_before) * 100
        label = f"{timeline.home if gaining == 'home' else timeline.away} +{change:.0f}%p"
        painter.setFont(bold)
        right = max(74, painter.fontMetrics().horizontalAdvance(label) + 4)
        painter.setPen(QColor(colours["--color-text"]))
        if play.complete:
            painter.drawText(top, middle | Qt.AlignmentFlag.AlignRight, label)
            track = QRectF(inner.right() - right, under.center().y() - 2, right, 4)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colours["--color-border"]))
            painter.drawRoundedRect(track, 2, 2)
            fill = min(1., change / 50) * right
            painter.setBrush(QColor(teams[gaining]))
            painter.drawRoundedRect(QRectF(track.right() - fill, track.top(), fill, 4), 2, 2)
        width = inner.width() - right - 10
        painter.setPen(QColor(colours["--color-text"]))
        event = tr(play.event) if play.event else tr("In progress")
        painter.drawText(QRectF(top.left(), top.top(), width, line), middle,
                         painter.fontMetrics().elidedText(f"{event}  ·  {batter}", Qt.TextElideMode.ElideRight, round(width)))
        painter.setFont(option.font)
        painter.setPen(QColor(colours["--color-text-muted"]))
        inning = tr(f"{'Bottom' if play.before.bottom else 'Top'} {play.before.inning}")
        score = f"{timeline.away} {play.away} – {play.home} {timeline.home}"
        painter.drawText(QRectF(under.left(), under.top(), width, line), middle,
                         painter.fontMetrics().elidedText(f"{inning}   {score}", Qt.TextElideMode.ElideRight, round(width)))
        if option.state & QStyle.StateFlag.State_HasFocus and selected:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(colours["--color-primary"]))
            painter.drawRect(box.adjusted(.5, .5, -1, -1))
        painter.restore()


class PitchRows(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(0, option.fontMetrics.height() + 12)

    def paint(self, painter, option, index):
        pitch = index.data(_ROW)
        if pitch is None:
            return super().paint(painter, option, index)
        colours = tokens_for(active_theme())
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        box = QRectF(option.rect)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(box, QColor(colours["--color-surface-selected" if selected else
                                             "--color-surface-muted" if option.state & QStyle.StateFlag.State_MouseOver else "--color-surface"]))
        size = box.height() - 10
        dot = QRectF(box.left() + 10, box.top() + 5, size, size)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(game_colors("dark")[pitch.family]))
        painter.drawEllipse(dot)
        bold = QFont(option.font)
        bold.setBold(True)
        painter.setFont(bold)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(dot, Qt.AlignmentFlag.AlignCenter, str(pitch.number))
        painter.setFont(option.font)
        text = box.adjusted(size + 20, 0, -12, 0)
        call = tr(CALLS[pitch.call])
        painter.setPen(QColor(colours["--color-text-muted"]))
        painter.drawText(text, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{pitch.balls}-{pitch.strikes}   {call}")
        room = text.width() - painter.fontMetrics().horizontalAdvance(f"0-0   {call}") - 8
        painter.setPen(QColor(colours["--color-text"]))
        painter.drawText(text, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         painter.fontMetrics().elidedText(pitch_title(pitch), Qt.TextElideMode.ElideRight, round(room)))
        painter.restore()


class ReplayView(QScrollArea):
    player_selected = pyqtSignal(int)
    strategy_requested = pyqtSignal(object, int)    # Situation, batter MLBAM ID.
    game_requested = pyqtSignal()
    date_focus_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.timeline: GameTimeline | None = None
        self.current = -1
        self.filter = "key"
        self._detail: GameDetail | None = None
        self._season: int | None = None
        body = QWidget()
        self.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(9)

        head = QHBoxLayout()
        words = QVBoxLayout()
        words.setSpacing(1)
        self.title = QLabel()
        self.title.setObjectName("title")
        self.story = QLabel()
        self.story.setObjectName("subtitle")
        for label in (self.title, self.story):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            words.addWidget(label)
        head.addLayout(words, 1)
        self.box_button = QPushButton()
        self.box_button.clicked.connect(self.game_requested)
        head.addWidget(self.box_button, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(head)

        self.empty = QFrame()
        self.empty.setObjectName("panel")
        empty = QVBoxLayout(self.empty)
        empty.setContentsMargins(28, 24, 28, 24)
        self.empty_text = QLabel()
        self.empty_text.setObjectName("homeSection")
        self.empty_text.setWordWrap(True)
        self.empty_button = QPushButton()
        self.empty_button.setProperty("primary", True)
        self.empty_button.clicked.connect(self.date_focus_requested)
        empty.addStretch()
        empty.addWidget(self.empty_text)
        empty.addWidget(self.empty_button, 0, Qt.AlignmentFlag.AlignLeft)
        empty.addStretch()
        root.addWidget(self.empty, 1)

        self.chart = WinProbabilityChart()
        self.chart.play_selected.connect(lambda index: self.select(index, start=True))
        root.addWidget(self.chart)

        self.columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.columns.setSpacing(10)
        root.addLayout(self.columns, 1)
        self.left = QWidget()
        left = QVBoxLayout(self.left)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(8)
        self.stage = ReplayStage()
        left.addWidget(self.stage, 1)
        transport = QHBoxLayout()
        transport.setSpacing(6)
        self.previous = QPushButton()
        self.play_button = QPushButton()
        self.play_button.setProperty("primary", True)
        self.next = QPushButton()
        self.previous.clicked.connect(lambda: self.step(-1))
        self.play_button.clicked.connect(self._toggle)
        self.next.clicked.connect(lambda: self.step(1))
        for button in (self.previous, self.play_button, self.next):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            transport.addWidget(button)
        self.speed = QComboBox()
        for speed in SPEEDS:
            self.speed.addItem("", speed)
        self.speed.setCurrentIndex(SPEEDS.index(self.stage.speed))
        self.speed.currentIndexChanged.connect(lambda _i: self.stage.set_speed(self.speed.currentData()))
        transport.addWidget(self.speed)
        self.continuous = QCheckBox()
        self.continuous.setChecked(True)
        transport.addWidget(self.continuous)
        transport.addStretch()
        left.addLayout(transport)

        self.context = QFrame()
        self.context.setObjectName("panel")
        context = QVBoxLayout(self.context)
        context.setContentsMargins(14, 9, 14, 10)
        context.setSpacing(6)
        self.moment = QLabel()
        self.moment.setObjectName("homeEyebrow")
        self.description = QLabel()
        self.meaning = QLabel()
        self.meaning.setObjectName("scoreKey")
        for label in (self.moment, self.description, self.meaning):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            context.addWidget(label)
        links = QHBoxLayout()
        self.batter = QPushButton()
        self.pitcher = QPushButton()
        self.strategy = QPushButton()
        self.batter.clicked.connect(lambda: self._open_player("batter_id"))
        self.pitcher.clicked.connect(lambda: self._open_player("pitcher_id"))
        self.strategy.clicked.connect(self._open_strategy)
        for button in (self.batter, self.pitcher, self.strategy):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            links.addWidget(button, 1)
        context.addLayout(links)
        self.columns.addWidget(self.left, 5)

        self.right = QWidget()
        right = QVBoxLayout(self.right)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(7)
        chooser = QHBoxLayout()
        chooser.setSpacing(4)
        self.filters = QButtonGroup(self)
        self.filter_buttons = {}
        for key, _label in FILTERS:
            button = QPushButton()
            button.setCheckable(True)
            button.setChecked(key == self.filter)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda _checked=False, k=key: self.set_filter(k))
            self.filters.addButton(button)
            self.filter_buttons[key] = button
            chooser.addWidget(button, 1)
        right.addLayout(chooser)
        self.plays = QListWidget()
        self.plays.setItemDelegate(PlayRows(self.plays))
        self.pitch_heading = QLabel()
        self.pitch_heading.setObjectName("scoreKey")
        self.pitches = QListWidget()
        self.pitches.setItemDelegate(PitchRows(self.pitches))
        for rows in (self.plays, self.pitches):
            rows.setMouseTracking(True)
            rows.setUniformItemSizes(True)
            # Take the height the stage leaves; a long list never grows the page.
            rows.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
            rows.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
            rows.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            rows.setCursor(Qt.CursorShape.PointingHandCursor)
        self.plays.currentItemChanged.connect(self._row_changed)
        self.plays.itemClicked.connect(self._row_clicked)
        self.pitches.itemClicked.connect(lambda item: self.stage.show_pitch(self.pitches.row(item)))
        self.pitches.itemActivated.connect(lambda item: self.stage.show_pitch(self.pitches.row(item)))
        right.addWidget(self.plays, 3)
        right.addWidget(self.pitch_heading)
        right.addWidget(self.pitches, 2)
        self.columns.addWidget(self.right, 3)
        root.addWidget(self.context)

        self.note = QLabel()
        self.note.setObjectName("subtitle")
        self.note.setWordWrap(True)
        root.addWidget(self.note)

        self.stage.pitch_changed.connect(self._pitch_changed)
        self.stage.playing_changed.connect(self._label_play)
        self.stage.play_finished.connect(self._play_finished)
        self.stage.seek_requested.connect(self.step)
        self._advance = QTimer(self)
        self._advance.setSingleShot(True)
        self._advance.timeout.connect(self._continue)
        self.refresh_presentation()
        self._show_content()

    # ── Data ────────────────────────────────────────────────────────────────
    def clear_game(self) -> None:
        self._advance.stop()
        self.timeline = self._detail = None
        self.current = -1
        self.stage.set_play(None)
        self.chart.set_timeline(None)
        self.plays.clear()
        self.pitches.clear()
        self._show_content()

    def set_game(self, detail: GameDetail) -> None:
        """A poll of the same game must not interrupt what is being watched."""
        timeline = detail.timeline if detail.timeline is not None else build_timeline(detail.raw)
        if timeline is None:
            self.clear_game()
            self._detail = detail
            self._show_content()
            return
        same = self.timeline is not None and self.timeline.game_pk == timeline.game_pk
        watched = self.timeline.plays[self.current] if same and 0 <= self.current < len(self.timeline.plays) else None
        if same and timeline.plays == self.timeline.plays:
            self._detail = detail
            return
        self.timeline, self._detail = timeline, detail
        self._show_content()
        self.chart.set_timeline(timeline)
        kept = next((p.index for p in timeline.plays if watched is not None and p.at_bat == watched.at_bat), None)
        self._fill_plays()
        if kept is not None:
            self.current = kept
            self.chart.set_current(kept)
            self._mark_row()
            if timeline.plays[kept] != watched:
                self._show_play(settled=True)
        else:
            self._advance.stop()
            order = self.order()
            self.select(order[0] if order else 0)
        self._render_heading()

    def order(self) -> tuple[int, ...]:
        """Play indices the transport moves through under the current filter."""
        if self.timeline is None:
            return ()
        if self.filter == "key":
            return self.timeline.key_moments() or tuple(range(len(self.timeline.plays)))
        if self.filter == "scoring":
            return self.timeline.scoring()
        return tuple(range(len(self.timeline.plays)))

    def set_filter(self, key: str) -> None:
        self.filter = key
        self.filter_buttons[key].setChecked(True)
        self._fill_plays()
        order = self.order()
        if order and self.current not in order:
            self.select(order[0])
        else:
            self._mark_row()

    # ── Selection and transport ─────────────────────────────────────────────
    def select(self, index: int, *, start: bool = False) -> None:
        if self.timeline is None or not 0 <= index < len(self.timeline.plays):
            return
        self._advance.stop()
        self.current = index
        if index not in self.order():       # Chosen on the chart, outside the filter.
            self.filter = "all"
            self.filter_buttons["all"].setChecked(True)
            self._fill_plays()
        self.chart.set_current(index)
        self._mark_row()
        self._show_play(start=start)

    def select_at_bat(self, at_bat: int, *, start: bool = True) -> bool:
        if self.timeline is not None:
            for play in self.timeline.plays:
                if play.at_bat == at_bat:
                    self.select(play.index, start=start)
                    return True
        return False

    def start(self) -> None:
        """Play from the current moment, e.g. when opened from another page."""
        if self.timeline is not None and not self.stage.playing:
            self.stage.start()

    def step(self, delta: int) -> None:
        order = self.order()
        if not order:
            return
        ahead = [i for i in order if (i > self.current if delta > 0 else i < self.current)]
        if ahead:
            self.select(ahead[0] if delta > 0 else ahead[-1], start=True)

    def _toggle(self) -> None:
        self._advance.stop()
        self.stage.toggle()

    def _play_finished(self) -> None:
        self._select_pitch(-1)
        if self.continuous.isChecked() and self.isVisible() and self._has_next():
            # Without motion there is still a result to read before moving on.
            self._advance.start(3200 if reduced_motion() else 250)
        self._label_play()

    def _has_next(self) -> bool:
        return any(i > self.current for i in self.order())

    def _continue(self) -> None:
        if self.isVisible() and self.continuous.isChecked():
            self.step(1)

    def hideEvent(self, event):
        self._advance.stop()
        super().hideEvent(event)

    # ── Rendering ───────────────────────────────────────────────────────────
    def _show_content(self) -> None:
        ready = self.timeline is not None
        for widget in (self.chart, self.left, self.right, self.context, self.note, self.box_button):
            widget.setVisible(ready)
        self.empty.setVisible(not ready)
        self._render_heading()

    def _render_heading(self) -> None:
        self.empty_text.setText(tr("This game has no recorded plays yet." if self._detail else
                                   "Choose a game to replay its decisive plays pitch by pitch."))
        self.empty_button.setText(tr("Game date"))
        if self.timeline is None:
            self.title.setText(tr("Game replay"))
            self.story.setText("")
            return
        t, last = self.timeline, self.timeline.plays[-1]
        self.title.setText(f"{t.away}  {last.away} – {last.home}  {t.home}")
        facts = [tr("Final") if t.final else tr("In progress")]
        if last.before.inning > 9:
            facts.append(tr("Extra innings"))
        facts.append(f"{tr('Lead changes')} {t.lead_changes}")
        if t.comeback and t.comeback < .35:
            facts.append(f"{t.home if last.home > last.away else t.away} {tr('won from a low of')} {t.comeback:.0%}")
        self.story.setText("   ·   ".join(facts))

    def _fill_plays(self) -> None:
        with QSignalBlocker(self.plays):
            self.plays.clear()
            for index in self.order():
                play = self.timeline.plays[index]
                batter = shown_name(play.batter_id, play.batter)
                item = QListWidgetItem()
                item.setData(_ROW, (play, batter, self.timeline))
                item.setData(_ROW + 1, index)
                item.setToolTip(play.description)
                item.setData(Qt.ItemDataRole.AccessibleTextRole,
                             f"{play.before.inning} {tr(play.event)} {batter} {play.away}-{play.home}")
                self.plays.addItem(item)

    def _mark_row(self) -> None:
        with QSignalBlocker(self.plays):
            for row in range(self.plays.count()):
                if self.plays.item(row).data(_ROW + 1) == self.current:
                    self.plays.setCurrentRow(row)
                    self.plays.scrollToItem(self.plays.item(row))
                    return
            self.plays.setCurrentRow(-1)

    def _row_changed(self, item, _old) -> None:
        if item is not None:
            self.select(item.data(_ROW + 1), start=True)

    def _row_clicked(self, item) -> None:
        # currentItemChanged already handled a new row; a second click replays.
        if item.data(_ROW + 1) == self.current and not self.stage.playing:
            self.stage.start()

    def _show_play(self, *, start: bool = False, settled: bool = False) -> None:
        play = self.timeline.plays[self.current]
        with QSignalBlocker(self.pitches):
            self.pitches.clear()
            for pitch in play.pitches:
                item = QListWidgetItem()
                item.setData(_ROW, pitch)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{pitch.number} {pitch_title(pitch)} {tr(CALLS[pitch.call])}")
                self.pitches.addItem(item)
        self._render_context(play)
        self.stage.set_play(play, (self.timeline.away, self.timeline.home))
        if start:
            self.stage.start()
        elif settled:                       # A live update: show its latest result.
            self.stage.finish()
            self._advance.stop()
        self._label_play()

    def _render_context(self, play: ReplayPlay) -> None:
        before = play.before
        runners = "  ".join(f"{i}B" for i, on in enumerate(before.runners, 1) if on) or tr("Bases empty")
        self.moment.setText("   ·   ".join((
            tr(f"{'Bottom' if before.bottom else 'Top'} {before.inning}"), f"{tr('Outs')} {before.outs}", runners,
            f"{self.timeline.away} {before.away} – {before.home} {self.timeline.home}")))
        self.description.setText(play.description or tr("In progress"))
        team, start, end = ((self.timeline.home, play.home_before, play.home_after) if before.bottom
                            else (self.timeline.away, 1 - play.home_before, 1 - play.home_after))
        parts = [f"{team} {tr('Win probability')} {start:.0%} → {end:.0%} ({(end - start) * 100:+.0f}%p)"] if play.complete else []
        parts.append(f"{tr('Leverage')} {play.leverage:.1f} · {tr(leverage_band(play.leverage))}")
        self.meaning.setText("     ".join(parts))
        self.meaning.setToolTip(tr("Leverage compares how much this plate appearance could swing the game with an ordinary one (1.0)."))
        for button, role, player_id, name in ((self.batter, "Batter", play.batter_id, play.batter),
                                               (self.pitcher, "Pitcher", play.pitcher_id, play.pitcher)):
            text = f"{tr(role)}  {shown_name(player_id, name)}"
            button.setText(text)
            button.setToolTip(text)
            button.setEnabled(bool(player_id))
        self.strategy.setText(tr("Try this moment in Strategy Lab"))
        self.strategy.setToolTip(self.strategy.text())
        self.pitch_heading.setText(f"{tr('Pitches in this plate appearance')}  {len(play.pitches)}")

    def _pitch_changed(self, index: int) -> None:
        self._select_pitch(index)

    def _select_pitch(self, index: int) -> None:
        with QSignalBlocker(self.pitches):
            self.pitches.setCurrentRow(index)

    def _label_play(self, *_args) -> None:
        playing = self.stage.playing
        self.play_button.setText(tr("Pause") if playing else tr("Watch again") if self.stage.finished and self.stage.play else tr("Play"))
        order = self.order()
        self.previous.setEnabled(any(i < self.current for i in order))
        self.next.setEnabled(any(i > self.current for i in order))

    def _open_player(self, field: str) -> None:
        if self.timeline is not None and self.current >= 0:
            self.player_selected.emit(getattr(self.timeline.plays[self.current], field))

    def _open_strategy(self) -> None:
        if self.timeline is not None and self.current >= 0:
            play = self.timeline.plays[self.current]
            self.strategy_requested.emit(play.before, play.batter_id)

    # ── Language, theme and size ────────────────────────────────────────────
    def refresh_presentation(self) -> None:
        self.box_button.setText(tr("Box Score"))
        for button, text in ((self.previous, "Previous play"), (self.next, "Next play")):
            button.setAccessibleName(tr(text))
            button.setToolTip(tr(text))
        for i, text in enumerate(("¼× slow motion", "½× speed", "1× real speed")):
            self.speed.setItemText(i, tr(text))
        self.speed.setAccessibleName(tr("Playback speed"))
        self.continuous.setText(tr("Play continuously"))
        for key, label in FILTERS:
            self.filter_buttons[key].setText(tr(label))
            self.filter_buttons[key].setToolTip(tr(label))
        self.plays.setAccessibleName(tr("Plays"))
        self.pitches.setAccessibleName(tr("Pitches in this plate appearance"))
        self.note.setText(tr("Pitch flight uses MLB tracking. Batted-ball arcs are drawn from the reported angle and landing point in a generic park. "
                             "Win probability and leverage are Dugout Atlas league-average estimates, not official MLB values."))
        self._render_heading()
        if self.timeline is not None:
            self._fill_plays()
            self._mark_row()
            if self.current >= 0:
                self._render_context(self.timeline.plays[self.current])
        self._label_play()
        self.refresh_theme_style()

    def refresh_theme_style(self) -> None:
        colour = tokens_for(active_theme())["--color-text-muted"]
        self.previous.setIcon(line_icon("prev", colour))
        self.next.setIcon(line_icon("next", colour))
        self.plays.viewport().update()
        self.pitches.viewport().update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        wide = self.viewport().width() >= 780
        self.columns.setDirection(QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom)
        self.plays.setMinimumHeight(120 if wide else 230)
        self.pitches.setMinimumHeight(80 if wide else 150)
