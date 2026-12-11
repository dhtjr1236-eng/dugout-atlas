"""Player presentation helpers: a compact tab stack and a source-switching WAR card."""
from __future__ import annotations

import math
from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt, QTimer
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (QApplication, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                             QSizePolicy, QStyle, QTabWidget, QToolButton)
from config.preferences import read_preferences
from config.theme_tokens import active_theme, tokens_for
from ui.components import StatCard
from ui.widgets.metric_grid import format_value


class ActivePageTabs(QTabWidget):
    """Height follows the visible page, not the tallest inactive analysis tab."""

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._fitting = False
        self._refit = QTimer(self)
        self._refit.setSingleShot(True)
        self._refit.timeout.connect(self._measure)
        self.currentChanged.connect(self.fit_page)

    def tabInserted(self, index):
        super().tabInserted(index)
        self.fit_page()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._refit.start(0)

    def fit_page(self, *_args):
        # Visibility changes invalidate Qt's wrapped-label hints on the next
        # event turn. Set an immediate bound and settle once after layout.
        self._measure()
        self._refit.start(0)

    def _measure(self):
        page = self.currentWidget()
        if self._fitting or page is None or self.indexOf(page) < 0:
            return
        self._fitting = True
        try:
            layout = page.layout()
            if layout is not None:
                layout.invalidate()
                layout.activate()
            page.updateGeometry()
            frame = self.style().pixelMetric(QStyle.PixelMetric.PM_DefaultFrameWidth, None, self)
            inner = max(1, self.width() - 2 * frame - 4)
            height = page.heightForWidth(inner) if page.hasHeightForWidth() else -1
            height = max(page.minimumSizeHint().height(), height if height >= 0 else page.sizeHint().height())
            wanted = self.tabBar().sizeHint().height() + height + 2 * frame + 4
            if self.minimumHeight() != wanted or self.maximumHeight() != wanted:
                self.setFixedHeight(wanted)
                self.updateGeometry()
        finally:
            self._fitting = False


def fit_table(table, cap):
    """Reserve only visible rows, with space for a horizontal bar at narrow widths."""
    row_pixels = sum(table.rowHeight(i) for i in range(min(table.rowCount(), 12)))
    height = (table.horizontalHeader().sizeHint().height() + row_pixels + 2 * table.frameWidth()
              + table.horizontalScrollBar().sizeHint().height() + 2)
    table.setFixedHeight(min(cap, height))


class _WarButton(QToolButton):
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
        else:
            super().keyPressEvent(event)


class WarCard(StatCard):
    """Render values from the current bundle; never fetch/recompute WAR on interaction."""
    PROVIDERS = {'fWAR': 'FanGraphs', 'bWAR': 'Baseball-Reference'}

    def __init__(self):
        super().__init__('fWAR', '\u2014', '', '')
        layout = self.layout()
        old = self.title_label
        layout.removeWidget(old)
        old.hide()
        old.deleteLater()
        row = QHBoxLayout()
        self.title_label = _WarButton(self)
        self.title_label.setObjectName('playerWarToggle')
        self.title_label.setText('fWAR')
        self.title_label.setAutoRaise(True)
        self.title_label.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.title_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.title_label.setCheckable(True)
        self.title_label.setEnabled(False)
        self.provider_label = QLabel('FanGraphs')
        self.provider_label.setObjectName('statCardSubtext')
        row.addWidget(self.title_label)
        row.addWidget(self.provider_label)
        row.addStretch()
        layout.insertLayout(0, row)
        self._values = {}
        self._woba = None
        self._fade = None
        self._cover = None
        self.title_label.toggled.connect(self._switch)
        self.title_label.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.title_label.setIconSize(QSize(15, 15))
        self.refresh_theme_style()

    def refresh_theme_style(self):
        super().refresh_theme_style()
        # StatCard calls this hook before its plain title has been replaced.
        if not isinstance(self.title_label, QToolButton):
            return
        t = tokens_for(active_theme())
        ink, accent = t['--color-text'], t['--color-primary']
        self.title_label.setStyleSheet(
            f"QToolButton#playerWarToggle {{ background: transparent; color: {ink};"
            " border: 1px solid transparent; border-radius: 4px; padding: 2px 4px; font-weight: 600; }"
            f"QToolButton#playerWarToggle:hover {{ background: {t['--color-primary-soft']}; }}"
            f"QToolButton#playerWarToggle:focus {{ border: 1px solid {accent}; }}"
        )
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="30" height="30" viewBox="0 0 16 16">'
               f'<path d="M2 5h10l-3-3 M14 11H4l3 3" fill="none" stroke="{accent}" '
               'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>')
        pix = QPixmap()
        if pix.loadFromData(svg.encode('ascii'), 'SVG'):
            pix.setDevicePixelRatio(2)
            self.title_label.setIcon(QIcon(pix))


    @staticmethod
    def number(value):
        try:
            if value is not None and math.isfinite(float(value)):
                return format_value(value)
        except (TypeError, ValueError, OverflowError):
            pass
        return '\u2014'

    def _stop_fade(self):
        if self._fade is not None:
            self._fade.stop()
            self._fade = None
        if self._cover is not None:
            self._cover.hide()
            self._cover.deleteLater()
            self._cover = None

    def loading(self):
        self._stop_fade()
        self._values = {}
        self._woba = None
        self.title_label.setEnabled(False)
        self.refresh_presentation()

    def bind(self, bundle):
        self._stop_fade()
        self._values = {'fWAR': bundle.fangraphs.get('fWAR'), 'bWAR': bundle.bref.get('bWAR')}
        self._woba = bundle.fangraphs.get('wOBA') if not bundle.profile.is_pitcher else None
        self.title_label.setEnabled(True)
        self.refresh_presentation()

    def refresh_presentation(self):
        current, alternate = ('bWAR', 'fWAR') if self.title_label.isChecked() else ('fWAR', 'bWAR')
        sub = f"{alternate}  {self.number(self._values.get(alternate))}"
        if self._woba is not None:
            sub += f"   \u00b7   wOBA  {self.number(self._woba)}"
        self.set_values(current, self.number(self._values.get(current)), '', sub)
        self.provider_label.setText(self.PROVIDERS[current])
        self.title_label.setAccessibleName(f"{current} ({self.PROVIDERS[current]})")
        hint = f"{current} ({self.PROVIDERS[current]}) \u21c4 {alternate} ({self.PROVIDERS[alternate]})"
        self.title_label.setToolTip(hint)
        self.title_label.setAccessibleDescription(hint)

    def _switch(self, _checked):
        self._stop_fade()
        app = QApplication.instance()
        motion = getattr(app, 'motion_manager', None)
        reduced = motion.reduced_motion() if motion else read_preferences()['reduce_motion']
        # Only the value area is captured. Native button hover/focus remains live.
        rect = self.value_label.geometry().united(self.subtext_label.geometry())
        pix = self.grab(rect) if self.isVisible() and not reduced and rect.isValid() else None
        self.refresh_presentation()
        if pix is None:
            return
        cover = QLabel(self)
        cover.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        cover.setGeometry(rect)
        cover.setPixmap(pix)
        cover.show()
        cover.raise_()
        effect = QGraphicsOpacityEffect(cover)
        cover.setGraphicsEffect(effect)
        fade = QPropertyAnimation(effect, b'opacity', cover)
        fade.setStartValue(1.0)
        fade.setEndValue(0.0)
        fade.setDuration(165)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._cover, self._fade = cover, fade
        fade.finished.connect(self._stop_fade)
        fade.start()
