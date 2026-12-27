"""Strategy Lab: build a game situation and see what each decision is worth."""
from __future__ import annotations

from dataclasses import replace

from PyQt6.QtCore import QEasingCurve, QPointF, QRectF, QSignalBlocker, QSize, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QBoxLayout, QButtonGroup, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

from config.i18n import tr
from config.theme_tokens import active_theme, game_colors, tokens_for
from services import game_state as model
from services.game_state import Situation, Tactic
from ui.motion import reduced_motion

EVENT_LABELS = {"walk": "Walk", "single": "Single", "double": "Double", "triple": "Triple",
                "homer": "Home Run", "strikeout": "Strikeout", "out": "Out in play"}
TACTICS = {
    "steal_second": ("Steal second", "The runner on first goes. The batter still hits."),
    "steal_third": ("Steal third", "The runner on second goes. The batter still hits."),
    "double_steal": ("Double steal", "Both runners go; a throw to third retires the lead runner."),
    "sacrifice_bunt": ("Sacrifice bunt", "Trade the batter for one base. Failure forces the lead runner."),
    "squeeze": ("Squeeze bunt", "Score the runner from third for an out, or lose him at the plate."),
    "intentional_walk": ("Intentional walk", "The defense skips this batter and faces an average hitter."),
}
PRESETS = (
    ("Tying run on first, bottom 9", Situation(9, True, 1, 1, 4, 3)),
    ("Tied, winning run on second, bottom 9", Situation(9, True, 0, 2, 3, 3)),
    ("Runners on the corners, one out, top 8", Situation(8, False, 1, 5, 2, 3)),
    ("Bases loaded, tied, top 7", Situation(7, False, 1, 7, 2, 2)),
    ("First pitch", Situation()),
)
_SPOTS = {0: (0, 1), 1: (1, 0), 2: (0, -1), 3: (-1, 0), 4: (0, 1)}


def _moves(key: str, bases: int) -> tuple[tuple[int, int], ...]:
    """Runner paths when a tactic works; 0 is the batter and 4 is a run."""
    on = [i for i in (1, 2, 3) if bases >> (i - 1) & 1]
    if key == "steal_second":
        return ((1, 2),)
    if key == "steal_third":
        return ((2, 3),)
    if key == "double_steal":
        return (2, 3), (1, 2)
    if key == "intentional_walk":
        forced, need = [(0, 1)], 1
        while need in on:
            forced.append((need, need + 1))
            need += 1
        return tuple(reversed(forced))
    return tuple((i, i + 1) for i in reversed(on))


class SituationField(QWidget):
    """Click a base to place or remove a runner; tactics are acted out here."""
    base_toggled = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bases = 0
        self.hovered = 0
        self.moves: tuple[tuple[int, int], ...] = ()
        self.setMouseTracking(True)
        self.setMinimumSize(230, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(850)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self.animation.valueChanged.connect(self._frame)
        self.animation.finished.connect(self.update)

    def sizeHint(self):
        return QSize(330, 190)

    def set_bases(self, bases: int) -> None:
        self.animation.stop()
        self.moves, self.bases = (), bases
        self.setAccessibleName(tr("Runners") + ": " + (", ".join(f"{i}B" for i in (1, 2, 3) if bases >> (i - 1) & 1) or tr("Bases empty")))
        self.update()

    def act(self, moves) -> None:
        self.animation.stop()
        self.moves = tuple(moves)
        if reduced_motion() or not self.isVisible():
            self.update()               # Arrows alone show the same movement.
        else:
            self.animation.start()

    def _frame(self, _value):
        self.update()

    def hideEvent(self, event):
        self.animation.stop()
        super().hideEvent(event)

    def refresh_theme_style(self):
        self.update()

    def _spot(self, base: int) -> QPointF:
        x, y = _SPOTS[base]
        reach = min(self.width() * .36, self.height() * .36)
        return QPointF(self.width() / 2 + x * reach, self.height() * .5 + y * reach * .92)

    def _base_at(self, point) -> int:
        for base in (1, 2, 3):
            gap = point - self._spot(base)
            if gap.x() ** 2 + gap.y() ** 2 <= 30 ** 2:
                return base
        return 0

    def mouseMoveEvent(self, event):
        self.hovered = self._base_at(event.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor if self.hovered else Qt.CursorShape.ArrowCursor)
        self.update()

    def leaveEvent(self, event):
        self.hovered = 0
        self.update()

    def mousePressEvent(self, event):
        base = self._base_at(event.position())
        if base and event.button() == Qt.MouseButton.LeftButton:
            self.base_toggled.emit(base)

    def _runner(self, painter, spot, colour, alpha=1., scale=1.):
        shade = QColor(colour)
        shade.setAlphaF(alpha)
        painter.setPen(QPen(QColor(10, 20, 34, round(210 * alpha)), 1.6))
        painter.setBrush(shade)
        painter.drawEllipse(spot, 10 * scale, 10 * scale)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        painter.setPen(Qt.PenStyle.NoPen)
        grass = QLinearGradient(0, 0, 0, h)
        grass.setColorAt(0, QColor("#1A5237"))
        grass.setColorAt(1, QColor("#216848"))
        painter.setBrush(grass)
        painter.drawRoundedRect(QRectF(0, 0, w, h), 9, 9)
        home, first, second, third = (self._spot(i) for i in range(4))
        middle = QPointF(w / 2, h * .5)
        out = [middle + (p - middle) * 1.27 for p in (home, first, second, third)]
        painter.setBrush(QColor("#7A5236"))
        painter.drawPolygon(QPolygonF(out))
        painter.setBrush(QColor("#1D5C3D"))
        painter.drawPolygon(QPolygonF([middle + (p - middle) * .78 for p in (home, first, second, third)]))
        painter.setBrush(QColor("#85593A"))
        painter.drawEllipse(middle, 13, 11)
        painter.setPen(QPen(QColor(248, 250, 252, 190), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolygon(QPolygonF([home, first, second, third]))
        for start, end in self.moves:       # The route stays after the run.
            a, b = self._spot(start), self._spot(end)
            painter.setPen(QPen(QColor("#F5C84B"), 3, Qt.PenStyle.DashLine))
            painter.drawLine(a + (b - a) * .14, a + (b - a) * .84)
        for base in (1, 2, 3):
            spot, size = self._spot(base), 13 if base == self.hovered else 11
            painter.setPen(QPen(QColor("#F5C84B" if base == self.hovered else "#0A1422"), 2))
            painter.setBrush(QColor("#F8FAFC"))
            painter.drawPolygon(QPolygonF([spot + QPointF(*d) for d in ((0, -size), (size, 0), (0, size), (-size, 0))]))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#F8FAFC"))
        painter.drawPolygon(QPolygonF([home + QPointF(*d) for d in ((-9, -7), (9, -7), (9, 2), (0, 9), (-9, 2))]))

        running = self.animation.state() == self.animation.State.Running
        moving = {start for start, _end in self.moves}
        for base in (1, 2, 3):
            if self.bases >> (base - 1) & 1 and not (running and base in moving):
                self._runner(painter, self._spot(base), "#F5C84B")
        if running:
            progress = float(self.animation.currentValue())
            speed = 4 * progress * (1 - progress)       # Fastest between the bases.
            for start, end in self.moves:
                a, b = self._spot(start), self._spot(end)
                for i in range(9, 0, -1):
                    ghost = max(0., progress - .017 * i * speed)
                    self._runner(painter, a + (b - a) * ghost, "#F5C84B", .26 * (1 - i / 10) * speed, .96)
                self._runner(painter, a + (b - a) * progress, "#F5C84B")
        font = QFont(self.font())
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * .9)
        painter.setFont(font)
        painter.setPen(QColor("#F8FAFC"))
        for base, dx, dy in ((1, 22, 0), (2, 0, -25), (3, -22, 0)):
            spot = self._spot(base) + QPointF(dx, dy)
            box = QRectF(spot.x() - (0 if dx > 0 else 40 if dx < 0 else 20), spot.y() - 10, 40, 20)
            align = Qt.AlignmentFlag.AlignLeft if dx > 0 else Qt.AlignmentFlag.AlignRight if dx < 0 else Qt.AlignmentFlag.AlignHCenter
            painter.drawText(box, align | Qt.AlignmentFlag.AlignVCenter, f"{base}B")


class WinMeter(QWidget):
    """Batting team's chance as one number and one two-sided bar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.value = self._drawn = .5
        self.bottom = False
        self.labels = ("", "")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._roll = QVariantAnimation(self)
        self._roll.setDuration(320)
        self._roll.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._roll.valueChanged.connect(self._frame)

    def sizeHint(self):
        return QSize(260, round(self.fontMetrics().height() * 3.2) + 34)

    minimumSizeHint = sizeHint

    def _frame(self, value):
        self._drawn = float(value)
        self.update()

    def hideEvent(self, event):
        self._roll.stop()
        self._drawn = self.value
        super().hideEvent(event)

    def set_value(self, home: float, bottom: bool, labels) -> None:
        self.bottom, self.labels = bottom, labels
        self._roll.stop()
        if self.isVisible() and not reduced_motion():
            self._roll.setStartValue(self._drawn)
            self._roll.setEndValue(home)
            self._roll.start()
        else:
            self._frame(home)
        self.value = home
        self.setAccessibleName(f"{tr('Win probability')}: {labels[0]} {1 - home:.0%}, {labels[1]} {home:.0%}")

    def refresh_theme_style(self):
        self.updateGeometry()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colours, teams = tokens_for(active_theme()), game_colors()
        big = QFont(self.font())
        big.setBold(True)
        big.setPointSizeF(big.pointSizeF() * 2.1)
        bold = QFont(self.font())
        bold.setBold(True)
        # Compute the away side from the rounded home value: always adds to 100.
        home = round(self._drawn * 100)
        for i, (side, value) in enumerate((("away", 100 - home), ("home", home))):
            align = Qt.AlignmentFlag.AlignRight if i else Qt.AlignmentFlag.AlignLeft
            half = QRectF(self.width() / 2 * i, 0, self.width() / 2, self.height())
            painter.setFont(bold)
            painter.setPen(QColor(colours["--color-text-muted"]))
            batting = self.bottom == bool(i)
            label = f"{self.labels[i]}  ·  {tr('Now batting')}" if batting else self.labels[i]
            painter.drawText(half, align | Qt.AlignmentFlag.AlignTop, label)
            line = painter.fontMetrics().height()
            painter.setFont(big)
            painter.setPen(QColor(colours["--color-text"]))
            painter.drawText(half.adjusted(0, line, 0, 0), align | Qt.AlignmentFlag.AlignTop, f"{value}%")
        bar = QRectF(0, self.height() - 14, self.width(), 10)
        split = bar.width() * (1 - self._drawn)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(teams["away"]))
        painter.drawRoundedRect(QRectF(0, bar.top(), max(0., split - 1), 10), 4, 4)
        painter.setBrush(QColor(teams["home"]))
        painter.drawRoundedRect(QRectF(split + 1, bar.top(), max(0., bar.width() - split - 1), 10), 4, 4)
        painter.fillRect(QRectF(self.width() / 2 - .75, bar.top() - 4, 1.5, 18), QColor(colours["--color-text-muted"]))


class OutcomeRows(QWidget):
    """What each result of this plate appearance does to the batting team."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[dict] = []
        self.now = .5
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def _line(self) -> int:
        return self.fontMetrics().height() + 11

    def sizeHint(self):
        return QSize(280, self._line() * (len(EVENT_LABELS) + 1) + 4)

    minimumSizeHint = sizeHint

    def set_rows(self, rows, now: float) -> None:
        self.rows, self.now = sorted(rows, key=lambda row: -row["win"]), now
        text = "; ".join(f"{tr(EVENT_LABELS[r['event']])} {r['win']:.0%} ({(r['win'] - now) * 100:+.0f}%p)" for r in self.rows)
        self.setAccessibleName(tr("What this plate appearance can change"))
        self.setAccessibleDescription(text)
        self.update()

    def refresh_theme_style(self):
        self.updateGeometry()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colours = tokens_for(active_theme())
        metrics, line = painter.fontMetrics(), self._line()
        name = max(metrics.horizontalAdvance(tr(t)) for t in EVENT_LABELS.values()) + 14
        chance = metrics.horizontalAdvance("100%") + 14
        result = metrics.horizontalAdvance("100% (+100%p)") + 8
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.setPen(QColor(colours["--color-text-muted"]))
        painter.drawText(QRectF(0, 0, name + chance, line), middle | Qt.AlignmentFlag.AlignRight, tr("Chance"))
        painter.drawText(QRectF(0, 0, self.width(), line), middle | Qt.AlignmentFlag.AlignRight, tr("Win probability after"))
        left, right = name + chance + 12, self.width() - result
        width = max(10., right - left)
        largest = max([.05] + [abs(row["win"] - self.now) for row in self.rows])
        gain, loss = max([0.] + [r["win"] - self.now for r in self.rows]), max([0.] + [self.now - r["win"] for r in self.rows])
        zero = left + width * loss / max(.05, gain + loss, largest)
        unit = width / max(.05, gain + loss, largest)
        for i, row in enumerate(self.rows, 1):
            box = QRectF(0, i * line, self.width(), line)
            painter.setPen(QColor(colours["--color-text"]))
            painter.drawText(box, middle, tr(EVENT_LABELS[row["event"]]))
            painter.setPen(QColor(colours["--color-text-muted"]))
            painter.drawText(QRectF(0, box.top(), name + chance, line), middle | Qt.AlignmentFlag.AlignRight, f"{row['probability']:.0%}" if row["probability"] >= .01 else "<1%")
            change = row["win"] - self.now
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colours["--color-success" if change >= 0 else "--color-danger"]))
            length = abs(change) * unit
            painter.drawRoundedRect(QRectF(zero if change >= 0 else zero - length, box.center().y() - 5, max(1.5, length), 10), 3, 3)
            painter.setPen(QColor(colours["--color-text"]))
            painter.drawText(box, middle | Qt.AlignmentFlag.AlignRight, f"{row['win']:.0%} ({change * 100:+.0f}%p)")
        painter.fillRect(QRectF(zero - .5, line, 1, line * len(self.rows)), QColor(colours["--color-border-strong"]))


class RateBar(QWidget):
    """Assumed success rate over the losing and winning ranges of a decision."""
    changed = pyqtSignal(float)

    def __init__(self, rate: float, break_even: float | None, parent=None):
        super().__init__(parent)
        self.rate, self.break_even = rate, break_even
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._name()

    def sizeHint(self):
        return QSize(180, self.fontMetrics().height() + 28)

    minimumSizeHint = sizeHint

    def _name(self):
        self.setAccessibleName(f"{tr('Success rate')} {self.rate:.0%}")

    def set_rate(self, rate: float) -> None:
        rate = max(0., min(1., round(rate, 2)))
        if rate != self.rate:
            self.rate = rate
            self._name()
            self.update()
            self.changed.emit(rate)

    def _x(self, rate):
        return 9 + (self.width() - 18) * rate

    def _pick(self, event):
        self.set_rate((event.position().x() - 9) / max(1, self.width() - 18))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pick(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._pick(event)

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Left: -.01, Qt.Key.Key_Down: -.01, Qt.Key.Key_Right: .01, Qt.Key.Key_Up: .01,
                Qt.Key.Key_PageDown: -.1, Qt.Key.Key_PageUp: .1}.get(event.key())
        if step:
            self.set_rate(self.rate + step)
        else:
            super().keyPressEvent(event)

    def refresh_theme_style(self):
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colours = tokens_for(active_theme())
        track = QRectF(9, 9, self.width() - 18, 8)
        painter.setPen(Qt.PenStyle.NoPen)
        edge = self._x(1. if self.break_even is None else self.break_even)
        for left, right, colour in ((track.left(), edge - 1, "--color-danger"), (edge + 1, track.right(), "--color-success")):
            if right > left:
                shade = QColor(colours[colour])
                shade.setAlpha(165)
                painter.setBrush(shade)
                painter.drawRoundedRect(QRectF(left, track.top(), right - left, 8), 3, 3)
        x = self._x(self.rate)
        painter.setPen(QPen(QColor(colours["--color-surface"]), 2))
        painter.setBrush(QColor(colours["--color-text"]))
        painter.drawEllipse(QPointF(x, track.center().y()), 8, 8)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(colours["--color-primary"]), 2))
            painter.drawEllipse(QPointF(x, track.center().y()), 9, 9)
        painter.setPen(QColor(colours["--color-text-muted"]))
        under = QRectF(0, 21, self.width(), self.height() - 21)
        painter.drawText(under, Qt.AlignmentFlag.AlignLeft, f"{tr('Success rate')} {self.rate:.0%}")
        painter.drawText(under, Qt.AlignmentFlag.AlignRight,
                         tr("No rate breaks even") if self.break_even is None else f"{tr('Break-even')} {self.break_even:.0%}")


class TacticCard(QFrame):
    acted = pyqtSignal(str)

    def __init__(self, tactic: Tactic, rate: float, parent=None):
        super().__init__(parent)
        self.tactic = tactic
        self.setObjectName("panel")
        root = QVBoxLayout(self)
        root.setContentsMargins(13, 10, 13, 11)
        root.setSpacing(5)
        head = QHBoxLayout()
        name = QLabel(tr(TACTICS[tactic.key][0]))
        name.setObjectName("homeSection")
        head.addWidget(name, 1)
        self.show_button = QPushButton(tr("Act it out"))
        self.show_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_button.clicked.connect(lambda: self.acted.emit(tactic.key))
        head.addWidget(self.show_button)
        root.addLayout(head)
        about = QLabel(tr(TACTICS[tactic.key][1]))
        about.setObjectName("subtitle")
        about.setWordWrap(True)
        root.addWidget(about)
        self.bar = None
        if tactic.failure is not None:
            self.bar = RateBar(rate, tactic.break_even)
            self.bar.changed.connect(lambda _rate: self.render_verdict())
            root.addWidget(self.bar)
        self.verdict = QLabel()
        self.verdict.setObjectName("verdict")
        self.verdict.setTextFormat(Qt.TextFormat.RichText)
        self.verdict.setWordWrap(True)
        root.addWidget(self.verdict)
        self.detail = QLabel()
        self.detail.setObjectName("scoreKey")
        self.detail.setWordWrap(True)
        root.addWidget(self.detail)
        self.render_verdict()

    def refresh_theme_style(self) -> None:
        self.render_verdict()

    @property
    def gain(self) -> float:
        return (self.tactic.value(self.bar.rate if self.bar else 1.) - self.tactic.baseline) * 100

    def render_verdict(self) -> None:
        gain, tactic = self.gain, self.tactic
        word = "About even" if abs(gain) < .3 else "Worth trying" if gain > 0 else "Costs win probability"
        side = tr("Defense") if tactic.defense else tr("Offense")
        mark, colour = ("▲", "--color-success") if gain >= .3 else ("▼", "--color-danger") if gain <= -.3 else ("●", "--color-text-muted")
        # The mark carries the colour; the words keep full text contrast.
        self.verdict.setText(f"<span style='color:{tokens_for(active_theme())[colour]}'>{mark}</span>&nbsp; {tr(word)} &nbsp; {side} {gain:+.1f}%p")
        if tactic.failure is None:
            self.detail.setText(f"{tr('Now')} {tactic.baseline:.1%} → {tactic.success:.1%}")
        else:
            self.detail.setText(f"{tr('Now')} {tactic.baseline:.0%}   ·   {tr('Success')} {tactic.success:.0%}   ·   {tr('Failure')} {tactic.failure:.0%}")


class StrategyView(QScrollArea):
    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.situation = PRESETS[0][1]
        self.team_labels: tuple[str, str] | None = None
        self.batter: tuple[int, str, int, dict, int] | None = None     # id, name, season, rates, PA
        self._pending_batter = 0
        self._note = ""
        self._pinned: tuple[Situation, float] | None = None
        self._rates_by_tactic: dict[str, float] = {}
        self.cards: list[TacticCard] = []
        body = QWidget()
        self.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(14, 12, 14, 14)
        root.setSpacing(10)
        self.title = QLabel()
        self.title.setObjectName("title")
        self.lead = QLabel()
        self.lead.setObjectName("subtitle")
        for label in (self.title, self.lead):
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            root.addWidget(label)
        self.preset = QComboBox()
        self.preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset.setMinimumContentsLength(14)
        self.preset.addItem("", None)
        for _label, situation in PRESETS:
            self.preset.addItem("", situation)
        self.preset.activated.connect(self._use_preset)

        self.columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.columns.setSpacing(10)
        root.addLayout(self.columns)
        self.input = QFrame()
        self.input.setObjectName("panel")
        form = QVBoxLayout(self.input)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(9)
        form.addWidget(self.preset)
        self.field = SituationField()
        self.field.base_toggled.connect(self._toggle_base)
        form.addWidget(self.field, 1)
        bases = QHBoxLayout()
        self.base_buttons = []
        for base in (1, 2, 3):
            button = QPushButton()
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, b=base: self._toggle_base(b))
            self.base_buttons.append(button)
            bases.addWidget(button, 1)
        form.addLayout(bases)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(7)
        self.captions = {}

        def caption(key, row, column):
            label = QLabel()
            label.setObjectName("scoreKey")
            self.captions[key] = label
            grid.addWidget(label, row, column)
            return label

        caption("Inning", 0, 0)
        inning = QHBoxLayout()
        self.inning = QSpinBox()
        self.inning.setRange(1, 20)
        inning.addWidget(self.inning, 1)
        self.half = QButtonGroup(self)
        self.half_buttons = []
        for index in range(2):
            button = QPushButton()
            button.setCheckable(True)
            self.half.addButton(button, index)
            self.half_buttons.append(button)
            inning.addWidget(button)
        grid.addLayout(inning, 0, 1)
        caption("Outs", 1, 0)
        outs = QHBoxLayout()
        self.outs = QButtonGroup(self)
        for index in range(3):
            button = QPushButton(str(index))
            button.setCheckable(True)
            self.outs.addButton(button, index)
            outs.addWidget(button, 1)
        grid.addLayout(outs, 1, 1)
        caption("Score", 2, 0)
        score = QHBoxLayout()
        self.away, self.home = QSpinBox(), QSpinBox()
        self.away_label, self.home_label = QLabel(), QLabel()
        for label, box in ((self.away_label, self.away), (self.home_label, self.home)):
            label.setObjectName("scoreKey")
            label.setMargin(3)
            box.setRange(0, 30)
            score.addWidget(label)
            score.addWidget(box, 1)
        grid.addLayout(score, 2, 1)
        caption("Batter", 3, 0)
        self.hitter = QComboBox()
        self.hitter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.hitter.setMinimumContentsLength(12)
        for key in ("average", "strong", "weak"):
            self.hitter.addItem("", key)
        grid.addWidget(self.hitter, 3, 1)
        grid.setColumnStretch(1, 1)
        form.addLayout(grid)
        self.batter_note = QLabel()
        self.batter_note.setObjectName("subtitle")
        self.batter_note.setWordWrap(True)
        form.addWidget(self.batter_note)
        self.columns.addWidget(self.input, 5)

        self.output = QFrame()
        self.output.setObjectName("panel")
        result = QVBoxLayout(self.output)
        result.setContentsMargins(16, 12, 16, 12)
        result.setSpacing(9)
        self.summary = QLabel()
        self.summary.setObjectName("homeEyebrow")
        self.summary.setWordWrap(True)
        result.addWidget(self.summary)
        self.meter = WinMeter()
        result.addWidget(self.meter)
        facts = QHBoxLayout()
        self.facts = {}
        for key in ("Expected runs this inning", "Chance to score", "Leverage"):
            column = QVBoxLayout()
            name, value = QLabel(), QLabel()
            name.setObjectName("scoreKey")
            name.setWordWrap(True)
            value.setObjectName("metricValue")
            column.addWidget(name)
            column.addWidget(value)
            column.addStretch()
            facts.addLayout(column, 1)
            self.facts[key] = name, value
        result.addLayout(facts)
        pin = QHBoxLayout()
        self.pin = QPushButton()
        self.pin.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin.clicked.connect(self._pin)
        self.pinned = QLabel()
        self.pinned.setObjectName("scoreKey")
        self.pinned.setWordWrap(True)
        pin.addWidget(self.pin)
        pin.addWidget(self.pinned, 1)
        result.addLayout(pin)
        self.answers = QWidget()
        answers = QVBoxLayout(self.answers)
        answers.setContentsMargins(0, 0, 0, 0)
        answers.setSpacing(9)
        answers.addWidget(self.output)
        self.tactic_title = QLabel()
        self.tactic_title.setObjectName("homeSection")
        answers.addWidget(self.tactic_title)
        self.no_tactics = QLabel()
        self.no_tactics.setObjectName("subtitle")
        self.no_tactics.setWordWrap(True)
        answers.addWidget(self.no_tactics)
        self.card_grid = QGridLayout()
        self.card_grid.setSpacing(10)
        answers.addLayout(self.card_grid)
        answers.addStretch()
        self.columns.addWidget(self.answers, 7)

        changes = QFrame()
        changes.setObjectName("panel")
        change_layout = QVBoxLayout(changes)
        change_layout.setContentsMargins(16, 12, 16, 12)
        self.outcome_title = QLabel()
        self.outcome_title.setObjectName("homeSection")
        self.outcome_title.setWordWrap(True)
        change_layout.addWidget(self.outcome_title)
        self.outcomes = OutcomeRows()
        change_layout.addWidget(self.outcomes)
        root.addWidget(changes)
        self.disclaimer = QLabel()
        self.disclaimer.setObjectName("subtitle")
        self.disclaimer.setWordWrap(True)
        root.addWidget(self.disclaimer)
        root.addStretch()

        for box in (self.inning, self.away, self.home):
            box.valueChanged.connect(self._edited)
        self.half.idClicked.connect(self._edited)
        self.outs.idClicked.connect(self._edited)
        self.hitter.currentIndexChanged.connect(self._render)
        self._columns = 0
        self._sync_inputs()
        self.refresh_presentation()

    # ── Inputs ──────────────────────────────────────────────────────────────
    def set_situation(self, situation: Situation, teams: tuple[str, str] | None = None) -> None:
        """Load a moment from a game; the batter is supplied separately."""
        self.team_labels = teams
        self.situation = situation
        with QSignalBlocker(self.preset):
            self.preset.setCurrentIndex(0)
        self._sync_inputs()
        self._render()

    def expect_batter(self, player_id: int) -> None:
        self._pending_batter = player_id
        self._note = tr("Loading this batter's season…")
        self._render_batter_note()

    def set_batter(self, player_id: int, name: str, season: int, line: dict | None) -> None:
        """Put a real hitter at the plate, if his season line is complete."""
        if self._pending_batter not in (0, player_id):
            return
        self._pending_batter = 0
        found = model.batter_rates(line or {})
        if found is None:
            self._note = f"{name}: {tr('no complete batting line for this season; using a league-average hitter.')}"
            self._render_batter_note()
            return
        rates, pa = found
        self.batter = player_id, name, season, rates, pa
        self._note = ""
        with QSignalBlocker(self.hitter):
            index = self.hitter.findData("player")
            if index < 0:
                self.hitter.insertItem(0, "", "player")
                index = 0
            self.hitter.setItemText(index, f"{name} · {season}")
            self.hitter.setCurrentIndex(index)
        self._render()

    def rates(self) -> dict[str, float] | None:
        kind = self.hitter.currentData()
        if kind == "player" and self.batter:
            return self.batter[3]
        return model.scaled(1.22) if kind == "strong" else model.scaled(.8) if kind == "weak" else None

    def _use_preset(self, index: int) -> None:
        situation = self.preset.itemData(index)
        if isinstance(situation, Situation):
            self.team_labels = None
            self.situation = situation
            self._sync_inputs()
            self._render()

    def _toggle_base(self, base: int) -> None:
        self._change(bases=self.situation.bases ^ (1 << (base - 1)))

    def _edited(self, *_args) -> None:
        self._change(inning=self.inning.value(), bottom=self.half.checkedId() == 1, outs=self.outs.checkedId(),
                     away=self.away.value(), home=self.home.value())

    def _change(self, **values) -> None:
        self.situation = replace(self.situation, **values)
        with QSignalBlocker(self.preset):
            self.preset.setCurrentIndex(0)
        self._sync_inputs()
        self._render()

    def _sync_inputs(self) -> None:
        s = self.situation
        for box, value in ((self.inning, s.inning), (self.away, s.away), (self.home, s.home)):
            with QSignalBlocker(box):
                box.setValue(value)
        self.half_buttons[int(s.bottom)].setChecked(True)
        self.outs.button(s.outs).setChecked(True)
        for i, button in enumerate(self.base_buttons):
            button.setChecked(bool(s.bases >> i & 1))
        self.field.set_bases(s.bases)

    def _pin(self) -> None:
        self._pinned = None if self._pinned else (self.situation, self._home_value())
        self._render_pin()

    # ── Output ──────────────────────────────────────────────────────────────
    def _home_value(self) -> float:
        if self.situation.finished:
            return 1.
        value = model.plate_appearance_value(self.situation, self.rates())
        return value if self.situation.bottom else 1 - value

    def _labels(self) -> tuple[str, str]:
        return self.team_labels or (tr("Away"), tr("Home"))

    def _render(self, *_args) -> None:
        s, rates, labels = self.situation, self.rates(), self._labels()
        home = self._home_value()
        self.meter.set_value(home, s.bottom, labels)
        over = s.finished
        runners = "  ".join(f"{i}B" for i, on in enumerate(s.runners, 1) if on) or tr("Bases empty")
        self.summary.setText(tr("The home team has already won; this half is not played.") if over else "   ·   ".join((
            tr(f"{'Bottom' if s.bottom else 'Top'} {s.inning}"), f"{tr('Outs')} {s.outs}", runners,
            f"{labels[0]} {s.away} – {s.home} {labels[1]}")))
        swing = 0. if over else model.leverage(s)
        rows = [] if over else model.outcomes(s, rates)
        runs = 0. if over else self._runs(rates)
        for key, text in (("Expected runs this inning", "—" if over else f"{runs:.2f}"),
                          ("Chance to score", "—" if over else f"{model.score_probability(s):.0%}"),
                          ("Leverage", "—" if over else f"{swing:.1f} · {tr(model.leverage_band(swing))}")):
            self.facts[key][1].setText(text)
        self.outcomes.set_rows(rows, home if s.bottom else 1 - home)
        self._render_pin()
        self._render_batter_note()
        for card in self.cards:
            if card.bar is not None:
                self._rates_by_tactic[card.tactic.key] = card.bar.rate
            card.hide()
            card.deleteLater()
        self.cards = []
        for tactic in () if over else model.tactics(s, rates):
            card = TacticCard(tactic, self._rates_by_tactic.get(tactic.key, tactic.default_rate))
            card.acted.connect(lambda key: self.field.act(_moves(key, self.situation.bases)))
            self.cards.append(card)
        self.no_tactics.setVisible(not self.cards)
        self._columns = 0
        self._arrange()

    def _runs(self, rates) -> float:
        """Runs expected this inning: this batter first, average hitters after."""
        s = self.situation
        if rates is None:
            return model.run_expectancy(s)
        total = 0.
        for row in model.outcomes(s, rates):
            for p, bases, extra, runs in model._advance(row["event"], s.bases, s.outs):
                later = 0. if s.outs + extra >= 3 else model.run_expectancy(replace(s, bases=bases, outs=s.outs + extra))
                total += row["probability"] * p * (runs + later)
        return total

    def _render_pin(self) -> None:
        self.pin.setText(tr("Clear reference") if self._pinned else tr("Pin as reference"))
        if self._pinned is None:
            self.pinned.setText(tr("Pin this situation, then change anything to compare."))
            return
        s, home = self._pinned
        runners = " ".join(f"{i}B" for i, on in enumerate(s.runners, 1) if on) or tr("Bases empty")
        change = (self._home_value() - home) * 100
        labels = self._labels()
        self.pinned.setText(f"{tr('Reference')}: {tr(('Bottom' if s.bottom else 'Top') + f' {s.inning}')} · {tr('Outs')} {s.outs} · {runners} · "
                            f"{s.away}–{s.home}  →  {labels[1]} {change:+.1f}%p")

    def _render_batter_note(self) -> None:
        text = self._note
        if not text and self.hitter.currentData() == "player" and self.batter:
            text = (f"{self.batter[4]} PA · " + tr("The season line is blended with 200 league-average plate appearances."))
        self.batter_note.setText(text)
        self.batter_note.setVisible(bool(text))

    # ── Language and size ───────────────────────────────────────────────────
    def refresh_presentation(self) -> None:
        self.title.setText(tr("Strategy Lab"))
        self.lead.setText(tr("Set the situation, then see which decision actually raises the chance of winning."))
        self.preset.setItemText(0, tr("Load an example situation"))
        self.preset.setAccessibleName(tr("Load an example situation"))
        for i, (label, _situation) in enumerate(PRESETS, 1):
            self.preset.setItemText(i, tr(label))
        for key, label in self.captions.items():
            label.setText(tr(key))
        self.inning.setAccessibleName(tr("Inning"))
        for button, text in zip(self.half_buttons, ("Top half", "Bottom half")):
            button.setText(tr(text))
        for i, button in enumerate(self.base_buttons, 1):
            button.setText(f"{i}B")
            button.setAccessibleName(f"{tr('Runners')} {i}B")
        for i in range(3):
            self.outs.button(i).setAccessibleName(f"{tr('Outs')} {i}")
        labels = self._labels()
        for label, box, text in ((self.away_label, self.away, labels[0]), (self.home_label, self.home, labels[1])):
            label.setText(text)
            box.setAccessibleName(f"{tr('Score')} {text}")
        for key, text in (("average", "League-average hitter"), ("strong", "Strong hitter"), ("weak", "Weak hitter")):
            self.hitter.setItemText(self.hitter.findData(key), tr(text))
        self.hitter.setAccessibleName(tr("Batter"))
        for key, (name, _value) in self.facts.items():
            name.setText(tr(key))
        self.outcome_title.setText(tr("What this plate appearance can change"))
        self.tactic_title.setText(tr("Compare decisions"))
        self.no_tactics.setText(tr("No runner tactic applies here. Put a runner on base."))
        self.disclaimer.setText(tr("League-average model: it does not know the park, bullpen, defense, or runner speed. "
                                   "Use the success-rate slider for what you know about the players."))
        self._render()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        wide = self.viewport().width() >= 760
        self.columns.setDirection(QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom)
        self._arrange()

    def _arrange(self) -> None:
        page = self.viewport().width()
        width = page * 7 / 12 if page >= 760 else page
        columns = min(max(1, len(self.cards)), 1 if width < 520 else 2 if width < 900 else 3)
        if columns == self._columns:
            return
        self._columns = columns
        for i, card in enumerate(self.cards):
            self.card_grid.addWidget(card, i // columns, i % columns)
        for i in range(3):
            self.card_grid.setColumnStretch(i, int(i < columns))
