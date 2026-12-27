"""Compact navigation and schedule drawing for the desktop shell."""
from __future__ import annotations

from math import cos, pi, sin

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QStyle, QStyledItemDelegate, QTabWidget, QWidget

from config.i18n import tr
from config.theme_tokens import active_theme, tokens_for
from ui.motion import PageSweep, reduced_motion


# Line icons are defined in a common 20-unit coordinate space for sharp HiDPI rendering.
_PATHS = {
    'external': 'M10 4H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2v-5M9 11l8-8m-5 0h5v5',
    'search': 'M14 8.5a5.5 5.5 0 1 1-11 0 5.5 5.5 0 0 1 11 0M12.5 12.5 17 17',
    'sidebar': 'M4 3h12q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V5q0-2 2-2ZM7 3v14',
    'settings': 'M2 6h3m4 0h9M2 14h9m4 0h3M9 6a2 2 0 1 1-4 0 2 2 0 0 1 4 0M15 14a2 2 0 1 1-4 0 2 2 0 0 1 4 0',
    'refresh': 'M17 8a7 7 0 1 0-.6 6M17 3v5h-5',
    'prev': 'M12 5l-5 5 5 5',
    'next': 'M8 5l5 5-5 5',
    'down': 'M5 8l5 5 5-5',
    'up': 'M5 12l5-5 5 5',
    'compare': 'M2.5 4h6v12h-6zM11.5 4h6v12h-6zM5.5 8v4M14.5 8v4',
    'back': 'M16 10H4M9 5l-5 5 5 5',
    'forward': 'M4 10h12M11 5l5 5-5 5',
    'replay': 'M5 3.5v13l11-6.5zM2 4v12',
    'strategy': 'M10 2.5 17.5 10 10 17.5 2.5 10zM10 7.5 12.5 10 10 12.5 7.5 10z',
    'race': 'M2 16V4M2 16h16M5 12l4-5 3 3 5-7M14 3h3v3',
    'standings': 'M2 4h16M2 8h16M2 12h16M2 16h16M6 4v12M13 4v12',
}


def line_icon(name: str, color: str) -> QIcon:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20">'
           f'<path fill="none" stroke="{color}" stroke-width="1.65" stroke-linecap="round" '
           f'stroke-linejoin="round" d="{_PATHS[name]}"/></svg>')
    pixmap = QPixmap(60, 60)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(svg.encode('ascii')).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(3)
    return QIcon(pixmap)


class WorkspaceTabs(QTabWidget):
    """Don't let a hidden table make a smaller page scroll a second time."""

    def __init__(self):
        super().__init__()
        self._shown = None
        self._sweep = None
        self.currentChanged.connect(self.updateGeometry)
        self.currentChanged.connect(self._sweep_to)

    def _sweep_to(self, index: int) -> None:
        old, new = self._shown, self.widget(index)
        self._shown = new
        if self._sweep is not None:
            self._sweep.stop()
        if old is None or new is None or old is new or not self.isVisible() or reduced_motion():
            return
        # Both pages are the size of the stack, so their pictures line up.
        size = old.size()
        if size.isEmpty():
            return
        direction = index - self.indexOf(old)
        if self._sweep is None:
            self._sweep = PageSweep(new.parentWidget())
        if new.size() != self._sweep.parentWidget().size():
            new.resize(self._sweep.parentWidget().size())
        self._sweep.setGeometry(self._sweep.parentWidget().rect())
        self._sweep.start(old.grab(), new.grab(), direction)

    def minimumSizeHint(self):
        page = self.currentWidget()
        if page is None:
            return super().minimumSizeHint()
        bar = self.tabBar().minimumSizeHint()
        body = page.minimumSizeHint().expandedTo(page.minimumSize())
        return QSize(max(bar.width(), body.width()), bar.height() + body.height() + 2)


class GameRows(QStyledItemDelegate):
    """Align scores down the list without parsing translated item text."""

    def sizeHint(self, option, index):
        return QSize(0, 2 * option.fontMetrics.height() + 22)

    def paint(self, painter, option, index):
        game = index.data(Qt.ItemDataRole.UserRole)
        if game is None:
            return super().paint(painter, option, index)
        colors = tokens_for(active_theme())
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        surface = 'surface-selected' if selected else 'surface-muted' if hovered else 'surface'
        bounds = option.rect
        painter.save()
        painter.setClipRect(bounds)
        painter.fillRect(bounds, QColor(colors['--color-' + surface]))
        painter.fillRect(bounds.left(), bounds.bottom(), bounds.width(), 1, QColor(colors['--color-border']))
        accent = QColor(colors['--color-primary'])
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setPen(accent)
            painter.drawRect(bounds.adjusted(0, 0, -1, -1))
        row = bounds.adjusted(12, 6, -12, -6)
        ink = QColor(colors['--color-text'])
        muted = QColor(colors['--color-text-muted'])
        team_font = QFont(option.font)
        team_font.setWeight(QFont.Weight.DemiBold)
        score_font = QFont(team_font)
        score_font.setWeight(QFont.Weight.Bold)
        score_width = QFontMetrics(score_font).horizontalAdvance('000')
        team_width = min(row.width() * 2 // 5, QFontMetrics(team_font).horizontalAdvance('WWWWW') + 8)
        middle = Qt.AlignmentFlag.AlignVCenter
        for i, team in enumerate((game.away, game.home)):
            line = row.adjusted(0, i * row.height() // 2, 0, -(1-i) * row.height() // 2)
            name = team.abbreviation or team.name
            painter.setFont(team_font)
            painter.setPen(ink)
            label = painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, team_width - 4)
            painter.drawText(line, middle | Qt.AlignmentFlag.AlignLeft, label)
            score = str(team.score) if team.score is not None else '–'
            painter.setFont(score_font)
            painter.setPen(accent if selected else ink)
            line.setWidth(team_width + score_width)
            painter.drawText(line, middle | Qt.AlignmentFlag.AlignRight, score)
        row.setLeft(row.left() + team_width + score_width + 10)
        painter.setFont(option.font)
        status = tr(game.detailed_status or game.status)
        inning = tr(f'{game.inning_state} {game.inning}'.strip()) if game.inning else ''
        if inning:
            row.setHeight(row.height() // 2)
        for label in (status, inning):
            if label:
                painter.setPen(muted if label == status else accent)
                text = painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, row.width())
                painter.drawText(row, middle | Qt.AlignmentFlag.AlignRight, text)
            row.translate(0, row.height())
        painter.restore()


class LoadingCompanion(QWidget):
    """The brand mark becomes a cap-wearing bean while data requests are active."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.count = 0
        self.phase = 0.
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(2200)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.setLoopCount(-1)
        self.animation.valueChanged.connect(self._frame)

    def _frame(self, value):
        self.phase = float(value)
        self.update()

    def set_count(self, count: int):
        self.count = count
        self.refresh_theme_style()

    def refresh_theme_style(self):
        label = f"{tr('Loading…')} ({self.count})"
        self.setAccessibleName(label)
        self.setToolTip(label)
        if self.count and self.isVisible() and not reduced_motion():
            if self.animation.state() != self.animation.State.Running:
                self.animation.start()
        else:
            self.animation.stop()
            self._frame(0.)
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_theme_style()

    def hideEvent(self, event):
        self.animation.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        palette = tokens_for(active_theme())
        ink = QColor('#102039')
        accent = QColor(palette['--color-primary'])
        phase = self.phase * 2 * pi
        rise = (1 - cos(phase * 2)) * 1.7
        blink = min(1., abs(self.phase - .71) * 26)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(self.width() / 44, self.height() / 44)
        painter.setPen(Qt.PenStyle.NoPen)
        shadow = QColor(palette['--color-text'])
        shadow.setAlpha(42)
        painter.setBrush(shadow)
        painter.drawEllipse(QPointF(22, 40), 13 - rise, 1.6)
        painter.translate(22, 24 - rise)
        painter.rotate(5 * sin(phase))
        painter.scale(1.025 - rise * .014, .97 + rise * .018)
        body = QRadialGradient(QPointF(-6, -6), 24)
        body.setColorAt(0, QColor('#FFFFFF'))
        body.setColorAt(.69, QColor('#EEF3FC'))
        body.setColorAt(1, QColor('#A9B9D4'))
        painter.setBrush(body)
        painter.setPen(QPen(ink, 1.25))
        painter.drawRoundedRect(QRectF(-15, -13, 30, 27), 13.5, 13.5)
        painter.setBrush(ink)
        painter.setPen(Qt.PenStyle.NoPen)
        for x in (-5, 5):
            painter.drawEllipse(QPointF(x + sin(phase) * 1.25, 2), 1.9, .65 + 2.6 * blink)
        cap = QPainterPath()
        cap.moveTo(-14, -6)
        cap.cubicTo(-14, -22, 7, -24, 12, -10)
        cap.lineTo(17, -9)
        cap.quadTo(20, -7, 14, -6)
        cap.closeSubpath()
        painter.setPen(QPen(ink, 1.3))
        painter.setBrush(accent)
        painter.drawPath(cap)
        painter.setPen(QPen(QColor(palette['--on-primary']), 1.6))
        painter.drawRoundedRect(QRectF(-5, -14, 4, 4), 1, 1)
        painter.end()


# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
