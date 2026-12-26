"""Interactive win-probability line for one game timeline."""
from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, QSize, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QSizePolicy, QWidget

from config.i18n import tr
from config.theme_tokens import active_theme, game_colors, tokens_for
from services.game_replay import GameTimeline
from ui.motion import reduced_motion


class WinProbabilityChart(QWidget):
    """Home team up, away team down. Click or use the arrow keys to pick a play."""
    play_selected = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.timeline: GameTimeline | None = None
        self.current = -1
        self.hovered = -1
        self._key: frozenset[int] = frozenset()
        self._head = 0.             # Animated playhead, in play units.
        self._drawn = 1.            # Portion revealed after a game loads.
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(240)
        self._move = QVariantAnimation(self)
        self._move.setDuration(260)
        self._move.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._move.valueChanged.connect(self._set_head)
        self._reveal = QVariantAnimation(self)
        self._reveal.setDuration(720)
        self._reveal.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._reveal.valueChanged.connect(self._set_drawn)
        self.setAccessibleName(tr("Win probability"))

    def sizeHint(self) -> QSize:
        return QSize(640, self.fontMetrics().height() + 106)

    def minimumSizeHint(self) -> QSize:
        return QSize(240, self.sizeHint().height())

    def _set_head(self, value):
        self._head = float(value)
        self.update()

    def _set_drawn(self, value):
        self._drawn = float(value)
        self.update()

    def set_timeline(self, timeline: GameTimeline | None) -> None:
        fresh = timeline is not None and (self.timeline is None or self.timeline.game_pk != timeline.game_pk)
        self.timeline = timeline
        self._key = frozenset(timeline.key_moments()) if timeline else frozenset()
        self.hovered = -1
        self._reveal.stop()
        self._drawn = 1.
        if fresh and self.isVisible() and not reduced_motion():
            self._reveal.setStartValue(0.)
            self._reveal.setEndValue(1.)
            self._reveal.start()
        self.update()

    def set_current(self, index: int) -> None:
        count = len(self.timeline.plays) if self.timeline else 0
        if not 0 <= index < count:
            self.current = -1
            self.update()
            return
        moved = index != self.current and self.current >= 0
        self.current = index
        self._move.stop()
        if moved and self.isVisible() and not reduced_motion():
            self._move.setStartValue(self._head)
            self._move.setEndValue(float(index + 1))
            self._move.start()
        else:
            self._set_head(index + 1)
        play = self.timeline.plays[index]
        self.setAccessibleDescription(f"{self._when(play)} {play.description} "
                                      f"{self.timeline.home} {play.home_after:.0%}")

    @staticmethod
    def _when(play) -> str:
        return tr(f"{'Bottom' if play.before.bottom else 'Top'} {play.before.inning}")

    def hideEvent(self, event):
        self._move.stop()
        self._reveal.stop()
        self._drawn = 1.
        self._head = float(self.current + 1)
        super().hideEvent(event)

    # ── Coordinates ─────────────────────────────────────────────────────────
    def _plot(self) -> QRectF:
        line = self.fontMetrics().height()
        gutter = 46
        if self.timeline:
            gutter = max(gutter, 14 + max(self.fontMetrics().horizontalAdvance(t) for t in (self.timeline.away, self.timeline.home)))
        return QRectF(gutter, 10, max(1, self.width() - gutter - 48), max(1, self.height() - line - 20))

    def _x(self, step: float) -> float:
        plot = self._plot()
        return plot.left() + plot.width() * step / max(1, len(self.timeline.plays))

    def _y(self, home: float) -> float:
        plot = self._plot()
        return plot.bottom() - plot.height() * home

    def _at(self, x: float) -> int:
        if self.timeline is None:
            return -1
        plot = self._plot()
        count = len(self.timeline.plays)
        return max(0, min(count - 1, round((x - plot.left()) / plot.width() * count) - 1))

    # ── Input ───────────────────────────────────────────────────────────────
    def event(self, event):
        if event.type() == QEvent.Type.Leave:
            self.hovered = -1
            self.update()
        return super().event(event)

    def mouseMoveEvent(self, event):
        self.hovered = self._at(event.position().x())
        self.setCursor(Qt.CursorShape.PointingHandCursor if self.hovered >= 0 else Qt.CursorShape.ArrowCursor)
        self.update()

    def mousePressEvent(self, event):
        index = self._at(event.position().x())
        if event.button() == Qt.MouseButton.LeftButton and index >= 0:
            self.play_selected.emit(index)

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        if step and self.timeline:
            self.play_selected.emit(max(0, min(len(self.timeline.plays) - 1, self.current + step)))
        else:
            super().keyPressEvent(event)

    def refresh_theme_style(self):
        self.updateGeometry()
        self.update()

    # ── Painting ────────────────────────────────────────────────────────────
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colours, teams = tokens_for(active_theme()), game_colors()
        ink, muted = QColor(colours["--color-text"]), QColor(colours["--color-text-muted"])
        surface = QColor(colours["--color-surface"])
        frame = QPainterPath()
        frame.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 7, 7)
        painter.fillPath(frame, surface)
        painter.setPen(QColor(colours["--color-primary" if self.hasFocus() else "--color-border"]))
        painter.drawPath(frame)
        if self.timeline is None:
            painter.setPen(muted)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, tr("No plays to replay yet."))
            return
        plot, plays = self._plot(), self.timeline.plays
        points = [QPointF(self._x(0), self._y(plays[0].home_before))]
        points += [QPointF(self._x(i + 1), self._y(p.home_after)) for i, p in enumerate(plays)]

        # Innings as quiet columns, labelled once each.
        painter.setPen(QPen(QColor(colours["--color-border"]), 1))
        starts = {}
        for i, play in enumerate(plays):
            starts.setdefault(play.before.inning, i)
        edges = [*starts.values(), len(plays)]
        for number, (inning, start) in enumerate(starts.items()):
            left, right = self._x(start), self._x(edges[number + 1])
            painter.setPen(QPen(QColor(colours["--color-border"]), 1))
            if start:
                painter.drawLine(QPointF(left, plot.top()), QPointF(left, plot.bottom()))
            painter.setPen(muted)
            if right - left > painter.fontMetrics().horizontalAdvance(str(inning)) + 2:
                painter.drawText(QRectF(left, plot.bottom() + 3, right - left, painter.fontMetrics().height()),
                                 Qt.AlignmentFlag.AlignCenter, str(inning))
        middle = self._y(.5)
        painter.setPen(QPen(QColor(colours["--color-border-strong"]), 1))
        painter.drawLine(QPointF(plot.left(), middle), QPointF(plot.right(), middle))
        for value, text in ((1., "100%"), (.5, "50%"), (0., "100%")):
            painter.setPen(muted)
            painter.drawText(QRectF(plot.right() + 6, self._y(value) - 9 + (9 if value == 1 else -9 if not value else 0), 44, 18),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        bold = QFont(self.font())
        bold.setBold(True)
        painter.setFont(bold)
        for label, side, top in ((self.timeline.home, "home", plot.top()), (self.timeline.away, "away", plot.bottom() - 18)):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(teams[side]))
            painter.drawEllipse(QPointF(7, top + 9.5), 3, 3)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(ink)
            painter.drawText(QRectF(13, top, plot.left() - 13, 19), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        painter.setFont(self.font())

        line = QPainterPath(points[0])
        for point in points[1:]:
            line.lineTo(point)
        area = QPainterPath(line)
        area.lineTo(points[-1].x(), middle)
        area.lineTo(points[0].x(), middle)
        area.closeSubpath()
        painter.save()
        painter.setClipRect(QRectF(plot.left(), 0, plot.width() * self._drawn + 1, self.height()))
        for side, clip in (("home", QRectF(plot.left(), 0, plot.width(), middle)),
                           ("away", QRectF(plot.left(), middle, plot.width(), self.height()))):
            painter.save()
            painter.setClipRect(clip, Qt.ClipOperation.IntersectClip)
            wash = QColor(teams[side])
            wash.setAlpha(54)
            painter.fillPath(area, wash)
            painter.setPen(QPen(QColor(teams[side]), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(line)
            painter.restore()
        for index in self._key:             # Decisive plays, ringed in the surface.
            painter.setPen(QPen(surface, 2))
            painter.setBrush(QColor(teams["home" if plays[index].home_after >= .5 else "away"]))
            painter.drawEllipse(points[index + 1], 5, 5)
        painter.restore()

        if self.current >= 0:
            low = max(0, min(len(points) - 1, int(self._head)))
            high = min(len(points) - 1, low + 1)
            part = self._head - low
            spot = points[low] * (1 - part) + points[high] * part
            painter.setPen(QPen(ink, 1.5))
            painter.drawLine(QPointF(spot.x(), plot.top()), QPointF(spot.x(), plot.bottom()))
            painter.setPen(QPen(surface, 2))
            painter.setBrush(ink)
            painter.drawEllipse(spot, 6, 6)
        if self.hovered >= 0:
            self._tooltip(painter, points[self.hovered + 1], plays[self.hovered], colours)

    def _tooltip(self, painter, spot, play, colours):
        plot = self._plot()
        painter.setPen(QPen(QColor(colours["--color-text-muted"]), 1, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(spot.x(), plot.top()), QPointF(spot.x(), plot.bottom()))
        leader, value = ((self.timeline.home, play.home_after) if play.home_after >= .5
                         else (self.timeline.away, 1 - play.home_after))
        rows = [f"{self._when(play)}  ·  {tr(play.event) or tr('In progress')}",
                f"{self.timeline.away} {play.away} – {play.home} {self.timeline.home}   {leader} {value:.0%}"]
        metrics = painter.fontMetrics()
        width = max(metrics.horizontalAdvance(row) for row in rows) + 22
        height = metrics.height() * 2 + 14
        left = spot.x() + 12 if spot.x() + 12 + width < self.width() - 4 else spot.x() - 12 - width
        top = plot.top() + 2 if spot.y() > self.height() / 2 else plot.bottom() - height - 2
        box = QRectF(max(4., left), top, width, height)
        painter.setPen(QColor(colours["--color-border-strong"]))
        painter.setBrush(QColor(colours["--color-surface-muted"]))
        painter.drawRoundedRect(box, 6, 6)
        painter.setPen(QColor(colours["--color-text"]))
        painter.drawText(box.adjusted(11, 7, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, "\n".join(rows))
