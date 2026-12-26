"""Season Race on the move: the opening, the running heads and the finish.

Nothing here owns data. The Matplotlib chart stays the reference picture; the
track paints over a still of it and hands back to it whenever it stops. Heads
travel along the straight line between two samples, but a printed number is
always the last sample that was really passed.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from math import cos, hypot, pi, sin

from PyQt6.QtCore import QElapsedTimer, QEvent, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath,
                         QPen, QPixmap, QPolygonF, QRadialGradient, QTransform)
from PyQt6.QtWidgets import QApplication, QWidget

from ui.motion import reduced_motion

_INK = QColor("#F8FAFC")
_NIGHT = QColor("#060B18")


def _out(value: float) -> float:
    return 1 - (1 - max(0., min(1., value))) ** 3


def _tint(colour, alpha: float) -> QColor:
    tinted = QColor(colour)
    tinted.setAlphaF(max(0., min(1., alpha)))
    return tinted


def marker_sprite(renderer, player_id: int, name: str, colour: str, mode: str, dpi: float) -> QPixmap:
    """The chart's own marker as a picture, sharp at the requested dpi."""
    photo = renderer.photo(player_id) if mode == "headshot" else None
    if photo is None:
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        from matplotlib.offsetbox import AnnotationBbox
        from ui.character_renderer import CharacterRenderer
        figure = Figure(figsize=(44 / 72, 44 / 72), dpi=dpi, facecolor="none")
        canvas = FigureCanvasAgg(figure)
        # A Matplotlib artist belongs to one figure, so never borrow the chart's.
        figure.add_artist(AnnotationBbox(CharacterRenderer().marker(player_id, name, colour), (.5, .5),
                                         xycoords="figure fraction", frameon=False, pad=0))
        canvas.draw()
        photo = canvas.buffer_rgba()
    height, width = photo.shape[:2]
    data = bytes(photo.tobytes())
    return QPixmap.fromImage(QImage(data, width, height, width * 4, QImage.Format.Format_RGBA8888).copy())


class _Clocked(QWidget):
    """A click-through overlay driven by ``advance`` so tests need no waiting."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.hide()                         # Its hideEvent already needs the timer.

    def _tick(self) -> None:
        self.advance(min(.05, self._clock.restart() / 1000))

    @property
    def running(self) -> bool:
        return self._timer.isActive()

    def _run(self) -> None:
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        if not self._timer.isActive():
            self._clock.start()
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)


@dataclass(slots=True)
class Runner:
    label: str                              # A / B / C
    name: str
    colour: str
    samples: list[tuple[float, float]]      # Real samples only, by axis index.
    texts: list[str]                        # Printed value of each sample.
    sprite: QPixmap
    lift: float = 0.                        # Marker offset in pixels, up is positive.
    peak: int = -1                          # Sample index to celebrate.
    dodge: float = 0.                       # Eased extra lift while heads would overlap.

    def passed(self, position: float) -> int:
        """Index of the last sample reached, or -1."""
        return bisect_right(self.samples, position + 1e-6, key=lambda s: s[0]) - 1

    def at(self, position: float) -> tuple[float, float] | None:
        i = self.passed(position)
        if i < 0:
            return None
        if i + 1 == len(self.samples):
            return self.samples[i]
        (x0, y0), (x1, y1) = self.samples[i:i + 2]
        share = max(0., min(1., (position - x0) / (x1 - x0)))
        return x0 + (x1 - x0) * share, y0 + (y1 - y0) * share


def leader(runners: list[Runner], position: float) -> int | None:
    """Who is ahead on the samples passed so far; None before all start or level."""
    places = [r.passed(position) for r in runners]
    if len(runners) < 2 or min(places) < 0:
        return None
    values = [r.samples[i][1] for r, i in zip(runners, places)]
    best = max(values)
    return values.index(best) if values.count(best) == 1 else None


class RaceTrack(_Clocked):
    """Paints the moving part of the race over a still of the chart."""
    arrived = pyqtSignal()
    FINALE = 2.6

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("_motion_race_track")
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.runners: list[Runner] = []
        self.position = self.target = 0.
        self.lead_text = ""
        self.celebrate = True
        self._rate = 0.
        self._backdrop = QPixmap()
        self._box = QRectF()
        self._xlim = self._ylim = (0., 1.)
        self._front: int | None = None
        self._bursts: list[list] = []       # [x, y, colour, age, size]
        self._banner: list | None = None    # [title, detail, colour, age]
        self._finale: float | None = None
        self._time = 0.

    def refit(self) -> None:
        """The chart changed size, so the still under the runners is out of date."""
        if not self.isHidden():
            self.stop()
            QTimer.singleShot(0, self.arrived)  # Once the canvas has settled.

    def set_scene(self, backdrop: QPixmap, box: QRectF, xlim, ylim, runners: list[Runner], lead_text: str) -> None:
        self._backdrop, self._box = backdrop, box
        self._xlim, self._ylim = tuple(xlim), tuple(ylim)
        self.runners, self.lead_text = runners, lead_text
        self._bursts, self._banner, self._finale = [], None, None

    def place(self, position: float) -> None:
        self.position = self.target = float(position)
        self._front = leader(self.runners, self.position)

    def glide(self, target: float, seconds: float, *, celebrate: bool = True) -> None:
        self.target, self.celebrate, self._finale = float(target), celebrate, None
        self._rate = (self.target - self.position) / max(.01, seconds)
        self._run()

    def finish(self, backdrop: QPixmap, title: str, detail: str, colour: str) -> None:
        """Confetti over the settled chart."""
        self._backdrop, self._finale = backdrop, 0.
        self._bursts = []
        self._banner = [title, detail, colour, 0.]
        self._run()

    def stop(self) -> None:
        self._bursts, self._banner, self._finale = [], None, None
        super().stop()

    def advance(self, seconds: float) -> None:
        self._time += seconds
        for burst in self._bursts:
            burst[3] += seconds
        self._bursts = [b for b in self._bursts if b[3] < .8]
        if self._banner is not None:
            self._banner[3] += seconds
            if self._banner[3] > (self.FINALE if self._finale is not None else 1.5):
                self._banner = None
        if self._finale is not None:
            self._finale += seconds
            if self._finale >= self.FINALE:
                self.stop()
                return
        elif self.position < self.target:
            before = self.position
            self.position = min(self.target, self.position + self._rate * seconds)
            if self.celebrate:
                self._mark(before)
            if self.position >= self.target:
                self.arrived.emit()
        self._spread(seconds)
        self.update()

    def _spread(self, seconds: float) -> None:
        """Ease neighbouring heads apart; a hairline still marks the true value."""
        shown = [r for r in self.runners if r.at(self.position) is not None]
        shown.sort(key=lambda r: self.point(*r.at(self.position)).y() - r.lift)
        wanted = [0.] * len(shown)
        for _ in range(4):
            for i in range(len(shown) - 1):
                above, below = (self.point(*r.at(self.position)).y() - r.lift - w
                                for r, w in zip(shown[i:i + 2], wanted[i:i + 2]))
                need = shown[i].sprite.height() / shown[i].sprite.devicePixelRatio() * .8 - (below - above)
                if need > 0:
                    wanted[i] += need / 2
                    wanted[i + 1] -= need / 2
        for runner, target in zip(shown, wanted):
            runner.dodge += (target - runner.dodge) * min(1., seconds * 9)

    def _mark(self, before: float) -> None:
        for runner in self.runners:
            old, new = runner.passed(before), runner.passed(self.position)
            if new > old:
                x, y = runner.samples[new]
                best = old < runner.peak <= new
                self._bursts.append([x, y, runner.colour, 0., 2. if best else .5])
        front = leader(self.runners, self.position)
        if front is not None and front != self._front:
            if self._front is not None:
                runner = self.runners[front]
                x, y = runner.at(self.position)
                self._bursts.append([x, y, runner.colour, 0., 2.4])
                # Early in a season the lead can flip daily; let one be read.
                if self._banner is None or self._banner[3] > .9:
                    self._banner = [self.lead_text, runner.name, runner.colour, 0.]
            self._front = front

    # ── Painting ────────────────────────────────────────────────────────────
    def point(self, x: float, y: float) -> QPointF:
        (x0, x1), (y0, y1) = self._xlim, self._ylim
        y = max(y0, min(y1, y))
        return QPointF(self._box.left() + (x - x0) / (x1 - x0) * self._box.width(),
                       self._box.bottom() - (y - y0) / (y1 - y0) * self._box.height())

    def _trail(self, painter: QPainter, runner: Runner) -> None:
        last = runner.passed(self.position)
        points = [self.point(*s) for s in runner.samples[:last + 1]] + [self.point(*runner.at(self.position))]
        line = QPolygonF(points)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        joined = Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin
        painter.setPen(QPen(_tint(runner.colour, .16), 8, *joined))
        painter.drawPolyline(line)
        painter.setPen(QPen(QColor(runner.colour), 2.4, *joined))
        painter.drawPolyline(line)
        # The hot end of the line: brighter and wider toward the head.
        reach, left = 120., 120.
        for a, b in zip(reversed(points[:-1]), reversed(points[1:])):
            length = hypot(b.x() - a.x(), b.y() - a.y())
            pieces = max(1, round(min(length, left) / 9))
            for i in range(pieces):
                done = min(length, left) * i / pieces
                end = min(length, left) * (i + 1) / pieces
                heat = (left - done) / reach
                painter.setPen(QPen(_tint(QColor(runner.colour).lighter(135), .75 * heat), 2.4 + 7 * heat, *joined))
                painter.drawLine(b + (a - b) * (done / (length or 1)), b + (a - b) * (end / (length or 1)))
            left -= length
            if left <= 0:
                break

    def _head(self, painter: QPainter, runner: Runner) -> None:
        spot = self.point(*runner.at(self.position))
        lift = runner.lift + runner.dodge
        place = spot - QPointF(0, lift)
        ratio = runner.sprite.devicePixelRatio()
        size = QPointF(runner.sprite.width() / ratio / 2, runner.sprite.height() / ratio / 2)
        colour = QColor(runner.colour)
        if abs(lift) > 1:
            painter.setPen(QPen(_tint(colour, .7), 1.2))
            painter.drawLine(spot, place)
        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(7):                  # Dust thrown back from the runner.
            phase = (self._time * 1.7 + i / 7) % 1
            painter.setBrush(_tint(colour.lighter(140), .7 * (1 - phase)))
            painter.drawEllipse(place + QPointF(-size.x() * .5 - 46 * phase, size.y() * .45 + 9 * sin(i * 2.4) - 12 * phase),
                                2.6 * (1 - phase) + .6, 2.6 * (1 - phase) + .6)
        for i in (3, 2, 1):                 # Shutter blur along the path just run.
            before = runner.at(max(runner.samples[0][0], self.position - self._rate * .035 * i))
            painter.setOpacity(.2 / i + .04)
            painter.drawPixmap(self.point(*before) - QPointF(0, lift) - size, runner.sprite)
        painter.setOpacity(1.)
        painter.drawPixmap(place + QPointF(0, 1.6 * sin(self._time * 14 + place.y() * .01)) - size, runner.sprite)
        text = f"{runner.label}  {runner.texts[runner.passed(self.position)]}"
        font = QFont(self.font())
        font.setBold(True)
        painter.setFont(font)
        wide, high = painter.fontMetrics().horizontalAdvance(text) + 16, painter.fontMetrics().height() + 6
        left = place.x() - size.x() - wide - 4
        chip = QRectF(left if left > self._box.left() else place.x() + size.x() + 4, place.y() - high / 2, wide, high)
        painter.setPen(QPen(colour, 1.4))
        painter.setBrush(_tint("#0A1422", .88))
        painter.drawRoundedRect(chip, high / 2, high / 2)
        painter.setPen(_INK)
        painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, text)

    def _burst(self, painter: QPainter, x, y, colour, age, size) -> None:
        spot, life = self.point(x, y), age / .8
        spread = _out(life)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(_tint(colour, .8 * (1 - life)), 3 * (1 - life) + .5))
        painter.drawEllipse(spot, 10 + 34 * size * spread, 10 + 34 * size * spread)
        if size < 1:
            return
        for i in range(18):
            angle = i * 2 * pi / 18 + (i % 3) * .12
            far = (26 + 30 * (i * 7 % 5) / 4) * size * spread
            way = QPointF(cos(angle), sin(angle))
            tint = "#FFD166" if i % 2 else colour
            painter.setPen(QPen(_tint(tint, 1 - life), 2.6 * (1 - life) + .6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(spot + way * far, spot + way * (far + 12 * (1 - life)))

    def _draw_banner(self, painter: QPainter) -> None:
        title, detail, colour, age = self._banner
        total = self.FINALE if self._finale is not None else 1.5
        entry, leaving = _out(age / .26), _out((age - total + .22) / .22)
        big, small = QFont(self.font()), QFont(self.font())
        big.setBold(True)
        big.setPointSizeF(big.pointSizeF() * (2.1 if self._finale is not None else 1.7))
        small.setBold(True)
        small.setPointSizeF(small.pointSizeF() * 1.05)
        top, low = QFontMetricsF(small), QFontMetricsF(big)
        detail = low.elidedText(detail, Qt.TextElideMode.ElideRight, self.width() * .7)
        width = max(top.horizontalAdvance(title), low.horizontalAdvance(detail)) + 70
        height = top.height() + low.height() + 18
        centre = self._box.center().x() - (1 - entry) * self.width() * .8 + leaving * self.width() * .9
        box = QRectF(centre - width / 2, self._box.top() + 14, width, height)

        def slab(area: QRectF, shade):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(shade)
            painter.drawPolygon(QPolygonF([area.topLeft() + QPointF(14, 0), area.topRight() + QPointF(14, 0),
                                           area.bottomRight() - QPointF(14, 0), area.bottomLeft() - QPointF(14, 0)]))
        speed = max((1 - entry), leaving)
        for i in range(4, 0, -1):
            if speed > .02:
                slab(box.translated((-1 if entry < 1 else 1) * -26. * i * speed, 0), _tint(colour, .16))
        painter.setOpacity(1 - leaving)
        slab(box, _tint("#0A1422", .94))
        painter.setFont(small)
        painter.setPen(QColor(colour).lighter(125))
        painter.drawText(box.adjusted(0, 7, 0, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter, title)
        painter.setFont(big)
        painter.setPen(_INK)
        painter.drawText(box.adjusted(0, 0, 0, -7), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter, detail)
        painter.setOpacity(1.)

    def _confetti(self, painter: QPainter) -> None:
        age, colours = self._finale, [self._banner[2] if self._banner else "#FFD166", "#FFD166", "#F8FAFC"]
        fade = min(1., (self.FINALE - age) / .6)
        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(110):
            side = -1 if i % 2 else 1        # Two cannons, one at each lower corner.
            speed, angle = 520 + (i * 97) % 420, .95 + (i * 61 % 50) / 100
            t = max(0., age - (i * 37 % 30) / 100)
            slowed = (1 - 2.718 ** (-1.5 * t)) / 1.5
            x = (0 if side > 0 else self.width()) + side * cos(angle) * speed * slowed * self.width() / 900
            y = self.height() - sin(angle) * speed * slowed * self.height() / 520 + 95 * t * t
            if t <= 0 or y > self.height():
                continue
            painter.save()
            painter.translate(x, y)
            painter.rotate(i * 40 + t * (180 + i * 53 % 240))
            painter.setBrush(_tint(colours[i % 3], fade))
            painter.drawRect(QRectF(-4, -2.5 * abs(cos(t * 7 + i)) - .5, 8, 5 * abs(cos(t * 7 + i)) + 1))
            painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(0, 0, self._backdrop)
        if self._finale is None:
            painter.save()
            painter.setClipRect(self._box)
            x = self.point(self.position, self._ylim[0]).x()
            painter.setPen(QPen(QColor(148, 163, 184, 90), 1))
            painter.drawLine(QPointF(x, self._box.top()), QPointF(x, self._box.bottom()))
            started = [r for r in self.runners if r.at(self.position) is not None]
            for runner in started:
                self._trail(painter, runner)
            painter.restore()
            for burst in self._bursts:
                self._burst(painter, *burst)
            for runner in started:
                self._head(painter, runner)
        else:
            self._confetti(painter)
        if self._banner is not None:
            self._draw_banner(painter)


@dataclass(slots=True)
class Entrant:
    label: str
    name: str
    role: str
    colour: str
    sprite: QPixmap


class RaceIntro(_Clocked):
    """Line-up, VS, curtain. Any click or key ends it and still does its job."""
    SLAM, GAP, HOLD, OPEN = .3, .14, 1.05, .52

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("_motion_race_intro")
        self.entrants: list[Entrant] = []
        self.title = self.subtitle = ""
        self.elapsed = 0.
        self.brief = False
        self._panels: list[QPixmap] = []
        self._stage: QPixmap | None = None
        self._final: QPixmap | None = None
        self._page: QPixmap | None = None
        self._lineup = QPixmap()
        self._absent = False

    @property
    def impact(self) -> float:
        """The moment the last panel lands."""
        return 0. if self.brief else self.SLAM + self.GAP * max(0, len(self.entrants) - 1)

    @property
    def opening(self) -> float:
        return .3 if self.brief else self.impact + self.HOLD

    @property
    def duration(self) -> float:
        return self.opening + self.OPEN

    def play(self, title: str, subtitle: str, entrants: list[Entrant], *, brief: bool = False) -> None:
        if reduced_motion() or not self.parentWidget().isVisible():
            return
        self.title, self.subtitle, self.entrants, self.brief = title, subtitle, entrants, brief
        self.elapsed = 0.
        self._forget()
        # Opaque throughout, so Qt never repaints the busy page beneath.
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        QApplication.instance().installEventFilter(self)
        self._run()

    def _forget(self) -> None:
        self._panels, self._stage, self._final, self._page = [], None, None, None

    def stop(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        super().stop()
        self._forget()

    def hideEvent(self, event):
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        super().hideEvent(event)

    def refit(self) -> None:
        if not self.isHidden():
            self.setGeometry(self.parentWidget().rect())
            self._forget()

    def eventFilter(self, _watched, event):
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Wheel) and self.running:
            self.stop()
        return False                        # Never swallow the input itself.

    def advance(self, seconds: float) -> None:
        self.elapsed += seconds
        if self.elapsed >= self.duration:
            self.stop()
            return
        if self._page is None and self._stage is not None and self.elapsed >= self.opening - .25:
            self._photograph()
        self.update()

    def _photograph(self) -> None:
        """Prepare the curtain while the picture stands still, not as it parts."""
        self._absent = True
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self._page = self.parentWidget().grab()
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._absent = False
        self._final = self._picture(lambda p: self._scene(p, self.opening), _NIGHT)

    # ── Pictures prepared once ──────────────────────────────────────────────
    def _paint_lineup(self, painter: QPainter) -> None:
        for panel in self._panels:
            painter.drawPixmap(0, 0, panel)

    def _picture(self, paint, ground=Qt.GlobalColor.transparent) -> QPixmap:
        ratio = self.devicePixelRatioF()
        picture = QPixmap(max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio)))
        picture.setDevicePixelRatio(ratio)
        picture.fill(ground)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        paint(painter)
        painter.end()
        return picture

    def _fit(self, text: str, pixels: float, width: float) -> QFont:
        font = QFont(self.font())
        font.setWeight(QFont.Weight.Black)
        font.setPixelSize(max(9, round(pixels)))
        need = QFontMetricsF(font).horizontalAdvance(text)
        if need > width:
            font.setPixelSize(max(9, int(pixels * width / need)))
        return font

    def _paint_stage(self, painter: QPainter) -> None:
        w, h = self.width(), self.height()
        night = QLinearGradient(0, 0, 0, h)
        night.setColorAt(0, _NIGHT)
        night.setColorAt(1, QColor("#14273F"))
        painter.fillRect(self.rect(), night)
        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(220):                # Stand lights, not attendance data.
            painter.setBrush(QColor(200, 220, 255, 14 + i * 53 % 38))
            painter.drawEllipse(QPointF(i * 137.508 % w, h * .56 + i * 61.8 % (h * .4)), 1.3, 1.3)

    def _shape(self, index: int) -> QPolygonF:
        n, w, h = max(1, len(self.entrants)), self.width(), self.height()
        slant = h * .16
        left = -slant if index == 0 else w * index / n
        right = w + slant if index == n - 1 else w * (index + 1) / n
        return QPolygonF([QPointF(left + slant / 2, 0), QPointF(right + slant / 2, 0),
                          QPointF(right - slant / 2, h), QPointF(left - slant / 2, h)])

    def _paint_panel(self, painter: QPainter, index: int) -> None:
        entrant, n, w, h = self.entrants[index], len(self.entrants), self.width(), self.height()
        shape = QPainterPath()
        shape.addPolygon(self._shape(index))
        shape.closeSubpath()
        painter.setClipPath(shape)
        column = QRectF(w * index / n, 0, w / n, h)
        base = QColor(entrant.colour)
        painter.fillPath(shape, base.darker(290))
        painter.setPen(base.darker(225))
        painter.setFont(self._fit(entrant.label, h * .8, column.width()))
        painter.drawText(column.adjusted(0, -h * .12, 0, 0), Qt.AlignmentFlag.AlignCenter, entrant.label)
        middle, size = QPointF(column.center().x(), h * .37), min(h * .3, column.width() * .5)
        if not entrant.sprite.isNull():
            across = size * entrant.sprite.width() / max(1, entrant.sprite.height())
            painter.drawPixmap(QRectF(middle.x() - across / 2, middle.y() - size / 2, across, size),
                               entrant.sprite, QRectF(entrant.sprite.rect()))
        room = column.width() - max(40., h * .16)
        painter.setPen(_INK)
        painter.setFont(self._fit(entrant.name, h * .085, room))
        painter.drawText(QRectF(column.left(), h * .56, column.width(), h * .12), Qt.AlignmentFlag.AlignCenter, entrant.name)
        painter.setPen(base.lighter(150))
        painter.setFont(self._fit(entrant.role, h * .036, room))
        painter.drawText(QRectF(column.left(), h * .67, column.width(), h * .06), Qt.AlignmentFlag.AlignCenter, entrant.role)

    # ── Frames ──────────────────────────────────────────────────────────────
    def _scene(self, painter: QPainter, t: float) -> None:
        w, h, n = self.width(), self.height(), len(self.entrants)
        after = t - self.impact
        if n > 1 and after >= 0:
            shake = max(0., 1 - after / .3) if not self.brief else 0.
            painter.drawPixmap(QPointF(7 * shake * sin(after * 75), 4 * shake * cos(after * 62)), self._lineup)
            self._versus(painter, after if not self.brief else 9.)
            self._plate(painter, 1. if self.brief else _out((after - .16) / .34))
            return
        painter.drawPixmap(0, 0, self._stage)
        painter.setPen(Qt.PenStyle.NoPen)
        for i, x in enumerate((.1, .37, .63, .9)):      # Towers come on one by one.
            on = _out((t - i * .06) / .35)
            glow = QRadialGradient(QPointF(w * x, h * .06), h * .34)
            glow.setColorAt(0, QColor(214, 232, 255, round(150 * on)))
            glow.setColorAt(.15, QColor(170, 205, 255, round(50 * on)))
            glow.setColorAt(1, QColor(120, 170, 255, 0))
            painter.setBrush(glow)
            painter.drawEllipse(QPointF(w * x, h * .06), h * .34, h * .34)
        for i in range(n):
            p = 1. if self.brief else (t - i * self.GAP) / self.SLAM
            if p <= 0:
                continue
            way = QPointF(0, -h) if 0 < i < n - 1 else QPointF(w * .8 * (-1 if i == 0 else 1), 0)
            away = 1 - _out(p)
            if p < 1:                       # Integrated shutter behind the slab.
                for ghost in range(6, 0, -1):
                    late = 1 - _out(p - ghost * .045)
                    painter.setBrush(_tint(QColor(self.entrants[i].colour).darker(160), .13))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawPolygon(self._shape(i).translated(way * late))
            painter.drawPixmap(way * away, self._panels[i])
        if n < 2:
            self._plate(painter, 1. if self.brief else _out((t - .1) / .4))

    def _plate(self, painter: QPainter, arrive: float) -> None:
        w, h = self.width(), self.height()
        if arrive > 0:
            plate = QRectF(w * .5 - w * .42 + (1 - arrive) * w, h * .78, w * .84, h * .15)
            slant = h * .03
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_tint("#050A14", .9))
            painter.drawPolygon(QPolygonF([plate.topLeft() + QPointF(slant, 0), plate.topRight() + QPointF(slant, 0),
                                           plate.bottomRight() - QPointF(slant, 0), plate.bottomLeft() - QPointF(slant, 0)]))
            painter.fillRect(QRectF(plate.left() + slant, plate.top(), plate.width() * arrive, 3), QColor("#FFD166"))
            painter.setPen(_INK)
            painter.setFont(self._fit(self.title, h * .07, plate.width() * .86))
            painter.drawText(QRectF(plate.left(), plate.top() + h * .008, plate.width(), h * .09), Qt.AlignmentFlag.AlignCenter, self.title)
            painter.setPen(QColor("#FFD166"))
            painter.setFont(self._fit(self.subtitle, h * .032, plate.width() * .86))
            painter.drawText(QRectF(plate.left(), plate.top() + h * .092, plate.width(), h * .045), Qt.AlignmentFlag.AlignCenter, self.subtitle)

    def _versus(self, painter: QPainter, after: float) -> None:
        w, h, n = self.width(), self.height(), len(self.entrants)
        size = h * (.17 if n == 2 else .11)
        for i in range(1, n):
            seam = QPointF(w * i / n + h * .16 * (.5 - .37), h * .37)
            wave = after / .5
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if wave < 1:                    # Shock ring and sparks from the hit.
                painter.setPen(QPen(_tint("#FFD166", .9 * (1 - wave)), 10 * (1 - wave) + 1))
                painter.drawEllipse(seam, size * (.6 + 3.2 * _out(wave)), size * (.6 + 3.2 * _out(wave)))
                for k in range(26):
                    angle, reach = k * 2 * pi / 26 + k % 3 * .1, size * (1 + (k * 7 % 5) * .55) * (.5 + 1.9 * _out(wave))
                    way = QPointF(cos(angle), sin(angle))
                    painter.setPen(QPen(_tint("#FFF3D0" if k % 2 else "#FFB347", 1 - wave), 4 * (1 - wave) + 1,
                                        Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    painter.drawLine(seam + way * reach, seam + way * (reach + size * .45 * (1 - wave)))
            font = self._fit("VS", size, w)
            font.setItalic(True)
            path = QPainterPath()
            path.addText(0, 0, font, "VS")
            path.translate(-path.boundingRect().center())
            for ghost in ((3, 2, 1, 0) if after < .2 else (0,)):
                p = _out((after - ghost * .025) / .2)
                painter.save()
                painter.translate(seam)
                painter.scale(1 + 2.4 * (1 - p), 1 + 2.4 * (1 - p))
                painter.setOpacity(p * (.22 if ghost else 1))
                painter.setPen(QPen(QColor("#050A14"), size * .13, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                painter.setBrush(QColor("#FFD166"))
                painter.drawPath(path)
                painter.fillPath(path, QColor("#FFD166"))
                painter.restore()

    def paintEvent(self, event):
        if self._absent:
            return
        if self._stage is None:
            self._stage = self._picture(self._paint_stage)
            self._panels = [self._picture(lambda p, i=i: self._paint_panel(p, i)) for i in range(len(self.entrants))]
            self._lineup = self._picture(self._paint_lineup, _NIGHT)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        t = self.elapsed
        if t < self.opening:
            self._scene(painter, t)
            return
        # The whole picture parts along the seam and lets the chart through.
        if self._page is None:
            self._photograph()
        painter.drawPixmap(0, 0, self._page)
        p = min(1., (t - self.opening) / self.OPEN)
        eased = p * p * (3 - 2 * p)
        w, h = self.width(), self.height()
        slant = h * .16
        for side in (-1, 1):
            shift = side * eased * (w / 2 + slant)
            edge = [QPointF(w / 2 + slant / 2, 0), QPointF(w / 2 - slant / 2, h)]
            half = QPainterPath()
            half.addPolygon(QPolygonF([*edge, QPointF(w if side > 0 else 0, h), QPointF(w if side > 0 else 0, 0)]))
            half.closeSubpath()
            painter.save()
            painter.translate(shift, 0)
            # A textured fill is far cheaper than clipping to a slanted path.
            paper = QBrush(self._final)
            paper.setTransform(QTransform.fromScale(1 / self._final.devicePixelRatio(), 1 / self._final.devicePixelRatio()))
            painter.fillPath(half, paper)
            painter.restore()
