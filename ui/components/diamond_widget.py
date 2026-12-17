"""Runners are rendered from feed occupancy, never animated between bases."""
from PyQt6.QtCore import QPointF, Qt, QVariantAnimation, QEasingCurve
from PyQt6.QtGui import QColor, QPainter, QPaintEvent, QPen, QPolygonF
from PyQt6.QtWidgets import QApplication, QWidget

from config.preferences import read_preferences
from config.theme_tokens import active_theme, tokens_for


class BaseballDiamondWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(58, 52)
        self.runner_1b = self.runner_2b = self.runner_3b = False
        self._changed = ()
        self._pulse = QVariantAnimation(self)
        self._pulse.setDuration(280)
        self._pulse.setStartValue(1.0)
        self._pulse.setEndValue(0.0)
        self._pulse.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._pulse.valueChanged.connect(lambda _value: self.update())

    def update_runners(self, r1: bool, r2: bool, r3: bool):
        old = self.runner_1b, self.runner_2b, self.runner_3b
        current = r1, r2, r3
        self.runner_1b, self.runner_2b, self.runner_3b = current
        self.setAccessibleName("  ".join(f"{index}B {'●' if runner else '○'}"
                                         for index, runner in enumerate(current, 1)))
        if current == old:
            return
        self._pulse.stop()
        self._changed = tuple(i for i, runner in enumerate(current) if runner and not old[i])
        if self._changed and self.isVisible():
            motion = getattr(QApplication.instance(), "motion_manager", None)
            reduced = motion.reduced_motion() if motion else read_preferences()["reduce_motion"]
            if not reduced:
                self._pulse.start()
        self.update()

    def hideEvent(self, event):
        self._pulse.stop()
        super().hideEvent(event)

    def refresh_theme_style(self):
        self.update()

    def paintEvent(self, event: QPaintEvent):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = tokens_for(active_theme())
        painter.translate(self.width() / 2, self.height() / 2)
        bases = (QPointF(17, 0), QPointF(0, -17), QPointF(-17, 0), QPointF(0, 17))
        painter.setPen(QPen(QColor(colors["--color-border-strong"]), 1.5))
        painter.drawPolygon(QPolygonF(bases))
        pulse = self._pulse.currentValue() if self._pulse.state() == self._pulse.State.Running else 0
        for index, occupied in enumerate((self.runner_1b, self.runner_2b, self.runner_3b)):
            size = 6 + (2 * pulse if index in self._changed else 0)
            color = QColor(colors["--color-primary" if occupied else "--color-border-strong"])
            painter.setPen(QPen(color, 1.5))
            painter.setBrush(color if occupied else QColor(colors["--color-surface"]))
            center = bases[index]
            painter.drawPolygon(QPolygonF([center + QPointF(x, y) for x, y in
                                           ((0, -size), (size, 0), (0, size), (-size, 0))]))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(colors["--color-text-muted"]))
        painter.drawPolygon(QPolygonF([QPointF(-4, 14), QPointF(4, 14), QPointF(4, 18),
                                       QPointF(0, 22), QPointF(-4, 18)]))
