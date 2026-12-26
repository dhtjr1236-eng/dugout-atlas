"""The day's games as glanceable cards, most tense live game first."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QAbstractButton, QGridLayout, QSizePolicy, QWidget

from config.i18n import tr
from config.theme_tokens import active_theme, game_colors, tokens_for
from models.game import GameSummary
from services.game_replay import live_situation
from services.game_state import home_win_probability, leverage, leverage_band
from ui.motion import flash_score, reduced_motion

_LOGOS: dict[tuple[str, int], QPixmap] = {}


def _logo(path: str | None, pixels: int) -> QPixmap | None:
    if not path:
        return None
    key = path, pixels
    if key not in _LOGOS:
        renderer = QSvgRenderer(str(path)) if Path(path).is_file() else None
        picture = QPixmap()
        if renderer is not None and renderer.isValid():
            picture = QPixmap(pixels, pixels)
            picture.fill(Qt.GlobalColor.transparent)
            painter = QPainter(picture)
            renderer.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
            renderer.render(painter)
            painter.end()
        if len(_LOGOS) > 120:
            _LOGOS.clear()
        _LOGOS[key] = picture
    return None if _LOGOS[key].isNull() else _LOGOS[key]


class GameCard(QAbstractButton):
    def __init__(self, game: GameSummary, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._lift = 0.
        self._hover = QVariantAnimation(self)
        self._hover.setDuration(180)
        self._hover.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover.valueChanged.connect(self._raise)
        self.game = game
        self.set_game(game)

    def _raise(self, value):
        self._lift = float(value)
        self.update()

    def _hover_to(self, value: float):
        self._hover.stop()
        if reduced_motion():
            self._raise(value)
            return
        self._hover.setStartValue(self._lift)
        self._hover.setEndValue(value)
        self._hover.start()

    def enterEvent(self, event):
        self._hover_to(1.)
        super().enterEvent(event)

    def hideEvent(self, event):
        self._hover.stop()
        self._lift = 0.
        super().hideEvent(event)

    def leaveEvent(self, event):
        self._hover_to(0.)
        super().leaveEvent(event)

    def set_game(self, game: GameSummary) -> None:
        old = self.game
        scored = (old.game_pk == game.game_pk and None not in (old.away.score, old.home.score, game.away.score, game.home.score)
                  and (old.away.score, old.home.score) != (game.away.score, game.home.score))
        self.game = game
        self.situation = live_situation(game)
        self.home_chance = home_win_probability(self.situation) if self.situation else None
        self.tension = leverage(self.situation) if self.situation else 0.
        self.setAccessibleName(" ".join(filter(None, (
            game.matchup, "–".join("" if s is None else str(s) for s in (game.away.score, game.home.score)),
            self.status_text(), self.tag_text()))))
        self.setToolTip("\n".join(filter(None, (game.matchup, tr(game.detailed_status), game.venue))))
        self.update()
        if scored:
            flash_score(self)

    def status_text(self) -> str:
        game = self.game
        if self.situation is not None:
            return tr(f"{'Bottom' if self.situation.bottom else 'Top'} {self.situation.inning}")
        if game.status == "Preview" and game.detailed_status in ("Scheduled", "Pre-Game", "Warmup"):
            try:
                start = datetime.fromisoformat(game.game_date)
            except ValueError:
                start = None
            if start is not None and start.tzinfo is not None:
                return start.astimezone().strftime("%H:%M")
        return tr(game.detailed_status or game.status)

    def tag_text(self) -> str:
        game = self.game
        if self.situation is not None:
            return f"{tr('Leverage')} {self.tension:.1f} · {tr(leverage_band(self.tension))}"
        if game.status == "Final" and None not in (game.away.score, game.home.score):
            if (game.inning or 0) > 9:
                return f"{tr('Extra innings')} · {game.inning}"
            if abs(game.away.score - game.home.score) == 1:
                return tr("One-run game")
        return ""

    def sizeHint(self):
        return QSize(220, self.fontMetrics().height() * 3 + 50)

    minimumSizeHint = lambda self: QSize(150, self.sizeHint().height())

    def refresh_theme_style(self):
        self.updateGeometry()
        self.set_game(self.game)

    refresh_presentation = refresh_theme_style

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        colours, teams, game = tokens_for(active_theme()), game_colors(), self.game
        ink, muted = QColor(colours["--color-text"]), QColor(colours["--color-text-muted"])
        primary = QColor(colours["--color-primary"])
        box = QRectF(self.rect()).adjusted(1, 3 - 2 * self._lift, -1, -1 - 2 * self._lift)
        shape = QPainterPath()
        shape.addRoundedRect(box, 9, 9)
        painter.fillPath(shape, QColor(colours["--color-surface-selected" if self.isDown() else "--color-surface"]))
        if self._lift > .01:                # A light sweep follows the pointer in.
            shine = QLinearGradient(box.left() + box.width() * (self._lift * 1.6 - .8), 0,
                                    box.left() + box.width() * (self._lift * 1.6), 0)
            glow = QColor(primary)
            glow.setAlpha(34)
            clear = QColor(primary)
            clear.setAlpha(0)
            shine.setColorAt(0, clear)
            shine.setColorAt(1, glow)
            painter.fillPath(shape, shine)
        live = self.situation is not None
        hot = live and self.tension >= 1.5
        painter.setPen(QPen(primary if self.hasFocus() or self._lift > .5 else
                            QColor(colours["--color-warning"]) if hot else QColor(colours["--color-border"]),
                            2 if self.hasFocus() else 1))
        painter.drawPath(shape)
        inner = box.adjusted(12, 8, -12, -8)
        line = self.fontMetrics().height() + 5
        middle, left, right = Qt.AlignmentFlag.AlignVCenter, Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignRight
        bold = QFont(self.font())
        bold.setBold(True)
        score = QFont(bold)
        score.setPointSizeF(score.pointSizeF() * 1.2)
        scores = game.away.score, game.home.score
        decided = game.status == "Final" and None not in scores and scores[0] != scores[1]
        side = inner.width() * .56
        for i, team in enumerate((game.away, game.home)):
            row = QRectF(inner.left(), inner.top() + i * line, side, line)
            size = line - 3
            picture = _logo(team.logo_path, round(size * self.devicePixelRatioF() * 1.5))
            if picture is not None:
                if active_theme() == "dark":        # Navy marks need a light cap badge.
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(248, 250, 252, 232))
                    painter.drawEllipse(QRectF(row.left() - 2, row.top() - 1, size + 4, size + 4))
                painter.drawPixmap(QRectF(row.left(), row.top() + 1, size, size), picture, QRectF(picture.rect()))
            lost = decided and scores[i] < scores[1 - i]
            painter.setPen(muted if lost else ink)
            painter.setFont(self.font() if lost else bold)
            name = painter.fontMetrics().elidedText(team.abbreviation or team.name, Qt.TextElideMode.ElideRight, round(side - size - 34))
            painter.drawText(row.adjusted(size + 7, 0, 0, 0), middle | left, name)
            painter.setFont(score)
            painter.drawText(row, middle | right, "–" if team.score is None else str(team.score))
        info = QRectF(inner.left() + side + 8, inner.top(), inner.width() - side - 8, line)
        painter.setFont(bold if live else self.font())
        painter.setPen(primary if live else muted)
        painter.drawText(info, middle | right, painter.fontMetrics().elidedText(self.status_text(), Qt.TextElideMode.ElideRight, round(info.width())))
        if live:
            centre = QPointF(info.right() - 16, info.top() + line * 1.62)
            for i, (x, y) in enumerate(((8, 0), (0, -8), (-8, 0))):
                spot = centre + QPointF(x, y)
                painter.setPen(QPen(ink if self.situation.bases >> i & 1 else muted, 1.2))
                painter.setBrush(QColor(colours["--color-warning"]) if self.situation.bases >> i & 1 else Qt.BrushStyle.NoBrush)
                painter.drawPolygon(QPolygonF([spot + QPointF(*d) for d in ((0, -5), (5, 0), (0, 5), (-5, 0))]))
            for i in range(3):
                painter.setPen(QPen(muted, 1.1))
                painter.setBrush(QColor(colours["--color-danger"]) if i < self.situation.outs else Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPointF(centre.x() - 40 + i * 9, centre.y()), 2.8, 2.8)
        foot = QRectF(inner.left(), inner.top() + 2 * line + 3, inner.width(), inner.bottom() - inner.top() - 2 * line - 3)
        if self.home_chance is not None:
            bar = QRectF(foot.left(), foot.top(), foot.width(), 4)
            split = bar.width() * (1 - self.home_chance)
            painter.fillRect(QRectF(bar.left(), bar.top(), max(0., split - 1), 4), QColor(teams["away"]))
            painter.fillRect(QRectF(bar.left() + split + 1, bar.top(), max(0., bar.width() - split - 1), 4), QColor(teams["home"]))
        small = QFont(self.font())
        small.setPointSizeF(small.pointSizeF() * .9)
        painter.setFont(small)
        painter.setPen(ink if hot else muted)
        text = self.tag_text()
        if self.home_chance is not None:
            ahead = game.home if self.home_chance >= .5 else game.away
            text = f"{ahead.abbreviation or ahead.name} {max(self.home_chance, 1 - self.home_chance):.0%}   {text}"
        painter.drawText(foot.adjusted(0, 6, 0, 0), middle | left,
                         painter.fontMetrics().elidedText(text or game.venue, Qt.TextElideMode.ElideRight, round(foot.width())))


class GameBoard(QWidget):
    """Reuse a card per game so polling updates a score instead of the page."""
    game_chosen = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cards: dict[int, GameCard] = {}
        self._order: tuple[int, ...] = ()
        self._columns = 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(8)
        self.hide()

    def set_games(self, games: list[GameSummary]) -> None:
        wanted = {game.game_pk for game in games}
        for pk in [pk for pk in self.cards if pk not in wanted]:
            card = self.cards.pop(pk)
            card.hide()
            card.deleteLater()
        for game in games:
            card = self.cards.get(game.game_pk)
            if card is None:
                card = self.cards[game.game_pk] = GameCard(game, self)
                card.clicked.connect(lambda _checked=False, pk=game.game_pk: self.game_chosen.emit(pk))
            else:
                card.set_game(game)
        order = tuple(pk for _rank, pk in sorted(
            ((-self.cards[game.game_pk].tension if self.cards[game.game_pk].situation else 1., position), game.game_pk)
            for position, game in enumerate(games)))
        if order != self._order:
            self._order, self._columns = order, 0
            self._arrange()
        self.setVisible(bool(games))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self):
        columns = max(1, min(4, self.width() // 215))
        if columns == self._columns:
            return
        self._columns = columns
        for i, pk in enumerate(self._order):
            self.grid.addWidget(self.cards[pk], i // columns, i % columns)
            self.cards[pk].show()
        for i in range(4):
            self.grid.setColumnStretch(i, int(i < columns))
