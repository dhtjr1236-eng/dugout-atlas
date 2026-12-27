"""The ballpark: real pitch flight from behind the plate, then the batted ball.

The stage owns a small virtual clock made of segments. ``advance`` moves it, a
timer only feeds real time in, and every segment can be skipped, so tests and
reduced motion use exactly the same path as playback.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import cos, hypot, pi, sin

from PyQt6.QtCore import QElapsedTimer, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                         QPolygonF, QRadialGradient)
from PyQt6.QtWidgets import QSizePolicy, QWidget

from config import i18n
from config.i18n import tr
from config.theme_tokens import game_colors
from services.game_replay import PLATE_Y, Pitch, ReplayPlay
from ui.motion import reduced_motion, smear

SPEEDS = (.25, .5, 1.)
CALLS = {"ball": "Ball", "called": "Called strike", "swinging": "Swinging strike", "foul": "Foul",
         "play": "In play", "hit_batter": "Hit by pitch", "other": "This pitch"}
_SWUNG = {"swinging", "foul", "play"}
_READY, _HOLD, _PAN, _BANNER = .42, .62, .3, 1.7
# The scene is a night broadcast in both themes; marks keep one tested contrast.
_INK = QColor("#F8FAFC")
_BASES = ((0., 0.), (63.6, 63.6), (0., 127.3), (-63.6, 63.6))


@dataclass(frozen=True, slots=True)
class Segment:
    kind: str           # ready / pitch / hold / pan / hit / banner
    duration: float
    pitch: int = -1


# Kept apart from the shared catalog, which would also rename provider tables.
_PITCH_NAMES = {
    "FF": ("포심", "フォーシーム"), "FA": ("속구", "速球"), "FT": ("투심", "ツーシーム"), "SI": ("싱커", "シンカー"),
    "FC": ("커터", "カットボール"), "SL": ("슬라이더", "スライダー"), "ST": ("스위퍼", "スイーパー"),
    "CU": ("커브", "カーブ"), "KC": ("너클 커브", "ナックルカーブ"), "CS": ("슬로 커브", "スローカーブ"),
    "SV": ("슬러브", "スラーブ"), "CH": ("체인지업", "チェンジアップ"), "FS": ("스플리터", "スプリット"),
    "FO": ("포크볼", "フォーク"), "SC": ("스크루볼", "スクリューボール"), "KN": ("너클볼", "ナックルボール"),
    "EP": ("이퓨스", "イーファス"),
}


def pitch_name(pitch: Pitch) -> str:
    names = _PITCH_NAMES.get(pitch.code)
    if names and i18n._language in ("ko", "ja"):
        return names[i18n._language == "ja"]
    return pitch.name or tr("This pitch")


def pitch_title(pitch: Pitch) -> str:
    speed = f"{pitch.speed:.1f} mph" if pitch.speed is not None else ""
    return "  ".join(filter(None, (speed, pitch_name(pitch))))


def fence(angle: float) -> float:
    """A generic park, 330 ft down the lines and 400 ft to centre."""
    return 330 + 70 * cos(2 * angle)


class ReplayStage(QWidget):
    pitch_changed = pyqtSignal(int)      # Index within the plate appearance.
    play_finished = pyqtSignal()
    playing_changed = pyqtSignal(bool)
    seek_requested = pyqtSignal(int)     # -1 / +1 from the keyboard.

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(300, 270)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.play: ReplayPlay | None = None
        self.teams = ("", "")
        self.speed = .5
        self.segments: list[Segment] = []
        self.position = 0           # Current segment.
        self.elapsed = 0.           # Seconds inside it.
        self.shown = 0              # Pitches already at the plate.
        self._background: QPixmap | None = None
        self._field: QPixmap | None = None
        self._pan: tuple[QPixmap, ...] = ()
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def sizeHint(self) -> QSize:
        return QSize(480, 300)

    # ── Transport ───────────────────────────────────────────────────────────
    @property
    def playing(self) -> bool:
        return self._timer.isActive()

    @property
    def finished(self) -> bool:
        return self.position >= len(self.segments)

    @property
    def segment(self) -> Segment | None:
        return None if self.finished else self.segments[self.position]

    def set_play(self, play: ReplayPlay | None, teams=("", ""), *, start: bool = False) -> None:
        self._stop()
        self.play, self.teams = play, teams
        self.segments = self._script(play)
        self.position, self.elapsed, self.shown = 0, 0., 0
        self._pan = ()
        self._describe()
        self.update()
        if start:
            self.start()

    @staticmethod
    def _script(play: ReplayPlay | None) -> list[Segment]:
        if play is None:
            return []
        rows: list[Segment] = []
        for index, pitch in enumerate(play.pitches):
            rows.append(Segment("ready", _READY, index))
            if pitch.flight is not None:
                rows.append(Segment("pitch", pitch.flight.duration, index))
            rows.append(Segment("hold", _HOLD, index))
        if play.hit is not None:
            rows.append(Segment("pan", _PAN))
            rows.append(Segment("hit", play.hit.hang_time))
        rows.append(Segment("banner", _BANNER))
        return rows

    def start(self) -> None:
        if self.play is None:
            return
        if self.finished:
            self.position, self.elapsed, self.shown = 0, 0., 0
        if reduced_motion():
            # The complete plate appearance at once: same facts, no flight.
            self.finish()
            return
        if not self._timer.isActive():
            self._clock.start()
            self._timer.start()
            self.playing_changed.emit(True)

    def pause(self) -> None:
        self._stop()

    def toggle(self) -> None:
        self.pause() if self.playing else self.start()

    def _stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self.playing_changed.emit(False)

    def set_speed(self, speed: float) -> None:
        self.speed = speed if speed in SPEEDS else .5

    def show_pitch(self, index: int) -> None:
        """Replay one pitch of this plate appearance, then carry on from it."""
        if self.play is None or not 0 <= index < len(self.play.pitches):
            return
        self.position = next(i for i, s in enumerate(self.segments) if s.pitch == index)
        self.elapsed, self.shown = 0., index
        self._pan = ()
        if reduced_motion():
            self._stop()
            self.shown = index + 1
            self.position = next(i for i, s in enumerate(self.segments) if s.pitch == index and s.kind == "hold")
            self.pitch_changed.emit(index)
            self.update()
            return
        self.pitch_changed.emit(index)
        self.start()

    def finish(self) -> None:
        """Jump to the end of the play with every mark and the result visible."""
        if self.play is None:
            return
        self.position, self.elapsed = len(self.segments), 0.
        self.shown = len(self.play.pitches)
        self._stop()
        self.update()
        self.play_finished.emit()

    def _tick(self) -> None:
        # A stall (window drag, heavy page) must not swallow a whole pitch.
        self.advance(min(.05, self._clock.restart() / 1000))

    def advance(self, seconds: float) -> None:
        segment = self.segment
        if segment is None:
            return
        # Only the ball is slowed; waiting between pitches keeps a brisk pace.
        rate = self.speed if segment.kind == "pitch" else max(.75, self.speed * 1.5) if segment.kind == "hit" else 1.
        self.elapsed += seconds * rate
        if self.elapsed >= segment.duration:
            self.elapsed = 0.
            self.position += 1
            if segment.kind == "pan":
                self._pan = ()
            following = self.segment
            if following is None:
                self._stop()
                self.play_finished.emit()
            elif following.kind == "ready":
                self.pitch_changed.emit(following.pitch)
            elif following.kind == "hold":
                self.shown = following.pitch + 1
        self.update()

    def hideEvent(self, event):
        self._stop()
        super().hideEvent(event)

    def resizeEvent(self, event):
        self._background = self._field = None
        self._pan = ()
        super().resizeEvent(event)

    def refresh_theme_style(self):
        self._describe()
        self.update()

    refresh_presentation = refresh_theme_style

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            self.toggle()
        elif event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.seek_requested.emit(-1 if event.key() == Qt.Key.Key_Left else 1)
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.play is not None:
            self.toggle()

    def _describe(self):
        play = self.play
        self.setAccessibleName(tr("Ballpark replay"))
        self.setAccessibleDescription("" if play is None else ". ".join(
            [play.description] + [f"{p.number}: {pitch_title(p)}, {tr(CALLS[p.call])}" for p in play.pitches]))

    # ── Geometry ────────────────────────────────────────────────────────────
    def _focal(self) -> float:
        return 1.96 * min(self.height(), self.width() * .78)

    def project(self, x: float, y: float, z: float) -> tuple[QPointF, float]:
        """Catcher's camera: 9 ft behind the plate, 2.9 ft high. Returns pixels per foot too."""
        scale = self._focal() / max(1., y + 9)
        return QPointF(self.width() / 2 + x * scale, self.height() * .4 + (2.9 - z) * scale), scale

    def _field_scale(self) -> float:
        return min(self.width() / 610, (self.height() - 64) / 400)

    def field_point(self, x: float, y: float, z: float = 0.) -> QPointF:
        s = self._field_scale()
        return QPointF(self.width() / 2 + x * s, self.height() - 34 - y * s * .84 - z * s * .8)

    def _pixmap(self, painter_function) -> QPixmap:
        ratio = self.devicePixelRatioF()
        picture = QPixmap(round(self.width() * ratio), round(self.height() * ratio))
        picture.setDevicePixelRatio(ratio)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter_function(painter)
        painter.end()
        return picture

    # ── Static scenery, drawn once per size ─────────────────────────────────
    def _paint_plate_view(self, painter: QPainter) -> None:
        w, h = self.width(), self.height()
        horizon = h * .4
        sky = QLinearGradient(0, 0, 0, horizon)
        sky.setColorAt(0, QColor("#060B18"))
        sky.setColorAt(1, QColor("#18304F"))
        painter.fillRect(QRectF(0, 0, w, horizon + 1), sky)
        painter.setPen(Qt.PenStyle.NoPen)
        for x in (.12, .31, .69, .88):      # Light towers.
            glow = QRadialGradient(QPointF(w * x, h * .07), h * .2)
            glow.setColorAt(0, QColor(214, 232, 255, 120))
            glow.setColorAt(.12, QColor(170, 205, 255, 44))
            glow.setColorAt(1, QColor(120, 170, 255, 0))
            painter.setBrush(glow)
            painter.drawEllipse(QPointF(w * x, h * .07), h * .2, h * .2)
        stand = QLinearGradient(0, horizon - h * .15, 0, horizon)
        stand.setColorAt(0, QColor("#0C1729"))
        stand.setColorAt(1, QColor("#1B2C45"))
        deck = QPainterPath()
        deck.moveTo(0, horizon - h * .17)
        deck.quadTo(w / 2, horizon - h * .085, w, horizon - h * .17)
        deck.lineTo(w, horizon)
        deck.lineTo(0, horizon)
        painter.fillPath(deck, stand)
        # A fixed pseudo-random crowd: lights, never people or attendance data.
        painter.save()
        painter.setClipPath(deck)
        for i in range(260):
            painter.setBrush(QColor(200, 220, 255, 16 + (i * 53) % 42))
            painter.drawEllipse(QPointF((i * 137.508) % w, horizon - h * .155 + (i * 61.8) % (h * .13)), 1.1, 1.1)
        painter.restore()
        wall_top = self.project(0, 360, 10)[0].y()
        painter.fillRect(QRectF(0, wall_top, w, horizon - wall_top + h * .012), QColor("#123A31"))
        painter.fillRect(QRectF(0, wall_top, w, 1.6), QColor("#E5B73B"))

        grass = QLinearGradient(0, horizon, 0, h)
        grass.setColorAt(0, QColor("#1C5A3B"))
        grass.setColorAt(1, QColor("#17492F"))
        painter.fillRect(QRectF(0, horizon + h * .008, w, h), grass)
        painter.setBrush(QColor(255, 255, 255, 10))
        for y in range(160, 340, 60):       # Mown bands, flattened by distance.
            top, bottom = (self.project(0, edge, 0)[0].y() for edge in (y + 30, y))
            painter.drawRect(QRectF(0, top, w, bottom - top))
        dirt = QColor("#7A5236")

        def ground(points, colour):
            painter.setBrush(colour)
            painter.drawPolygon(QPolygonF([self.project(x, max(-7., y), 0)[0] for x, y in points]))

        ground([(95 * sin(a), 60 + 95 * cos(a)) for a in (i * pi / 24 for i in range(-14, 15))], dirt)
        ground([(0, 14), (58, 63), (0, 118), (-58, 63)], QColor("#1D5C3D"))
        ground([(9 * cos(a), 60.5 + 9 * sin(a)) for a in (i * pi / 18 for i in range(36))], QColor("#85593A"))
        ground([(13 * cos(a), 1 + 13 * sin(a)) for a in (i * pi / 24 for i in range(48))], dirt)
        chalk = QColor(248, 250, 252, 205)
        for side in (-1, 1):                # Foul lines and batter's boxes.
            ground([(side * 1.3, 1.6), (side * 1.55, 1.4), (side * 236, 233), (side * 232, 233)], chalk)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(248, 250, 252, 120), 2))
            painter.drawPolygon(QPolygonF([self.project(side * x, y, 0)[0]
                                           for x, y in ((1.2, -1.7), (5.2, -1.7), (5.2, 4.3), (1.2, 4.3))]))
            painter.setPen(Qt.PenStyle.NoPen)
        ground([(-.708, 1.417), (.708, 1.417), (.708, .708), (0, 0), (-.708, .708)], QColor("#F1F5F9"))
        rubber = [(-1, 60.4), (1, 60.4), (1, 61), (-1, 61)]
        ground(rubber, QColor("#F1F5F9"))
        shade = QLinearGradient(0, h * .72, 0, h)
        shade.setColorAt(0, QColor(3, 8, 16, 0))
        shade.setColorAt(1, QColor(3, 8, 16, 120))
        painter.fillRect(QRectF(0, h * .72, w, h * .28), shade)

    def _paint_field(self, painter: QPainter) -> None:
        w, h = self.width(), self.height()
        painter.fillRect(QRectF(0, 0, w, h), QColor("#0A1422"))
        painter.setPen(Qt.PenStyle.NoPen)
        angles = [i * pi / 96 for i in range(-24, 25)]

        def region(radius, colour, inner=0.):
            outer = [self.field_point(radius(a) * sin(a), radius(a) * cos(a)) for a in angles]
            back = [self.field_point(inner * sin(a), inner * cos(a)) for a in reversed(angles)] if inner else [self.field_point(0, 0)]
            painter.setBrush(QColor(colour))
            painter.drawPolygon(QPolygonF(outer + back))

        region(lambda a: fence(a) + 26, "#142338")
        region(lambda a: fence(a) + 3, "#E5B73B")
        region(fence, "#7A5236")
        region(lambda a: fence(a) - 14, "#1C5A3B")
        for r in range(150, 390, 48):
            region(lambda a, r=r: min(r + 24, fence(a) - 14), "#206443", r)
        painter.setBrush(QColor("#7A5236"))
        painter.drawPolygon(QPolygonF([self.field_point(0, -8)] + [
            self.field_point(95 * sin(a), 60.5 + 95 * cos(a)) for a in (i * pi / 24 for i in range(-15, 16))]))
        painter.setBrush(QColor("#1D5C3D"))
        painter.drawPolygon(QPolygonF([self.field_point(*p) for p in ((0, 13), (54, 63.6), (0, 116), (-54, 63.6))]))
        painter.setBrush(QColor("#85593A"))
        painter.drawEllipse(self.field_point(0, 60.5), 9 * self._field_scale(), 7.6 * self._field_scale())
        painter.setPen(QPen(QColor(248, 250, 252, 190), 1.6))
        for side in (-1, 1):
            painter.drawLine(self.field_point(0, 0), self.field_point(side * 233.3, 233.3))
        font = QFont(self.font())
        font.setPointSizeF(max(7., font.pointSizeF() * .82))
        painter.setFont(font)
        painter.setPen(QColor(203, 213, 225, 190))
        for a in (-pi / 4, 0, pi / 4):
            spot = self.field_point((fence(a) + 13) * sin(a), (fence(a) + 13) * cos(a))
            painter.drawText(QRectF(spot.x() - 40, spot.y() - 9, 80, 18), Qt.AlignmentFlag.AlignCenter,
                             f"{round(fence(a))} ft")

    # ── Moving parts ────────────────────────────────────────────────────────
    def _draw_ball(self, painter, spot: QPointF, radius: float, alpha: float = 1.) -> None:
        shade = QRadialGradient(spot - QPointF(radius * .35, radius * .4), radius * 1.7)
        shade.setColorAt(0, QColor(255, 255, 255, round(255 * alpha)))
        shade.setColorAt(1, QColor(176, 190, 210, round(255 * alpha)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shade)
        painter.drawEllipse(spot, radius, radius)
        if alpha >= 1 and radius > 5:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#C8453A"), max(1., radius * .13)))
            seam = QRectF(spot.x() - radius * 1.55, spot.y() - radius, radius * 2, radius * 2)
            painter.drawArc(seam, -52 * 16, 104 * 16)
            painter.drawArc(seam.translated(radius * 1.1, 0), 128 * 16, 104 * 16)

    def _pitch_path(self, painter, pitch: Pitch, until: float, *, tail: float | None = None, strength: float = 1.) -> None:
        """A ribbon that widens toward the camera; ``tail`` limits its age."""
        flight = pitch.flight
        begin = max(0., until - tail) if tail else 0.
        steps = 26
        colour = QColor(game_colors("dark")[pitch.family])
        painter.setPen(Qt.PenStyle.NoPen)
        previous = None
        for i in range(steps + 1):
            t = begin + (until - begin) * i / steps
            spot, scale = self.project(*flight.at(t))
            radius = max(1.2, .1 * scale)
            if previous is not None:
                last, last_radius = previous
                dx, dy = spot.x() - last.x(), spot.y() - last.y()
                length = hypot(dx, dy) or 1.
                nx, ny = -dy / length, dx / length
                colour.setAlphaF(min(1., (.12 + .62 * i / steps) * strength))
                painter.setBrush(colour)
                painter.drawPolygon(QPolygonF([
                    last + QPointF(nx, ny) * last_radius, spot + QPointF(nx, ny) * radius,
                    spot - QPointF(nx, ny) * radius, last - QPointF(nx, ny) * last_radius]))
            previous = spot, radius

    def _draw_flight(self, painter, pitch: Pitch, elapsed: float) -> None:
        flight = pitch.flight
        self._pitch_path(painter, pitch, elapsed, tail=.17)
        # Motion blur: integrate the ball over a 1/40 s shutter.
        shutter, samples = .025, 9
        for i in range(samples, 0, -1):
            spot, scale = self.project(*flight.at(max(0., elapsed - shutter * i / samples)))
            self._draw_ball(painter, spot, max(2.4, .121 * scale), .34 * (1 - i / (samples + 1)))
        spot, scale = self.project(*flight.at(elapsed))
        self._draw_ball(painter, spot, max(2.6, .121 * scale))

    def _draw_swing(self, painter, pitch: Pitch, moment: float) -> None:
        """A bat sweep timed to the plate: seconds from arrival, -0.1 to 0.12."""
        if pitch.call not in _SWUNG or not -.1 <= moment <= .12 or self.play is None:
            return
        side = 1 if self.play.bat_side == "L" else -1       # Right-handers stand left of the plate.
        height = max(1.2, min(3.1, pitch.plate_z if pitch.plate_z is not None else 2.5))
        hands, scale = self.project(side * 2.1, PLATE_Y, height + .55)
        reach = 2.75 * scale

        def tip(when):
            p = max(0., min(1., (when + .1) / .2))
            p = p * p * (3 - 2 * p)
            angle = -1.25 + 2.5 * p                         # Up and back → through the zone.
            return QPointF(hands.x() - side * reach * cos(angle), hands.y() + reach * sin(angle) * .42)

        fade = 1 - max(0., moment) / .12
        for i in range(11, -1, -1):
            painter.setPen(QPen(QColor(226, 190, 140, round((210 if i == 0 else 66 * (1 - i / 12)) * fade)),
                                max(3., .16 * scale * (1 if i == 0 else 1.25)),
                                Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            end = tip(moment - .006 * i)
            painter.drawLine(hands + (end - hands) * .25, end)

    def _draw_zone(self, painter, pitch: Pitch) -> None:
        left, scale = self.project(-8.5 / 12, PLATE_Y, pitch.zone_top)
        right, _ = self.project(8.5 / 12, PLATE_Y, pitch.zone_bottom)
        box = QRectF(left, right)
        painter.setBrush(QColor(255, 255, 255, 14))
        painter.setPen(QPen(QColor(248, 250, 252, 215), 2))
        painter.drawRect(box)
        painter.setPen(QPen(QColor(248, 250, 252, 56), 1))
        for i in (1, 2):
            painter.drawLine(QPointF(box.left() + box.width() * i / 3, box.top()), QPointF(box.left() + box.width() * i / 3, box.bottom()))
            painter.drawLine(QPointF(box.left(), box.top() + box.height() * i / 3), QPointF(box.right(), box.top() + box.height() * i / 3))

    def _draw_marks(self, painter, fresh: float) -> None:
        colours = game_colors("dark")
        font = QFont(self.font())
        font.setBold(True)
        for pitch in self.play.pitches[:self.shown]:
            if pitch.plate_x is None or pitch.plate_z is None:
                continue
            spot, scale = self.project(pitch.plate_x, PLATE_Y, pitch.plate_z)
            newest = pitch.number == self.shown
            radius = max(8.5, .125 * scale)
            painter.setOpacity(1. if newest else .72)
            if newest and fresh < .3:                       # Glove pop.
                ring = QColor(colours[pitch.family])
                ring.setAlphaF(1 - fresh / .3)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(ring, 3))
                painter.drawEllipse(spot, radius + 70 * fresh, radius + 70 * fresh)
            painter.setPen(QPen(QColor("#0A1422"), 2))
            painter.setBrush(QColor(colours[pitch.family]))
            painter.drawEllipse(spot, radius, radius)
            font.setPixelSize(max(9, round(radius * 1.12)))
            painter.setFont(font)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(QRectF(spot.x() - radius, spot.y() - radius, 2 * radius, 2 * radius),
                             Qt.AlignmentFlag.AlignCenter, str(pitch.number))
        painter.setOpacity(1.)

    def _text(self, painter, size: float, bold=False) -> QFont:
        font = QFont(self.font())
        font.setPointSizeF(max(7., font.pointSizeF() * size))
        font.setBold(bold)
        painter.setFont(font)
        return font

    def _chip(self, painter, box: QRectF, colour="#0A1422", alpha=214, radius=6.) -> None:
        shade = QColor(colour)
        shade.setAlpha(alpha)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shade)
        painter.drawRoundedRect(box, radius, radius)

    def _draw_scorebug(self, painter, done: bool) -> None:
        play, before = self.play, self.play.before
        away, home = (play.away, play.home) if done else (before.away, before.home)
        bases = play.bases_after if done else before.bases
        outs = play.outs_after if done else before.outs
        self._text(painter, 1.02, True)
        metrics = painter.fontMetrics()
        row = metrics.height() + 5
        codes = max(metrics.horizontalAdvance(code) for code in self.teams)
        width = max(codes, metrics.horizontalAdvance("WWW")) + metrics.horizontalAdvance("00") + 30
        box = QRectF(12, 12, width + 78, row * 2 + 10)
        self._chip(painter, box)
        colours = game_colors("dark")
        for i, (code, score, side) in enumerate(zip(self.teams, (away, home), ("away", "home"))):
            line = QRectF(box.left() + 14, box.top() + 5 + i * row, width - 18, row)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colours[side]))
            painter.drawEllipse(QPointF(box.left() + 9, line.center().y()), 2.8, 2.8)
            painter.setPen(_INK)
            painter.drawText(line, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, code)
            painter.drawText(line, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, str(score))
        middle = QPointF(box.right() - 38, box.top() + row * .74)
        for i, (x, y) in enumerate(((9, 0), (0, -9), (-9, 0))):
            spot = middle + QPointF(x, y + 3)
            on = bases >> i & 1
            painter.setPen(QPen(_INK if on else QColor("#64748B"), 1.3))
            painter.setBrush(QColor("#F5C84B") if on else Qt.BrushStyle.NoBrush)
            painter.drawPolygon(QPolygonF([spot + QPointF(*d) for d in ((0, -5.5), (5.5, 0), (0, 5.5), (-5.5, 0))]))
        for i in range(3):
            painter.setPen(QPen(QColor("#94A3B8"), 1.2))
            painter.setBrush(QColor("#E8604E") if i < outs else Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(middle.x() - 11 + i * 11, box.bottom() - row * .52), 3.3, 3.3)
        # Inning (and live count) sit in one line below, outside the score.
        self._text(painter, .88, True)
        text = tr(f"{'Bottom' if before.bottom else 'Top'} {before.inning}")
        current = self._current_pitch()
        if current is not None and not done:
            text += f"   {current.balls}-{current.strikes}"
        size = painter.fontMetrics().horizontalAdvance(text) + 18
        chip = QRectF(box.left(), box.bottom() + 5, size, painter.fontMetrics().height() + 7)
        self._chip(painter, chip)
        painter.setPen(_INK)
        painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, text)

    def _current_pitch(self) -> Pitch | None:
        segment = self.segment
        if self.play is None or segment is None or segment.pitch < 0:
            return None
        return self.play.pitches[segment.pitch]

    def _draw_pitch_card(self, painter, pitch: Pitch, called: bool) -> None:
        self._text(painter, 1.1, True)
        title = pitch_title(pitch)
        detail = tr(CALLS[pitch.call]) if called else f"{tr('Pitch no.')} {pitch.number}"
        if called and pitch.spin:
            detail += f"  ·  {pitch.spin} rpm"
        wide = painter.fontMetrics().horizontalAdvance(title)
        top = painter.fontMetrics().height()
        self._text(painter, .94)
        width = max(wide, painter.fontMetrics().horizontalAdvance(detail)) + 32
        box = QRectF(self.width() - width - 12, 12, width, top + painter.fontMetrics().height() + 14)
        self._chip(painter, box)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(game_colors("dark")[pitch.family]))
        painter.drawEllipse(QPointF(box.left() + 12, box.top() + 6 + top / 2), 3.6, 3.6)
        painter.setPen(QColor("#CBD5E1"))
        painter.drawText(box.adjusted(19, 0, -8, -6), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft, detail)
        self._text(painter, 1.1, True)
        painter.setPen(_INK)
        painter.drawText(box.adjusted(19, 6, -8, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, title)

    def _draw_hit(self, painter, progress: float) -> None:
        hit = self.play.hit
        path = [hit.at(progress * i / 40) for i in range(41)]
        # The shadow shows where the ball is over the ground.
        painter.setPen(QPen(QColor(2, 8, 14, 130), 2, Qt.PenStyle.DotLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolyline(QPolygonF([self.field_point(x, y) for x, y, _ in path]))
        colour = QColor("#FFD866")
        for i in range(1, len(path)):
            colour.setAlphaF(.1 + .85 * (i / len(path)) ** 1.6)
            painter.setPen(QPen(colour, 1.6 + 2.6 * i / len(path), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(self.field_point(*path[i - 1]), self.field_point(*path[i]))
        x, y, z = path[-1]
        radius = 3.6 + z * .022
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(2, 8, 14, 120))
        painter.drawEllipse(self.field_point(x, y), 4.2, 2.6)
        for i in range(8, 0, -1):           # Same shutter idea as the pitch.
            before = hit.at(max(0., progress - .006 * i))
            self._draw_ball(painter, self.field_point(*before), radius, .3 * (1 - i / 9))
        self._draw_ball(painter, self.field_point(x, y, z), radius)
        if progress >= 1:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(_INK, 2))
            painter.drawEllipse(self.field_point(x, y), 11, 7.5)
        values = [("EV", hit.exit_velocity, "mph"), ("LA", hit.launch_angle, "°"), (tr("Distance"), hit.distance, "ft")]
        text = "    ".join(f"{name} {value:.0f}{'' if unit == '°' else ' '}{unit}" for name, value, unit in values if value is not None)
        if text:
            self._text(painter, 1., True)
            width = painter.fontMetrics().horizontalAdvance(text) + 26
            box = QRectF(self.width() - width - 12, 12, width, painter.fontMetrics().height() + 14)
            self._chip(painter, box)
            painter.setPen(_INK)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_runners(self, painter, bases: int) -> None:
        for i, (x, y) in enumerate(_BASES):
            on = i and bases >> (i - 1) & 1
            spot = self.field_point(x, y)
            size = 7 if on else 4.5
            painter.setPen(QPen(QColor("#0A1422"), 1.4))
            painter.setBrush(QColor("#F5C84B") if on else _INK)
            painter.drawPolygon(QPolygonF([spot + QPointF(*d) for d in ((0, -size), (size, 0), (0, size), (-size, 0))]))

    def _draw_banner(self, painter, elapsed: float) -> None:
        play = self.play
        entry = min(1., elapsed / .28)
        eased = 1 - (1 - entry) ** 3
        self._text(painter, 1.5, True)
        title = tr(play.event) if play.event else tr("In progress")
        title_width, title_height = painter.fontMetrics().horizontalAdvance(title), painter.fontMetrics().height()
        self._text(painter, 1., True)
        change = play.swing * 100
        team = self.teams[1] if play.before.bottom else self.teams[0]
        detail = f"{team}  {tr('Win probability')} {change:+.0f}%p" if play.complete else ""
        if play.runs:
            detail = f"+{play.runs} {tr('runs')}   ·   {detail}"
        width = min(self.width() - 24., max(title_width, painter.fontMetrics().horizontalAdvance(detail)) + 62)
        height = title_height + painter.fontMetrics().height() + 20
        left = 12 - (1 - eased) * (width + 60)
        top = self.height() - height - 14
        speed = (1 - entry) ** 2
        accent = QColor(game_colors("dark")["home" if play.before.bottom else "away"])
        if speed > .01:                     # Streaks trail the moving plate.
            streak = QLinearGradient(left - 40, 0, left + width, 0)
            tail = QColor(accent)
            tail.setAlphaF(.55 * speed)
            streak.setColorAt(0, QColor(accent.red(), accent.green(), accent.blue(), 0))
            streak.setColorAt(1, tail)
            for i in range(3):
                painter.fillRect(QRectF(left - 40, top + 8 + i * height / 3, width + 90 * speed, 5), streak)

        def slab(x0, x1, colour):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
            painter.drawPolygon(QPolygonF([QPointF(x0 + 12, top), QPointF(x1 + 12, top),
                                           QPointF(x1, top + height), QPointF(x0, top + height)]))
        slab(left, left + width - 12, QColor(10, 20, 34, 236))
        clip = QRectF(left + 28, top, width - 52, height)
        painter.setPen(_INK)
        self._text(painter, 1.5, True)
        painter.drawText(clip.adjusted(0, 6, 0, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                         painter.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, round(clip.width())))
        self._text(painter, 1., True)
        painter.setPen(QColor("#CBD5E1"))
        painter.drawText(clip.adjusted(0, 0, 0, -8), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft,
                         painter.fontMetrics().elidedText(detail, Qt.TextElideMode.ElideRight, round(clip.width())))

    # ── Composition ─────────────────────────────────────────────────────────
    def _plate_scene(self, painter: QPainter) -> None:
        if self._background is None:
            self._background = self._pixmap(self._paint_plate_view)
        painter.drawPixmap(0, 0, self._background)
        if self.play is None:
            return
        segment, elapsed = self.segment, self.elapsed
        pitches = self.play.pitches
        if not pitches:
            return
        pitch = self._current_pitch() or pitches[-1]
        self._draw_zone(painter, pitch)
        kind = segment.kind if segment else ""
        if self.finished or kind in ("banner", "pan"):
            for old in pitches:
                if old.flight:
                    self._pitch_path(painter, old, old.flight.duration, strength=.42)
        self._draw_marks(painter, elapsed if kind == "hold" else 1.)
        if kind == "ready" and pitch.flight:
            spot, scale = self.project(*pitch.flight.at(0))
            painter.setOpacity(min(1., elapsed / .2))
            self._draw_ball(painter, spot, max(2.6, .121 * scale))
            painter.setOpacity(1.)
        elif kind == "pitch":
            self._draw_swing(painter, pitch, elapsed - pitch.flight.duration)
            self._draw_flight(painter, pitch, elapsed)
        elif kind == "hold":
            if pitch.flight:
                self._pitch_path(painter, pitch, pitch.flight.duration, strength=max(.35, 1 - elapsed))
                self._draw_marks(painter, elapsed)
            self._draw_swing(painter, pitch, elapsed * self.speed)
        if kind in ("ready", "pitch", "hold"):
            self._draw_pitch_card(painter, pitch, kind == "hold")

    def _field_scene(self, painter: QPainter, progress: float, done: bool) -> None:
        if self._field is None:
            self._field = self._pixmap(self._paint_field)
        painter.drawPixmap(0, 0, self._field)
        self._draw_runners(painter, self.play.bases_after if done else self.play.before.bases)
        self._draw_hit(painter, progress)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        segment, play = self.segment, self.play
        kind = segment.kind if segment else ""
        done = play is not None and (self.finished or kind == "banner")
        if play is None:
            self._plate_scene(painter)
            self._text(painter, 1.1, True)
            painter.setPen(_INK)
            painter.drawText(QRectF(self.rect()).adjusted(20, 0, -20, 0),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, tr("Select a play to replay it."))
            return
        if kind == "pan":
            if not self._pan:
                old = self._pixmap(self._plate_scene)
                new = self._pixmap(lambda p: self._field_scene(p, 0., False))
                self._pan = smear(old, 90), smear(new, 90), new
            progress = min(1., self.elapsed / segment.duration)
            offset = self.width() * progress * progress * (3 - 2 * progress)
            painter.drawPixmap(round(-offset), 0, self._pan[0])
            painter.drawPixmap(round(self.width() - offset), 0, self._pan[1])
            settle = max(0., (progress - .7) / .3)
            if settle:                      # Focus returns as the camera stops.
                painter.setOpacity(settle)
                painter.drawPixmap(round(self.width() - offset), 0, self._pan[2])
                painter.setOpacity(1.)
        elif play.hit is not None and (kind == "hit" or done):
            self._field_scene(painter, 1. if done else self.elapsed / segment.duration, done)
        else:
            self._plate_scene(painter)
        self._draw_scorebug(painter, done)
        if done:
            self._draw_banner(painter, self.elapsed if kind == "banner" else 9.)
        if not self.playing and not self.finished:
            middle, size = QPointF(self.width() / 2, self.height() * .5), max(26., self.height() * .075)
            self._chip(painter, QRectF(middle.x() - size, middle.y() - size, size * 2, size * 2), alpha=190, radius=size)
            painter.setBrush(_INK)
            painter.drawPolygon(QPolygonF([middle + QPointF(size * x, size * y) for x, y in ((-.3, -.45), (.5, 0), (-.3, .45))]))
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#7DD3FC"), 2))
            painter.drawRect(self.rect().adjusted(1, 1, -1, -1))
