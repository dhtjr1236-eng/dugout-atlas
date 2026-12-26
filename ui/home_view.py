from __future__ import annotations

from datetime import date
from unicodedata import normalize
from PyQt6.QtCore import Qt, QSize, pyqtSignal
from PyQt6.QtWidgets import (QWidget, QScrollArea, QVBoxLayout, QHBoxLayout,
    QGridLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QFrame, QListWidget, QListWidgetItem, QSizePolicy)
from config.i18n import tr
from config.preferences import read_preferences
from config.theme_tokens import active_theme, tokens_for
from ui.scorebook import line_icon
from ui.game_snapshot import game_context, has_live_count, inning_text, section, value_text
from models.game import GameDetail
from services.home_service import HomeSnapshot
from services.player_name_localization import localized_player_name
from services.team_localization import localized_team_name
from ui.components import BaseballDiamondWidget
from ui.game_cards import GameBoard
from ui.motion import flash_score
from ui.season_recap import SeasonRecapCard, format_saved_time


class HomeActionButton(QPushButton):
    """Wrap action text without forcing the scroll area's minimum width."""

    def __init__(self, icon_name: str = "") -> None:
        super().__init__()
        self.icon_name = icon_name
        self._caption = QLabel(self)
        self._caption.setWordWrap(True)
        self._caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._caption.setMinimumWidth(0)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        if icon_name:
            self.setProperty("homeAction", True)
            layout.setSpacing(10)
            self._symbol = QLabel(self)
            self._symbol.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._symbol.setFixedSize(20, 20)
            layout.addWidget(self._symbol)
            self._caption.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.refresh_theme_style()
        layout.addWidget(self._caption)
        policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def refresh_theme_style(self):
        if self.icon_name:
            icon = line_icon(self.icon_name, tokens_for(active_theme())["--color-primary"])
            self._symbol.setPixmap(icon.pixmap(QSize(20, 20), self.devicePixelRatioF()))

    def setText(self, text: str) -> None:
        self._caption.setText(text)
        self.setAccessibleName(text)
        self.updateGeometry()

    def text(self) -> str:
        return self._caption.text()

    def heightForWidth(self, width: int) -> int:
        inset = 62 if self.icon_name else 32
        return max(20, self._caption.heightForWidth(max(1, width - inset))) + 20

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self._caption.fontMetrics().height() + 20)

    def sizeHint(self) -> QSize:
        return QSize(240, self.heightForWidth(240))


class HomeView(QScrollArea):
    """Season-independent entry point with explicitly local data provenance."""
    refresh_requested = pyqtSignal()
    game_requested = pyqtSignal()
    schedule_changed = pyqtSignal(str, str)
    player_selected = pyqtSignal(int, int)
    navigate_requested = pyqtSignal(str, int)
    board_game_requested = pyqtSignal(int)
    replay_requested = pyqtSignal()
    date_requested = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self._snapshot = None
        self._state = 'empty'
        self._schedule_state = 'unknown'
        self._schedule_date = ''
        self._game_count = 0
        self._game_detail: GameDetail | None = None
        self._columns = 0
        self._latest: dict | None = None
        body = QWidget()
        body.setMinimumWidth(0)
        self.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)
        self.title = QLabel()
        self.title.setObjectName('homeTitle')
        self.title.setWordWrap(True)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.selection = QGridLayout()
        self.season_label = QLabel()
        self.season_label.setObjectName('scoreKey')
        self.season_label.setWordWrap(True)
        self.season = QSpinBox()
        self.season.setRange(1876, date.today().year)
        self.season.setValue(date.today().year)
        self.season.setAccessibleName(tr('Home season'))
        self.refresh = HomeActionButton()
        self.refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.schedule = QLabel()
        self.schedule.setWordWrap(True)
        self.schedule.setObjectName('homeNotice')
        self.gameday = QPushButton()
        self.gameday.setProperty("primary", True)
        self.gameday.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gameday.clicked.connect(self.game_requested)
        schedule_row = QHBoxLayout()
        schedule_row.addWidget(self.schedule, 1)
        schedule_row.addWidget(self.gameday)
        root.addLayout(schedule_row)
        # Off days and winter: one step to the last real baseball.
        self.latest = QFrame()
        self.latest.setObjectName('panel')
        latest = QHBoxLayout(self.latest)
        latest.setContentsMargins(16, 13, 16, 13)
        latest.setSpacing(14)
        latest_text = QVBoxLayout()
        latest_text.setSpacing(3)
        self.latest_heading, self.latest_matchup = QLabel(), QLabel()
        self.latest_heading.setObjectName('homeEyebrow')
        self.latest_matchup.setObjectName('homeSection')
        for label in (self.latest_heading, self.latest_matchup):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            latest_text.addWidget(label)
        latest.addLayout(latest_text, 1)
        self.latest_button = QPushButton()
        self.latest_button.setProperty('primary', True)
        self.latest_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.latest_button.clicked.connect(lambda: self._latest and self.date_requested.emit(self._latest['date']))
        latest.addWidget(self.latest_button)
        root.addWidget(self.latest)
        self.latest.hide()
        self.scoreboard = QFrame()
        self.scoreboard.setObjectName('panel')
        scoreboard_layout = QHBoxLayout(self.scoreboard)
        scoreboard_layout.setContentsMargins(16, 11, 16, 11)
        scoreboard_layout.setSpacing(14)
        scoreboard_details = QVBoxLayout()
        scoreboard_details.setSpacing(3)
        self.scoreboard_heading = QLabel()
        self.scoreboard_heading.setObjectName('homeEyebrow')
        self.scoreboard_heading.setWordWrap(True)
        self.scoreboard_matchup = QLabel('—')
        self.scoreboard_matchup.setObjectName('title')
        self.scoreboard_matchup.setWordWrap(True)
        self.scoreboard_status = QLabel('—')
        self.scoreboard_status.setObjectName('subtitle')
        self.scoreboard_status.setWordWrap(True)
        for label in (self.scoreboard_heading, self.scoreboard_matchup, self.scoreboard_status):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        scoreboard_details.addWidget(self.scoreboard_heading)
        scoreboard_details.addWidget(self.scoreboard_matchup)
        scoreboard_details.addWidget(self.scoreboard_status)
        scoreboard_layout.addLayout(scoreboard_details, 1)
        self.scoreboard_score = QLabel('—')
        self.scoreboard_score.setObjectName('scoreValue')
        self.scoreboard_score.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scoreboard_layout.addWidget(self.scoreboard_score)
        self.baseball_diamond = BaseballDiamondWidget()
        scoreboard_layout.addWidget(self.baseball_diamond)
        self.replay_button = QPushButton()
        self.replay_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.replay_button.clicked.connect(self.replay_requested)
        scoreboard_layout.addWidget(self.replay_button)
        root.addWidget(self.scoreboard)
        self.scoreboard.hide()
        self._last_score = None
        self.board = GameBoard()
        self.board.game_chosen.connect(self.board_game_requested)
        root.addWidget(self.board)
        root.addLayout(self.selection)
        self.grid = QGridLayout()
        self.grid.setSpacing(8)
        self.buttons = {}
        for key, icon, heading, detail in (
            ('replay', 'replay', 'Game replay', 'Watch decisive plays with real pitch flight and win probability.'),
            ('strategy', 'strategy', 'Strategy Lab', 'Test steals, bunts and walks in any situation.'),
            ('player', 'search', 'Explore a player', 'Search a player and inspect the selected season.'),
            ('compare', 'compare', 'Compare Players', 'Compare 2–4 players by raw metrics, league position and relative strengths.'),
            ('race', 'race', 'Season Race', 'Choose two players in Advanced Compare, then open Season Race.'),
            ('standings', 'standings', 'Standings', 'Load standings for the selected season.'),
        ):
            button = HomeActionButton(icon)
            button.setProperty('homeHeading', heading)
            button.setProperty('homeDetail', detail)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, k=key: self.navigate_requested.emit(k, self.season.value()))
            self.buttons[key] = button
        root.addLayout(self.grid)

        self.inventory = QFrame()
        self.inventory.setObjectName('panel')
        library = self.library = QGridLayout(self.inventory)
        library.setContentsMargins(16, 12, 16, 12)
        library.setHorizontalSpacing(12)
        library.setVerticalSpacing(4)
        self.inventory_title = QLabel()
        self.inventory_title.setObjectName('homeSection')
        self.inventory_title.setWordWrap(True)
        library.addWidget(self.inventory_title, 0, 0, 1, 3)
        self.counts = {}
        self.count_labels = {}
        for key in ('Players', 'Sources', 'Cached records'):
            label, value = QLabel(tr(key)), QLabel()
            label.setObjectName('scoreKey')
            label.setWordWrap(True)
            value.setObjectName('homeCounts')
            self.count_labels[key] = label
            self.counts[key] = value
        self.state = QLabel()
        self.state.setObjectName('subtitle')
        self.state.setWordWrap(True)
        library.addWidget(self.state, 7, 0, 1, 3)
        self.favorite_heading = QLabel()
        self.favorite_heading.setWordWrap(True)
        self.favorite_heading.setObjectName('homeSection')
        self.favorite_search = QLineEdit()
        self.favorite_search.setClearButtonEnabled(True)
        self.favorite_search.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.favorite_search.textChanged.connect(self._render_favorites)
        self.favorite_tools = QGridLayout()
        root.addLayout(self.favorite_tools)
        self.favorite_hint = QLabel()
        self.favorite_hint.setObjectName('subtitle')
        self.favorite_hint.setWordWrap(True)
        root.addWidget(self.favorite_hint)
        self.favorites = QListWidget()
        self.favorites.setWordWrap(True)
        self.favorites.setCursor(Qt.CursorShape.PointingHandCursor)
        self.favorites.itemClicked.connect(self._open_player)
        self.favorites.setAlternatingRowColors(True)
        root.addWidget(self.favorites)
        self.recap_heading = QLabel()
        self.recap_heading.setObjectName('homeSection')
        self.recap_heading.setWordWrap(True)
        self.recap_heading.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        root.addWidget(self.recap_heading)
        self.recap_hint = QLabel()
        self.recap_hint.setWordWrap(True)
        self.recap_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        root.addWidget(self.recap_hint)
        self.recap_layout = QGridLayout()
        self.recap_layout.setSpacing(10)
        root.addLayout(self.recap_layout)
        root.addWidget(self.inventory)
        self.recap_cards = []
        self._recap_key = None
        self.recap_hint.setObjectName('subtitle')
        self.footer = QLabel(); self.footer.setWordWrap(True)
        self.footer.setObjectName("subtitle")
        root.addWidget(self.footer)
        root.addStretch()
        self.refresh.clicked.connect(self.refresh_requested)
        self.season.valueChanged.connect(self._season_changed)
        self._layout_cards(2)
        self.retranslate()

    def _layout_cards(self, columns: int) -> None:
        if self._columns == columns:
            return
        self._columns = columns
        narrow = columns == 1
        self.selection.addWidget(self.title, 0, 0, 1, 3 if narrow else 1)
        self.selection.addWidget(self.season_label, int(narrow), 0 if narrow else 1)
        self.selection.addWidget(self.season, int(narrow), 1 if narrow else 2)
        self.selection.addWidget(self.refresh, 2 if narrow else 0, 0 if narrow else 3,
                                 1, 2 if narrow else 1)
        self.selection.setColumnStretch(0, 2)
        self.selection.setColumnStretch(3, 0 if narrow else 1)
        # Let long metric names wrap independently when three columns no
        # longer fit, including enlarged English and East Asian fonts.
        for i, (key, label) in enumerate(self.count_labels.items()):
            row, col = (1 + 2 * i, 0) if narrow else (1, i)
            self.library.addWidget(label, row, col)
            self.library.addWidget(self.counts[key], row + 1, col)
            self.library.setColumnStretch(i, 1 if not narrow or i == 0 else 0)
        self.favorite_tools.addWidget(self.favorite_heading, 0, 0)
        self.favorite_tools.addWidget(self.favorite_search, int(narrow), 0 if narrow else 1)
        self.favorite_tools.setColumnStretch(0, 3)
        self.favorite_tools.setColumnStretch(1, 0 if narrow else 2)
        for i, button in enumerate(self.buttons.values()):
            across = 3 if columns == 4 else columns     # Six actions fill whole rows.
            self.grid.addWidget(button, i // across, i % across)
            self.grid.setColumnStretch(i, 1 if i < across else 0)
        self._arrange_recaps()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        width = self.viewport().width()
        self._layout_cards(1 if width < 660 else 2 if width < 920 else 4)

    def _season_changed(self, _value: int) -> None:
        self._snapshot = None
        self.set_state('loading')
        self.refresh_requested.emit()

    def _open_player(self, item: QListWidgetItem) -> None:
        player_id = item.data(Qt.ItemDataRole.UserRole)
        if type(player_id) is int and player_id > 0:
            self.player_selected.emit(player_id, self.season.value())

    def set_state(self, state: str) -> None:
        self._state = state
        self.refresh.setEnabled(state != 'loading')
        self._render()

    def set_snapshot(self, snapshot: HomeSnapshot) -> None:
        if snapshot.season != self.season.value():
            return
        self._snapshot = snapshot
        self.set_state('ready' if snapshot.record_count else 'empty')

    def set_schedule_state(self, state: str, date_text: str = '', count: int = 0) -> None:
        changed_day = date_text != self._schedule_date
        self._schedule_state, self._schedule_date, self._game_count = state, date_text, count
        if changed_day or state in ('empty', 'error'):
            self.set_game_detail(None)
        if changed_day or state in ('ready', 'error'):
            self._latest = None
        if changed_day or state in ('empty', 'error'):
            self.board.set_games([])
        self.schedule_changed.emit(state, date_text)
        self._render_schedule()

    def set_games(self, games) -> None:
        # One game is already the scoreboard above; a single card repeats it.
        self.board.set_games(games if len(games) > 1 else [])

    def set_latest_day(self, latest: dict | None, for_date: str) -> None:
        if for_date == self._schedule_date and self._schedule_state == 'empty':
            self._latest = latest
            self._render_schedule()

    def set_game_detail(self, detail: GameDetail | None) -> None:
        self._game_detail = detail
        if detail is None:
            self._last_score = None
            self.scoreboard.hide()
            self.baseball_diamond.update_runners(False, False, False)
            return
        live = has_live_count(detail)
        inning = inning_text(detail)
        self.scoreboard_heading.setText('   ·   '.join(filter(None, (tr(detail.status), inning))))
        away = detail.away.abbreviation or detail.away.name
        home = detail.home.abbreviation or detail.home.name
        self.scoreboard_matchup.setText(f'{away}  vs  {home}')
        scores = (value_text(detail.away.score), value_text(detail.home.score))
        self.scoreboard_score.setText('  –  '.join(scores))
        self.scoreboard_score.setVisible(scores != ('—', '—'))
        official = section(detail.raw, 'gameData', 'datetime').get('officialDate')
        context = game_context(detail, include_date=official != self._schedule_date)
        timeline = detail.timeline
        if timeline is not None:
            last = timeline.plays[-1]
            chance = last.home_after
            if not timeline.final:
                context = f"{tr('Win probability')} {home if chance >= .5 else away} {max(chance, 1 - chance):.0%}   ·   {context}"
            elif timeline.comeback and timeline.comeback < .35:
                context = (f"{home if last.home > last.away else away} {tr('won from a low of')} {timeline.comeback:.0%}   ·   {context}")
        self.replay_button.setVisible(timeline is not None)
        self.scoreboard_status.setText(context)
        score = detail.game_pk, detail.away.score, detail.home.score
        if self._last_score is not None and self._last_score[0] == score[0] and self._last_score != score:
            flash_score(self.scoreboard)
        self._last_score = score
        self.baseball_diamond.setVisible(live)
        self.baseball_diamond.update_runners(
            live and detail.on_first, live and detail.on_second, live and detail.on_third
        )
        self.scoreboard.show()

    def retranslate(self) -> None:
        self.recap_heading.setText(tr('Season in review · favorite players'))
        self.recap_hint.setText(tr('Compare saved regular-season records with the previous year. Postseason statistics are excluded. Δ means change, not improvement.'))
        self.title.setText(tr('Season overview'))
        self.season_label.setText(tr('Season'))
        self.refresh.setText(tr('Refresh local overview'))
        self.inventory_title.setText(tr('LOCAL LIBRARY · selected season'))
        self.favorite_heading.setText(tr('Your favorite players'))
        for key, label in self.count_labels.items():
            label.setText(tr(key))
        self.gameday.setText(tr('Gameday'))
        self.replay_button.setText(tr('Watch replay'))
        self.latest_button.setText(tr('Open this day'))
        self.gameday.setAccessibleDescription(tr('Games are available. Open Gameday from the tabs.'))
        self.favorite_hint.setText(tr('Click a player to open this season. Add favorites from a player profile.'))
        search_label = tr('Filter favorites by player name or team')
        self.favorite_search.setPlaceholderText(search_label)
        self.favorite_search.setAccessibleName(search_label)
        self.footer.setText(tr('Overview uses local records only. Opening an analysis may request fresh data. Missing statistics remain missing.'))
        for button in self.buttons.values():
            button.setText(tr(button.property('homeHeading')))
            button.setToolTip(tr(button.property('homeDetail')))
            button.setAccessibleDescription(button.toolTip())
        self._render()
        if self._game_detail is not None:
            self.set_game_detail(self._game_detail)

    def _render_schedule(self) -> None:
        texts = {'unknown': 'Schedule has not been checked.', 'loading': 'Checking the selected date…',
                 'empty': 'No games on this date. This does not mean the season has ended.',
                 'ready': 'Games',
                 'error': 'Schedule unavailable. Check your connection; local browsing is still available.'}
        ready = self._schedule_state == 'ready'
        self.gameday.setVisible(ready)
        status = tr(texts[self._schedule_state])
        if ready and self._game_count:
            status = f'{status}  {self._game_count}'
        self.schedule.setText('   ·   '.join(filter(None, (self._schedule_date, status))))
        latest = self._latest
        self.latest.setVisible(bool(latest))
        if latest:
            self.latest_heading.setText('   ·   '.join(filter(None, (
                tr('Most recent games'), latest['date'], tr(latest['series'])))))
            result = f"{localized_team_name(None, latest['away'])}  {latest['away_score']} – {latest['home_score']}  {localized_team_name(None, latest['home'])}"
            if latest['count'] > 1:
                result += f"   +{latest['count'] - 1}"
            self.latest_matchup.setText(result)

    def _render(self) -> None:
        self._render_schedule()
        snapshot = self._snapshot
        self._render_recaps()
        for key, attr in (('Players', 'player_count'), ('Sources', 'source_count'), ('Cached records', 'record_count')):
            value = f"{getattr(snapshot, attr):,}" if snapshot else "—"
            self.counts[key].setText(value)
            self.counts[key].setAccessibleName(f"{tr(key)}: {value}")
        if self._state == 'loading': message = tr('Reading your local library…')
        elif self._state == 'error': message = tr('Could not read local data. Previous results are retained. Try refreshing.')
        elif self._state == 'empty': message = tr('No cached statistics for this season yet. Open a player or standings to begin.')
        else: message = tr('Last cache write (UTC)') + ': ' + format_saved_time(snapshot.updated_at if snapshot else '')
        self.state.setText(message)
        self._render_favorites()

    def _render_favorites(self) -> None:
        query = normalize('NFKC', self.favorite_search.text()).strip().casefold()
        rows = self._snapshot.favorites if self._snapshot else ()
        language = read_preferences()['language']
        self.favorite_search.setVisible(bool(rows))
        self.favorites.setVisible(bool(rows))
        self.favorite_hint.setVisible(not rows)
        self.favorites.clear()
        visible_ids = set()
        for row in rows:
            name = localized_player_name(row['id'], row['name'], language)
            team = row['team']
            if query and not any(query in normalize('NFKC', text).casefold() for text in (name, row['name'], team)):
                continue
            visible_ids.add(row['id'])
            item = QListWidgetItem('   ·   '.join(filter(None, (name, team, row.get('position')))))
            item.setData(Qt.ItemDataRole.UserRole, row['id'])
            self.favorites.addItem(item)
        if self.recap_cards:
            self._arrange_recaps(visible_ids)
        if not self.favorites.count():
            message = ('No favorites match this search.' if rows else
                       'No favorites to display. Search for a player to get started.')
            item = QListWidgetItem(tr(message))
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.favorites.addItem(item)
        if rows:
            row_height = max(self.favorites.sizeHintForRow(0), self.favorites.fontMetrics().height() + 10)
            self.favorites.setFixedHeight(min(max(1, self.favorites.count()), 4) * row_height + 6)

    def _render_recaps(self) -> None:
        key = (id(self._snapshot), tr('Season in review · favorite players'), self._state)
        if key == self._recap_key:
            return
        self._recap_key = key
        while self.recap_layout.count():
            widget = self.recap_layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self.recap_cards = []
        snapshot = self._snapshot
        has_recaps = bool(snapshot and snapshot.recaps)
        self.recap_heading.setVisible(has_recaps)
        self.recap_hint.setVisible(has_recaps)
        if not has_recaps:
            return
        for recap in snapshot.recaps:
            card = SeasonRecapCard(recap, snapshot.season, open_button=HomeActionButton())
            card.requested.connect(self.player_selected.emit)
            card.setEnabled(self._state != 'loading')
            self.recap_cards.append(card)
            card.setProperty('player_id', recap.player_id)
            self.recap_layout.addWidget(card, len(self.recap_cards) - 1, 0)

    def _arrange_recaps(self, visible_ids: set[int] | None = None) -> None:
        # Two equal columns only when both records fit. Keep two-way roles
        # separate and use the exact same search result as the favorite list.
        if not self.recap_cards:
            return
        if visible_ids is not None:
            for card in self.recap_cards:
                card.setVisible(card.property('player_id') in visible_ids)
        shown = [card for card in self.recap_cards if not card.isHidden()]
        columns = 2 if self._columns == 4 and len(shown) > 1 else 1
        self.recap_heading.setVisible(bool(shown))
        self.recap_hint.setVisible(bool(shown))
        for i, card in enumerate(shown):
            self.recap_layout.addWidget(card, i // columns, i % columns)
        self.recap_layout.setColumnStretch(0, 1)
        self.recap_layout.setColumnStretch(1, int(columns > 1))
