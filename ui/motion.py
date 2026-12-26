"""Short, interruptible UI feedback. Never delays or synthesizes input actions."""
from PyQt6.QtCore import QEvent, QEasingCurve, QPropertyAnimation, QRectF, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPixmap
from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QApplication, QPushButton, QToolButton, QScrollArea, QTabBar, QTabWidget, QWidget
from config.preferences import read_preferences
from config.theme_tokens import active_theme, tokens_for


def reduced_motion() -> bool:
    manager = getattr(QApplication.instance(), 'motion_manager', None)
    return manager.reduced_motion() if manager is not None else read_preferences()['reduce_motion']


def reveal_height(widget: QWidget, expanded: bool) -> None:
    """Interruptible, in-place disclosure. Release the height cap after settling."""
    previous = getattr(widget, '_reveal_animation', None)
    if previous is not None:
        previous.stop()
        previous.deleteLater()
    else:
        widget._reveal_maximum = widget.maximumHeight()
    widget._reveal_animation = None

    def settle():
        widget.setVisible(expanded)
        widget.setMaximumHeight(widget._reveal_maximum)
        animation = widget._reveal_animation
        if animation is not None:
            widget._reveal_animation = None
            animation.deleteLater()

    if reduced_motion() or not widget.window().isVisible():
        settle()
        return
    start = 0 if widget.isHidden() else widget.height()
    target = 0
    if expanded:
        widget.ensurePolished()
        widget.setMaximumHeight(start)
        widget.show()
        target = widget.sizeHint().expandedTo(widget.minimumSizeHint()).height()
        if widget.hasHeightForWidth():
            target = max(target, widget.heightForWidth(widget.width()))
        target = min(widget._reveal_maximum, target)
    if start == target:
        settle()
        return
    animation = QPropertyAnimation(widget, b'maximumHeight', widget)
    widget._reveal_animation = animation
    animation.setDuration(210 if expanded else 165)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    animation.setStartValue(start)
    animation.setEndValue(target)
    animation.finished.connect(settle)
    animation.start()


class _Overlay(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setStyleSheet('background: transparent; border: none;')
        self.setGeometry(parent.rect())
        self.hide()


class ButtonFeedback(_Overlay):
    def __init__(self, button):
        super().__init__(button)
        self.setObjectName('_motion_button_feedback')
        self.level = 0.
        self.animation = QVariantAnimation(self)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self._frame)

    def _frame(self, value):
        self.level = float(value)
        self.setVisible(self.level > .001)
        self.raise_()
        self.update()

    def target(self, value, duration, animate=True):
        self.animation.stop()
        if not animate:
            self._frame(value)
            return
        self.animation.setDuration(duration)
        self.animation.setStartValue(self.level)
        self.animation.setEndValue(value)
        self.animation.start()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(tokens_for(active_theme())['--color-primary'])
        # Tint from the press point without resizing the label or moving its hit box.
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)
        painter.setClipPath(path)
        color.setAlpha(round(28 * self.level))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        radius = max(self.width(), self.height()) * self.level
        painter.drawEllipse(getattr(self, 'origin', path.boundingRect().center()), radius, radius)


class TabIndicator(_Overlay):
    def __init__(self, bar, manager):
        super().__init__(bar)
        self.setObjectName('_motion_tab_indicator')
        self.manager = manager
        self.position = QRectF(bar.tabRect(bar.currentIndex()))
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(190)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self._frame)
        bar.currentChanged.connect(self.move_to_selection)
        self.show()

    def _frame(self, value):
        self.position = QRectF(value)
        self.update()

    def move_to_selection(self, index):
        self.animation.stop()
        target = QRectF(self.parentWidget().tabRect(index))
        if self.manager.reduced_motion():
            self._frame(target)
            return
        self.animation.setStartValue(self.position)
        self.animation.setEndValue(target)
        self.animation.start()
        self.show()
        self.raise_()

    def paintEvent(self, event):
        if self.parentWidget().currentIndex() < 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens_for(active_theme())['--color-primary']))
        rect = self.position
        painter.drawRoundedRect(QRectF(rect.left()+10,rect.bottom()-3, max(0.,rect.width()-20),3), 1.5, 1.5)


def smear(pixmap: QPixmap, length: float) -> QPixmap:
    """Horizontal motion blur by resampling: cheap enough to prepare on a click."""
    if pixmap.isNull() or length < 2:
        return pixmap
    ratio = pixmap.devicePixelRatio()
    narrow = max(8, round(pixmap.width() / max(1., length * ratio / 2)))
    smooth = Qt.TransformationMode.SmoothTransformation
    ignore = Qt.AspectRatioMode.IgnoreAspectRatio
    blurred = pixmap.scaled(narrow, pixmap.height(), ignore, smooth).scaled(
        pixmap.width(), pixmap.height(), ignore, smooth)
    blurred.setDevicePixelRatio(ratio)
    return blurred


class PageSweep(QWidget):
    """Carry one page into the next in the direction of travel.

    Only pictures move. The new page is already in place and accepts input
    beneath this overlay, and any further navigation replaces the sweep.
    """
    DURATION = 260
    TRAVEL = 150

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        # Opaque, so Qt does not repaint the busy page beneath on every frame.
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.hide()
        self.setObjectName('_motion_page_sweep')
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(self.DURATION)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.valueChanged.connect(self._frame)
        self.animation.finished.connect(self.stop)
        self._pages = ()
        self.direction = 1

    def _frame(self, _value) -> None:
        self.update()

    def hideEvent(self, event):
        # Closing the window mid-sweep must not leave a clock running into it.
        self.animation.stop()
        self._pages = ()
        super().hideEvent(event)

    def start(self, old: QPixmap, new: QPixmap, direction: int) -> None:
        self.animation.stop()
        self.direction = 1 if direction >= 0 else -1
        self._pages = (old, smear(old, 34), new, smear(new, 34))
        self._canvas = QColor(tokens_for(active_theme())['--color-bg'])
        self.show()
        self.raise_()
        self.animation.start()

    def stop(self) -> None:
        self.animation.stop()
        self._pages = ()
        self.hide()

    def paintEvent(self, event):
        if not self._pages:
            return
        progress = float(self.animation.currentValue() or 0.)
        eased = 1 - (1 - progress) ** 3
        speed = (1 - progress) ** 2         # Derivative of the ease, 1 → 0.
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._canvas)
        old, old_blur, new, new_blur = self._pages
        leaving = max(0., 1 - progress * 2.6)
        if leaving:
            x = -self.direction * self.TRAVEL * eased
            painter.setOpacity(leaving)
            painter.drawPixmap(round(x), 0, old)
            painter.setOpacity(leaving * min(1., progress * 6))
            painter.drawPixmap(round(x), 0, old_blur)
        x = self.direction * self.TRAVEL * (1 - eased)
        arriving = min(1., progress * 2.6)
        painter.setOpacity(arriving)
        painter.drawPixmap(round(x), 0, new)
        painter.setOpacity(arriving * speed)
        painter.drawPixmap(round(x), 0, new_blur)


class ScoreFlash(_Overlay):
    """One light streak across a card whose score just changed."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('_motion_score_flash')
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(620)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self.animation.valueChanged.connect(self._frame)
        self.animation.finished.connect(self.hide)

    def _frame(self, _value) -> None:
        self.update()

    def hideEvent(self, event):
        self.animation.stop()
        super().hideEvent(event)

    def run(self) -> None:
        self.animation.stop()
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.animation.start()

    def paintEvent(self, event):
        progress = float(self.animation.currentValue() or 0.)
        width = self.width() * .45
        left = -width + (self.width() + width) * progress
        glow = QColor(tokens_for(active_theme())['--color-primary'])
        clear = QColor(glow)
        clear.setAlpha(0)
        glow.setAlpha(round(95 * (1 - progress * .5)))
        streak = QLinearGradient(left, 0, left + width, 0)
        streak.setColorAt(0, clear)          # Long tail behind, sharp front.
        streak.setColorAt(.86, glow)
        streak.setColorAt(1, clear)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 7, 7)
        painter.fillPath(path, streak)


def flash_score(card: QWidget) -> None:
    """Mark a real change of score. Reduced motion keeps the new number only."""
    if reduced_motion() or not card.isVisible():
        return
    overlay = card.findChild(ScoreFlash, '_motion_score_flash', Qt.FindChildOption.FindDirectChildrenOnly)
    (overlay or ScoreFlash(card)).run()


class MotionManager(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self._reduced = read_preferences()['reduce_motion']
        app.installEventFilter(self)

    def reduced_motion(self):
        if self._reduced:
            return True
        hints = self.app.styleHints()
        for name in ('reduceMotion', 'reducedMotion'):
            getter = getattr(hints, name, None)
            if callable(getter) and getter():
                return True
        return False

    def refresh_preferences(self):
        self._reduced = read_preferences()['reduce_motion']
        for window in self.app.topLevelWidgets():
            companion = getattr(window, 'loading_companion', None)
            if companion is not None:
                companion.refresh_theme_style()
        if self.reduced_motion():
            for widget in self.app.allWidgets():
                if isinstance(widget, ButtonFeedback):
                    widget.animation.stop()
                    widget._frame(0.)
                elif isinstance(widget, TabIndicator):
                    widget.move_to_selection(widget.parentWidget().currentIndex())
                elif isinstance(widget, PageSweep):
                    widget.stop()
                elif isinstance(widget, ScoreFlash):
                    widget.animation.stop()
                    widget.hide()
                animation = getattr(widget, '_smooth_scroll', None)
                if animation is not None:
                    animation.stop()
                for name in ('_reveal_animation', '_sidebar_animation'):
                    transition = getattr(widget, name, None)
                    if transition is not None and transition.state() == transition.State.Running:
                        transition.setCurrentTime(transition.duration())

    def eventFilter(self, widget, event):
        kind = event.type()
        if isinstance(widget, (QPushButton, QToolButton)):
            relevant = (QEvent.Type.Enter,QEvent.Type.Leave,QEvent.Type.MouseButtonPress,
                        QEvent.Type.MouseButtonRelease,QEvent.Type.KeyPress,QEvent.Type.KeyRelease,
                        QEvent.Type.Hide,QEvent.Type.EnabledChange,QEvent.Type.FocusOut,QEvent.Type.Resize)
            if kind not in relevant:
                return False
            overlay = widget.findChild(ButtonFeedback, '_motion_button_feedback')
            if kind in (QEvent.Type.Hide,QEvent.Type.EnabledChange,QEvent.Type.FocusOut):
                if overlay is not None:
                    overlay.target(0, 0, False)
                return False
            if not widget.isEnabled():
                return False
            if kind == QEvent.Type.Resize:
                if overlay is not None:
                    overlay.setGeometry(widget.rect())
                return False
            if kind in (QEvent.Type.MouseButtonPress,QEvent.Type.MouseButtonRelease) and event.button() != Qt.MouseButton.LeftButton:
                return False
            if kind in (QEvent.Type.KeyPress,QEvent.Type.KeyRelease):
                if event.key() not in (Qt.Key.Key_Space,Qt.Key.Key_Return,Qt.Key.Key_Enter) or event.isAutoRepeat():
                    return False
            if overlay is None:
                overlay = ButtonFeedback(widget)
                widget._button_feedback = overlay
            pressed = kind in (QEvent.Type.MouseButtonPress,QEvent.Type.KeyPress)
            if pressed:
                overlay.origin = (event.position() if kind == QEvent.Type.MouseButtonPress
                                  else QRectF(widget.rect()).center())
            target = 1. if pressed else .35 if kind == QEvent.Type.Enter or (kind in (QEvent.Type.MouseButtonRelease,QEvent.Type.KeyRelease) and widget.underMouse()) else 0.
            overlay.target(target, 80 if pressed else 160, not self.reduced_motion())
        elif isinstance(widget, QTabWidget) and kind == QEvent.Type.Show:
            bar = widget.tabBar()
            widget._motion_bar = bar
            overlay = bar.findChild(TabIndicator, '_motion_tab_indicator')
            if overlay is None:
                overlay = TabIndicator(bar, self)
            bar._tab_indicator = overlay
            overlay.setGeometry(bar.rect())
            overlay.show()
            overlay.raise_()
        elif isinstance(widget, QTabBar) and kind in (QEvent.Type.Show,QEvent.Type.Resize):
            overlay = widget.findChild(TabIndicator, '_motion_tab_indicator')
            if overlay is None:
                overlay = TabIndicator(widget, self)
                widget._tab_indicator = overlay
            overlay.setGeometry(widget.rect())
            overlay.animation.stop()
            overlay._frame(QRectF(widget.tabRect(widget.currentIndex())))
            overlay.show()
            overlay.raise_()
        elif (isinstance(widget, QWidget) and kind == QEvent.Type.Wheel and
              isinstance(widget.parentWidget(), QScrollArea)):
            area = widget.parentWidget()
            if (widget is not area.viewport() or self.reduced_motion() or
                not event.pixelDelta().isNull() or event.modifiers() != Qt.KeyboardModifier.NoModifier or
                not event.angleDelta().y()):
                return False
            bar = area.verticalScrollBar()
            if bar.maximum() <= bar.minimum():
                return False
            animation = getattr(area, '_smooth_scroll', None)
            if animation is None:
                animation = QPropertyAnimation(bar, b'value', area)
                animation.setDuration(170)
                animation.setEasingCurve(QEasingCurve.Type.OutCubic)
                area._smooth_scroll = animation
            current = bar.value()
            target = animation.endValue() if animation.state() == animation.State.Running else current
            animation.stop()
            target = max(bar.minimum(), min(bar.maximum(), round(target - event.angleDelta().y()/120 * bar.singleStep()*3)))
            if current == target:
                return False  # Allow a parent viewport to take over at the edge.
            animation.setStartValue(current)
            animation.setEndValue(target)
            animation.start()
            event.accept()
            return True
        return False
