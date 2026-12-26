from __future__ import annotations

from config.i18n import tr
from config.paths import resource_path

from PyQt6.QtCore import QDate, QUrl, QTimer, Qt, pyqtSignal, QVariantAnimation, QEasingCurve
from PyQt6.QtGui import QDesktopServices, QIcon, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QDateEdit,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from config.settings import SETTINGS
from config.theme_tokens import active_theme, tokens_for
from models.game import GameDetail, GameSummary
from models.player import PlayerBundle
from ui.compare_view import CompareView
from ui.components.player_search_box import PlayerSearchBox
from ui.game_view import GameView
from ui.home_view import HomeView
from ui.league_view import LeagueView
from ui.lineup_view import LineupView
from ui.player_view import PlayerView
from ui.replay_view import ReplayView
from ui.strategy_view import StrategyView
from ui.motion import reduced_motion, reveal_height
from ui.scorebook import GameRows, LoadingCompanion, WorkspaceTabs, line_icon
from ui.source_guide import SourceGuide


class MainWindow(QMainWindow):
    game_selected = pyqtSignal(int)
    date_changed = pyqtSignal(str)
    search_requested = pyqtSignal(str)
    search_player_selected = pyqtSignal(int)
    league_refresh_requested = pyqtSignal()
    team_stats_requested = pyqtSignal(int)
    bref_import_requested = pyqtSignal(str)
    refresh_requested = pyqtSignal()
    settings_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{SETTINGS.app_name} v{SETTINGS.app_version}")
        self.resize(1296, 810)
        self._games: list[GameSummary] = []

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.setCentralWidget(central)

        toolbar = QFrame()
        toolbar.setObjectName('commandBar')
        top = QHBoxLayout(toolbar)
        top.setContentsMargins(16, 10, 16, 10)
        top.setSpacing(8)
        root.addWidget(toolbar)
        self.identity = QStackedWidget()
        self.identity.setFixedSize(44, 44)
        self.brand_logo = QLabel()
        self.brand_logo.setAccessibleName(SETTINGS.app_name)
        self.brand_logo.setToolTip(self.windowTitle())
        self.brand_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        original = QPixmap(str(resource_path("config", "brand_logo.png")))
        if not original.isNull():
            mark = original.copy(108, 438, 362, 364)
            self.setWindowIcon(QIcon(mark))
            pixmap = mark.scaled(120, 120, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
            pixmap.setDevicePixelRatio(3.)
            self.brand_logo.setPixmap(pixmap)
        self.loading_companion = LoadingCompanion()
        self.identity.addWidget(self.brand_logo)
        self.identity.addWidget(self.loading_companion)
        top.addWidget(self.identity)
        brand = QLabel(SETTINGS.app_name)
        brand.setObjectName('wordmark')
        brand.setToolTip(self.windowTitle())
        top.addWidget(brand)
        top.addSpacing(12)
        self.games_sidebar_button = QPushButton()
        self.games_sidebar_button.setObjectName('sidebarToggle')
        self.games_sidebar_button.setCheckable(True)
        self._update_sidebar_label(False)
        top.addWidget(self.games_sidebar_button)
        top.addSpacing(8)
        self.back_button, self.forward_button = QPushButton(), QPushButton()
        for button, label, shortcut, step in ((self.back_button, 'Back', 'Alt+Left', -1),
                                              (self.forward_button, 'Forward', 'Alt+Right', 1)):
            button.setObjectName('historyStep')
            button.setAccessibleName(tr(label))
            button.setToolTip(f'{tr(label)}  ({shortcut})')
            button.setEnabled(False)
            button.clicked.connect(lambda _checked=False, s=step: self._travel(s))
            QShortcut(QKeySequence(shortcut), self).activated.connect(lambda s=step: self._travel(s))
            top.addWidget(button)
        self._history: list[tuple[QWidget, tuple[int, int] | None]] = []
        self._history_at = -1
        self._traveling = self._history_open = False
        self.search = PlayerSearchBox()
        self.search.setObjectName('globalSearch')
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(160)
        self.search_icon = self.search.addAction(QIcon(), QLineEdit.ActionPosition.LeadingPosition)
        self.search_icon.setEnabled(False)
        self._label_search()
        top.addWidget(self.search, 1)
        top.addSpacing(8)
        self.bref_button = QPushButton(tr('Data Sources'))
        self.bref_button.setCheckable(True)
        self.bref_button.setToolTip(tr('View player sources or import a B-Ref file.'))
        self.bref_button.setAccessibleDescription(self.bref_button.toolTip())
        top.addWidget(self.bref_button)
        self.bref_download_button = QPushButton(tr("B-Ref 다운로드"))
        self.bref_download_button.setToolTip(
            tr("Open Baseball-Reference official WAR downloads in your normal browser.")
        )
        self.bref_import_button = QPushButton(tr("B-Ref 파일 가져오기"))
        self.bref_import_button.setToolTip(
            tr("Import an official war_archive ZIP or war_daily_bat/pitch TXT/CSV file.")
        )
        self.refresh_button = QPushButton(tr("새로고침"))
        self.refresh_button.setToolTip(tr("현재 경기와 선택한 선수 데이터를 다시 조회") + '  (F5)')
        self.refresh_shortcut = QShortcut(QKeySequence('F5'), self)
        self.refresh_shortcut.activated.connect(self.refresh_button.click)
        top.addWidget(self.refresh_button)
        self.settings_button = QPushButton(tr("Settings"))
        self.settings_button.setAccessibleName(tr("Settings"))
        self.settings_button.clicked.connect(self.settings_requested)
        top.addWidget(self.settings_button)
        self.search_shortcut = QShortcut(QKeySequence('Ctrl+K'), self)
        self.search_shortcut.activated.connect(self._focus_search)
        self.bref_drawer = SourceGuide(self.bref_download_button, self.bref_import_button)
        self.bref_import_button.setProperty('primary', True)
        self.bref_drawer.hide()
        self.bref_button.toggled.connect(self._toggle_reference)
        root.addWidget(self.bref_drawer)

        splitter = QSplitter()
        splitter.setObjectName('workspaceSplit')
        splitter.setHandleWidth(4)
        self.games_splitter = splitter
        root.addWidget(splitter, 1)

        left = QFrame()
        left.setObjectName('gamesSidebar')
        self.games_sidebar = left
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(14, 10, 12, 12)
        left_layout.setSpacing(8)
        heading = QHBoxLayout()
        self.games_heading = QLabel(tr("Games"))
        self.games_heading.setObjectName('scheduleHeading')
        heading.addWidget(self.games_heading)
        heading.addStretch()
        self.today_button = QPushButton(tr("Today"))
        self.today_button.setObjectName('today')
        heading.addWidget(self.today_button)
        left_layout.addLayout(heading)
        date_row = QHBoxLayout()
        date_row.setSpacing(4)
        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setDisplayFormat('yyyy-MM-dd')
        self.date_edit.setAccessibleName(tr('Game date'))
        self.date_edit.setCalendarPopup(True)
        self.previous_day = QPushButton()
        self.next_day = QPushButton()
        for button, label, delta in ((self.previous_day, 'Previous day', -1), (self.next_day, 'Next day', 1)):
            button.setAccessibleName(tr(label))
            button.setToolTip(tr(label))
            button.setObjectName('stepDay')
            button.clicked.connect(lambda _checked, d=delta: self.date_edit.setDate(self.date_edit.date().addDays(d)))
        date_row.addWidget(self.previous_day)
        date_row.addWidget(self.date_edit, 1)
        date_row.addWidget(self.next_day)
        left_layout.addLayout(date_row)
        self.game_list = QListWidget()
        self.game_list.setObjectName('games')
        self.game_list.setAccessibleName(tr('Games'))
        self.game_list.setMouseTracking(True)
        self.game_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.game_list.setItemDelegate(GameRows(self.game_list))
        self.game_list.setUniformItemSizes(True)
        self.game_list.setCursor(Qt.CursorShape.PointingHandCursor)
        self.no_games = QLabel(tr('No MLB games found for this date'))
        self.no_games.setObjectName('subtitle')
        self.no_games.setWordWrap(True)
        self.no_games.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.no_games.hide()
        QVBoxLayout(self.game_list.viewport()).addWidget(self.no_games)
        left_layout.addWidget(self.game_list, 1)
        splitter.addWidget(left)

        self.tabs = WorkspaceTabs()
        self.tabs.setObjectName('workspace')
        self.tabs.tabBar().setObjectName('sections')
        self.tabs.tabBar().setCursor(Qt.CursorShape.PointingHandCursor)
        self.home_view = HomeView()
        self.game_view = GameView()
        self.replay_view = ReplayView()
        self.lineup_view = LineupView()
        self.player_view = PlayerView()
        self.compare_view = CompareView()
        self.league_view = LeagueView()
        self.strategy_view = StrategyView()
        self.tabs.addTab(self.home_view, tr("Home"))
        self.tabs.addTab(self.game_view, tr("Gameday"))
        self.tabs.addTab(self.replay_view, tr("Replay"))
        self.tabs.addTab(self.lineup_view, tr("Lineups"))
        self.tabs.addTab(self.player_view, tr("Player"))
        self.tabs.addTab(self.compare_view, tr("Compare"))
        self.tabs.addTab(self.league_view, tr("Standings"))
        self.tabs.addTab(self.strategy_view, tr("Strategy Lab"))
        self.tabs.setCurrentWidget(self.home_view)
        for index in range(self.tabs.count()):
            self.tabs.setTabToolTip(index, f"Ctrl+{index + 1}")
            QShortcut(QKeySequence(f"Ctrl+{index + 1}"), self).activated.connect(
                lambda i=index: self.tabs.setCurrentIndex(i))
        self.tabs.currentChanged.connect(self._page_changed)
        self._remember(self.home_view)
        splitter.addWidget(self.tabs)
        splitter.setSizes([330, 1110])
        splitter.setCollapsible(1, False)
        self.games_sidebar_button.toggled.connect(self._toggle_games_sidebar)
        self.refresh_theme_style()

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage(tr("Ready"))

        self.game_list.currentRowChanged.connect(self._on_game_row)
        self.game_list.itemActivated.connect(lambda _item: self.tabs.setCurrentWidget(self.game_view))
        self.date_edit.dateChanged.connect(self._on_date_changed)
        self.today_button.clicked.connect(lambda: self.date_edit.setDate(QDate.currentDate()))
        self.search.search_requested.connect(self.search_requested)
        self.search.player_selected.connect(self.search_player_selected)
        self.game_view.player_selected.connect(self._open_game_player)
        self.game_view.date_focus_requested.connect(self._focus_date)
        self.game_view.clear_game()
        self.lineup_view.clear_game()
        self.lineup_view.player_clicked.connect(self._open_game_player)
        self.league_view.refresh_requested.connect(self.league_refresh_requested)
        self.league_view.team_selected.connect(self.team_stats_requested)
        self.bref_download_button.clicked.connect(self._open_bref_downloads)
        self.bref_import_button.clicked.connect(self._choose_bref_import)
        self.refresh_button.clicked.connect(self.refresh_requested)
        self.compare_view.advanced_compare_requested.connect(self._open_advanced_compare)

        self.home_view.navigate_requested.connect(self._navigate_home)
        self.home_view.game_requested.connect(lambda: self.tabs.setCurrentWidget(self.game_view))
        self.home_view.schedule_changed.connect(self.game_view.set_schedule_state)
        self.home_view.board_game_requested.connect(self._open_board_game)
        self.home_view.replay_requested.connect(lambda: self._open_replay(-1))
        self.home_view.date_requested.connect(self._open_date)
        self.game_view.replay_requested.connect(self._open_replay)
        self.game_view.strategy_requested.connect(self._open_strategy)
        self.replay_view.player_selected.connect(self._open_game_player)
        self.replay_view.strategy_requested.connect(self._open_strategy)
        self.replay_view.game_requested.connect(lambda: self.tabs.setCurrentWidget(self.game_view))
        self.replay_view.date_focus_requested.connect(self._focus_date)
        self.player_view.strategy_requested.connect(self._open_player_strategy)

        from ui.window_sizing import compact_main_window
        compact_main_window(self, 1440, 900)

    # ── Moving between features ─────────────────────────────────────────────
    def _remember(self, page: QWidget, player: tuple[int, int] | None = None) -> None:
        """Browser-style history of pages, including which player was open."""
        if self._traveling:
            return
        entry = page, player
        if self._history_at >= 0 and self._history[self._history_at] == entry:
            return
        if self._history_open and self._history[self._history_at][0] is page:
            self._history[self._history_at] = entry     # Same action: tab, then player.
        else:
            del self._history[self._history_at + 1:]
            self._history.append(entry)
            del self._history[:-60]
            self._history_at = len(self._history) - 1
            self._history_open = True
            QTimer.singleShot(0, self._settle_history)
        self._show_history()

    def _settle_history(self) -> None:
        self._history_open = False

    def _show_history(self) -> None:
        self.back_button.setEnabled(self._history_at > 0)
        self.forward_button.setEnabled(self._history_at < len(self._history) - 1)

    def _player_entry(self) -> tuple[int, int] | None:
        controller = getattr(self, 'controller', None)
        player = getattr(controller, 'selected_player_id', None)
        if player is None:
            return None
        return player, getattr(controller, 'selected_player_season', None) or controller.season

    def _page_changed(self, _index: int) -> None:
        page = self.tabs.currentWidget()
        self._remember(page, self._player_entry() if page is self.player_view else None)

    def _travel(self, step: int) -> None:
        target = self._history_at + step
        if not 0 <= target < len(self._history):
            return
        self._history_at = target
        page, player = self._history[target]
        current = self._player_entry()
        self._traveling = True
        try:
            self.tabs.setCurrentWidget(page)
            if player is not None and player != current and getattr(self, 'controller', None) is not None:
                self.controller.load_player(*player)
        finally:
            self._traveling = False
        self._show_history()

    def _open_board_game(self, game_pk: int) -> None:
        for row, game in enumerate(self._games):
            if game.game_pk == game_pk:
                self.game_list.setCurrentRow(row)
        self.tabs.setCurrentWidget(self.game_view)

    def _open_date(self, date_text: str) -> None:
        day = QDate.fromString(date_text, 'yyyy-MM-dd')
        if day.isValid():
            self.date_edit.setDate(day)

    def _open_replay(self, at_bat: int) -> None:
        self.tabs.setCurrentWidget(self.replay_view)
        if at_bat < 0 or not self.replay_view.select_at_bat(at_bat):
            self.replay_view.start()

    def _open_strategy(self, situation, batter_id: int) -> None:
        self.strategy_view.set_situation(situation, self.game_view._club_codes)
        self.tabs.setCurrentWidget(self.strategy_view)
        controller = getattr(self, 'controller', None)
        if controller is not None and batter_id:
            controller.load_strategy_batter(batter_id, self.game_view.game_season or controller.season)

    def _open_player_strategy(self) -> None:
        bundle = self.player_view.current_bundle
        if bundle is None or bundle.profile.is_pitcher:
            return
        controller = getattr(self, 'controller', None)
        season = bundle.season or getattr(controller, 'selected_player_season', None) or self.date_edit.date().year()
        self.strategy_view.expect_batter(bundle.profile.id)
        self.strategy_view.set_batter(bundle.profile.id, self.player_view.name_label.text(), season, bundle.basic)
        self.tabs.setCurrentWidget(self.strategy_view)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Small windows keep the room for search; the shortcuts still work.
        for button in (self.back_button, self.forward_button):
            button.setVisible(self.width() >= 980)

    def _label_search(self):
        label = tr("Search player (e.g. Judge)")
        self.search.setAccessibleName(label)
        self.search.setPlaceholderText(f'{label}   ·   Ctrl+K')

    def _focus_search(self):
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def _focus_date(self):
        if self.games_sidebar_button.isChecked():
            self.games_sidebar_button.setChecked(False)
        elif not self.games_splitter.sizes()[0]:
            self.games_splitter.setSizes([300, max(1, self.games_splitter.width() - 300)])
        self.date_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def set_request_count(self, count: int) -> None:
        self.loading_companion.set_count(max(0, count))
        self.identity.setCurrentWidget(self.loading_companion if count > 0 else self.brand_logo)

    def refresh_theme_style(self):
        color = tokens_for(active_theme())['--color-text-muted']
        self.search_icon.setIcon(line_icon('search', color))
        for button, glyph in ((self.settings_button, 'settings'), (self.refresh_button, 'refresh'),
                              (self.games_sidebar_button, 'sidebar'), (self.previous_day, 'prev'),
                              (self.back_button, 'back'), (self.forward_button, 'forward'),
                              (self.next_day, 'next'), (self.bref_button, 'up' if self.bref_button.isChecked() else 'down')):
            button.setIcon(line_icon(glyph, color))

    def _toggle_reference(self, expanded: bool):
        color = tokens_for(active_theme())['--color-text-muted']
        self.bref_button.setIcon(line_icon('up' if expanded else 'down', color))
        reveal_height(self.bref_drawer, expanded)

    def _update_sidebar_label(self, hidden: bool):
        text = tr('Show games sidebar' if hidden else 'Hide games sidebar')
        self.games_sidebar_button.setToolTip(text)
        self.games_sidebar_button.setAccessibleName(text)
        self.games_sidebar_button.setAccessibleDescription(tr('Show or hide the dates and games sidebar.'))

    def _toggle_games_sidebar(self, hidden: bool) -> None:
        self._update_sidebar_label(hidden)
        old = getattr(self, '_sidebar_animation', None)
        running = old is not None and old.state() == old.State.Running
        sizes = self.games_splitter.sizes()
        current = sizes[0] if sizes and not self.games_sidebar.isHidden() else 0
        if hidden and current > 0 and not running:
            self._games_sidebar_width = current
        if old is not None:
            old.stop()
            old.deleteLater()
        self._sidebar_animation = None
        if not hidden and self.games_sidebar.isHidden():
            self.games_sidebar.show()
            self.games_splitter.setSizes([0, max(1, self.games_splitter.width())])
        target = 0 if hidden else getattr(self, '_games_sidebar_width', 330)
        if reduced_motion() or not self.isVisible():
            self.games_splitter.setSizes([target, max(1, self.games_splitter.width() - target)])
            self.games_sidebar.setVisible(not hidden)
            return
        animation = QVariantAnimation(self)
        self._sidebar_animation = animation
        animation.setDuration(220)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setStartValue(current)
        animation.setEndValue(target)
        def resize(value):
            width = round(value)
            self.games_splitter.setSizes([width, max(1, self.games_splitter.width() - width)])
        def finish():
            if self._sidebar_animation is animation and self.games_sidebar_button.isChecked():
                self.games_sidebar.hide()
        animation.valueChanged.connect(resize)
        animation.finished.connect(finish)
        animation.start()

    def retranslate(self) -> None:
        for button, label, shortcut in ((self.back_button, 'Back', 'Alt+Left'), (self.forward_button, 'Forward', 'Alt+Right')):
            button.setToolTip(f'{tr(label)}  ({shortcut})')
        self._update_sidebar_label(self.games_sidebar_button.isChecked())
        self._label_search()
        self.games_heading.setText(tr('Games') + (f'  {len(self._games)}' if self._games else ''))
        self.loading_companion.refresh_theme_style()
        self.game_list.viewport().update()
        self.home_view.retranslate()
        self.player_view.portrait.retranslate()

    def _navigate_home(self, destination: str, season: int) -> None:
        controller = getattr(self, 'controller', None)
        if controller is None:
            return
        if destination == 'replay':
            self._open_replay(-1)
            return
        if destination == 'strategy':
            self.tabs.setCurrentWidget(self.strategy_view)
            return
        controller.season = season
        if destination == 'player':
            self.tabs.setCurrentWidget(self.player_view)
            self.search.setFocus()
        elif destination == 'compare':
            self.tabs.setCurrentWidget(self.compare_view)
        elif destination == 'standings':
            already_current = self.tabs.currentWidget() is self.league_view
            self.tabs.setCurrentWidget(self.league_view)
            if already_current or self.league_view.displayed_season == season:
                controller.load_league()
        elif destination == 'race':
            self._open_advanced_compare()
            advanced = getattr(self, '_advanced_compare_window', None)
            if advanced is not None:
                advanced.tabs.setCurrentWidget(advanced.race)

    def set_games(self, games: list[GameSummary], *, preferred_game_pk: int | None = None) -> None:
        current_pk = preferred_game_pk
        scroll = self.game_list.verticalScrollBar().value()
        current_row = self.game_list.currentRow()
        if preferred_game_pk is None and 0 <= current_row < len(self._games):
            current_pk = self._games[current_row].game_pk
        self._games = games
        self.home_view.set_games(games)
        self.no_games.setVisible(not games)
        self.games_heading.setText(tr('Games') + (f'  {len(games)}' if games else ''))
        self.game_list.clear()
        select_row = -1
        for index, game in enumerate(games):
            away_score = "–" if game.away.score is None else str(game.away.score)
            home_score = "–" if game.home.score is None else str(game.home.score)
            inning = f"  {game.inning_state} {game.inning}" if game.inning else ""
            text = (
                f"{game.away.abbreviation or game.away.name} {away_score}\n"
                f"{game.home.abbreviation or game.home.name} {home_score}\n"
                f"{game.detailed_status}{inning}"
            )
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, game)
            item.setToolTip('\n'.join(filter(None, (game.matchup, tr(game.detailed_status) + inning, game.venue))))
            self.game_list.addItem(item)
            if game.game_pk == current_pk:
                select_row = index
        if games:
            if select_row >= 0 or preferred_game_pk is None:
                self.game_list.setCurrentRow(select_row if select_row >= 0 else 0)
            if select_row >= 0:
                if preferred_game_pk is None:
                    self.game_list.verticalScrollBar().setValue(scroll)
                else:
                    self.game_list.scrollToItem(self.game_list.item(select_row))
        else:
            self.home_view.set_game_detail(None)
            self.game_view.clear_game()
            self.replay_view.clear_game()
            self.lineup_view.clear_game()
            self.statusBar().showMessage(tr("No MLB games found for this date"))

    def _open_game_player(self, mlbam_id: int) -> None:
        """Use the displayed game's context rather than the current calendar year."""
        season = self.game_view.game_season or self.date_edit.date().year()
        game_date = QDate.fromString(self.game_view.game_date or '', 'yyyy-MM-dd')
        if game_date.isValid():
            self.date_edit.blockSignals(True)
            self.date_edit.setDate(game_date)
            self.date_edit.blockSignals(False)
        self.tabs.setCurrentWidget(self.player_view)
        self.controller.load_player(mlbam_id, season)

    @property
    def game_detail(self) -> GameDetail | None:
        """The game on screen; None once its date or schedule is gone."""
        return self.replay_view._detail

    def set_game_detail(self, detail: GameDetail) -> None:
        self.game_view.set_game(detail)
        self.replay_view.set_game(detail)
        self.lineup_view.set_game(detail)
        self.home_view.set_game_detail(detail)

    def update_search_results(self, rows: list[dict[str, object]]) -> None:
        self.search.set_results(rows)

    def show_player(self, bundle: PlayerBundle) -> None:
        # Navigation is an explicit selection action, never a worker-completion side effect.
        self.player_view.set_bundle(bundle)
        self.bref_drawer.bind(bundle)
        self.search.update_selected_name(bundle.profile.id, bundle.profile.full_name)

    def show_player_loading(self, player_id: int) -> None:
        self.bref_drawer.bind(None)
        self.player_view.set_loading(player_id)
        self.tabs.setCurrentWidget(self.player_view)
        entry = self._player_entry()
        if entry is not None:
            request = getattr(self.controller, '_player_request_key', None)
            season = request[1] if request and request[0] == player_id and request[1] else entry[1]
            self._remember(self.player_view, (player_id, season))

    def show_error(self, title: str, message: str) -> None:
        QMessageBox.warning(self, tr(title), tr(message))

    def set_busy(self, message: str) -> None:
        self.statusBar().showMessage(tr(message))

    def _open_advanced_compare(self) -> None:
        from ui.advanced_compare_window import AdvancedCompareWindow
        controller = getattr(self, "controller", None)
        if controller is None:
            return
        window = getattr(self, "_advanced_compare_window", None)
        if window is None:
            window = AdvancedCompareWindow(controller.players, controller.season, self)
            self._advanced_compare_window = window
        else:
            window.default_season = controller.season
            try:
                window.retranslate()
            except Exception:
                pass
        window.show()
        window.raise_()
        window.activateWindow()

    def _open_bref_downloads(self) -> None:
        QDesktopServices.openUrl(QUrl("https://www.baseball-reference.com/data/"))

    def _choose_bref_import(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            tr("Import Baseball-Reference WAR data"),
            "",
            "B-Ref WAR files (*.zip *.txt *.csv);;ZIP files (*.zip);;Text/CSV (*.txt *.csv);;All files (*.*)",
        )
        if path:
            self.bref_import_requested.emit(path)

    def _on_game_row(self, row: int) -> None:
        if 0 <= row < len(self._games):
            self.game_selected.emit(self._games[row].game_pk)

    def _on_date_changed(self, qdate: QDate) -> None:
        self.replay_view.clear_game()
        self.date_changed.emit(qdate.toString("yyyy-MM-dd"))

    def begin_shutdown(self) -> None:
        """Stop new work before waiting for existing threads to finish."""
        if getattr(self, "_closing", False):
            return
        self._closing = True
        controller = getattr(self, "controller", None)
        if controller is not None:
            controller.shutdown()
        advanced = getattr(self, "_advanced_compare_window", None)
        if advanced is not None:
            advanced._closing = True
            for race in (advanced.race, advanced.race._demo_window):
                if race is not None:
                    race._image_generation += 1
                    race.cancel()
            advanced.close()
        from workers.qt_worker import TaskThread
        for thread in self.findChildren(TaskThread):
            thread.cancel()

    def _close_when_idle(self) -> None:
        from workers.qt_worker import TaskThread
        if not any(worker.isRunning() for worker in self.findChildren(TaskThread)):
            self.close()

    def closeEvent(self, event) -> None:
        from workers.qt_worker import TaskThread
        self.begin_shutdown()
        # Connect before testing isRunning so a racing finish cannot go unnoticed.
        if not getattr(self, "_waiting_for_threads", False):
            self._waiting_for_threads = True
            for thread in self.findChildren(TaskThread):
                thread.finished.connect(self._close_when_idle)
        if any(worker.isRunning() for worker in self.findChildren(TaskThread)):
            self.setEnabled(False)
            event.ignore()
            return
        super().closeEvent(event)

# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
