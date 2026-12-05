from __future__ import annotations

from config.i18n import tr
from config.paths import resource_path

from PyQt6.QtCore import QDate, QUrl, QStringListModel, QTimer, Qt, pyqtSignal, QVariantAnimation, QEasingCurve
from PyQt6.QtGui import QDesktopServices, QPixmap
from PyQt6.QtWidgets import (
    QCompleter,
    QDateEdit,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config.settings import SETTINGS
from models.game import GameDetail, GameSummary
from models.player import PlayerBundle
from ui.compare_view import CompareView
from ui.game_view import GameView
from ui.home_view import HomeView
from ui.league_view import LeagueView
from ui.lineup_view import LineupView
from ui.player_view import PlayerView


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
        self._search_map: dict[str, int] = {}

        central = QWidget()
        root = QVBoxLayout(central)
        self.setCentralWidget(central)

        top = QHBoxLayout()
        self.brand_logo = QLabel()
        self.brand_logo.setAccessibleName(SETTINGS.app_name)
        self.brand_logo.setToolTip(SETTINGS.app_name)
        self.brand_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        original = QPixmap(str(resource_path("config", "brand_logo.png")))
        if original.isNull():
            self.brand_logo.setText(SETTINGS.app_name)
            self.brand_logo.setObjectName("title")
        else:
            # Display the wordmark region; the supplied square PNG stays unchanged.
            wordmark = original.copy(100, 430, 1056, 380)
            pixmap = wordmark.scaled(360, 130, Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation)
            pixmap.setDevicePixelRatio(2.0)
            self.brand_logo.setPixmap(pixmap)
            self.brand_logo.setFixedSize(192, 76)
            self.brand_logo.setStyleSheet(
                "background-color: #F7F9FC; border: 1px solid #D9E1EC; "
                "border-radius: 10px; padding: 5px;"
            )
        top.addWidget(self.brand_logo)
        top.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search player (e.g. Judge)"))
        self.search.setMinimumWidth(320)
        self.search_model = QStringListModel(self)
        self.completer = QCompleter(self.search_model, self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.search.setCompleter(self.completer)
        top.addWidget(self.search)
        self.bref_download_button = QPushButton(tr("B-Ref 다운로드"))
        self.bref_download_button.setToolTip(
            tr("Open Baseball-Reference official WAR downloads in your normal browser.")
        )
        self.bref_import_button = QPushButton(tr("B-Ref 파일 가져오기"))
        self.bref_import_button.setToolTip(
            tr("Import an official war_archive ZIP or war_daily_bat/pitch TXT/CSV file.")
        )
        self.refresh_button = QPushButton(tr("새로고침"))
        self.refresh_button.setToolTip(tr("현재 경기와 선택한 선수 데이터를 다시 조회"))
        self.settings_button = QPushButton(tr("Settings"))
        self.settings_button.setAccessibleName(tr("Settings"))
        self.settings_button.clicked.connect(self.settings_requested)
        top.addWidget(self.settings_button)
        root.addLayout(top)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self.bref_download_button)
        actions.addWidget(self.bref_import_button)
        actions.addWidget(self.refresh_button)
        self.games_sidebar_button = QPushButton(tr('Hide games sidebar'))
        self.games_sidebar_button.setCheckable(True)
        self.games_sidebar_button.setAccessibleDescription(tr('Show or hide the dates and games sidebar.'))
        actions.addWidget(self.games_sidebar_button)
        root.addLayout(actions)

        splitter = QSplitter()
        self.games_splitter = splitter
        root.addWidget(splitter, 1)

        left = QWidget()
        self.games_sidebar = left
        left_layout = QVBoxLayout(left)
        date_row = QHBoxLayout()
        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setCalendarPopup(True)
        self.today_button = QPushButton(tr("Today"))
        date_row.addWidget(self.date_edit)
        date_row.addWidget(self.today_button)
        left_layout.addLayout(date_row)
        left_layout.addWidget(QLabel(tr("Games")))
        self.game_list = QListWidget()
        left_layout.addWidget(self.game_list, 1)
        splitter.addWidget(left)

        self.tabs = QTabWidget()
        self.home_view = HomeView()
        self.game_view = GameView()
        self.lineup_view = LineupView()
        self.player_view = PlayerView()
        self.compare_view = CompareView()
        self.league_view = LeagueView()
        self.tabs.addTab(self.game_view, tr("Gameday"))
        self.tabs.addTab(self.lineup_view, tr("Lineups"))
        self.tabs.addTab(self.player_view, tr("Player"))
        self.tabs.addTab(self.compare_view, tr("Compare"))
        self.tabs.addTab(self.league_view, tr("Standings"))
        self.tabs.addTab(self.home_view, tr("Home"))
        self.tabs.setCurrentWidget(self.home_view)
        splitter.addWidget(self.tabs)
        splitter.setSizes([330, 1110])
        self.games_sidebar_button.toggled.connect(self._toggle_games_sidebar)

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage(tr("Ready"))

        self.game_list.currentRowChanged.connect(self._on_game_row)
        self.date_edit.dateChanged.connect(self._on_date_changed)
        self.today_button.clicked.connect(lambda: self.date_edit.setDate(QDate.currentDate()))
        self.search.textChanged.connect(self._debounce_search)
        self.completer.activated[str].connect(self._on_completion)
        self.search.returnPressed.connect(self._on_search_enter)
        self.game_view.player_selected.connect(self._open_game_player)
        self.lineup_view.player_clicked.connect(self._open_game_player)
        self.league_view.refresh_requested.connect(self.league_refresh_requested)
        self.league_view.team_selected.connect(self.team_stats_requested)
        self.bref_download_button.clicked.connect(self._open_bref_downloads)
        self.bref_import_button.clicked.connect(self._choose_bref_import)
        self.refresh_button.clicked.connect(self.refresh_requested)
        self.compare_view.advanced_compare_requested.connect(self._open_advanced_compare)

        self.home_view.navigate_requested.connect(self._navigate_home)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(350)
        self._search_timer.timeout.connect(self._emit_search)
        from ui.window_sizing import compact_main_window
        compact_main_window(self, 1440, 900)

    def _toggle_games_sidebar(self, hidden: bool) -> None:
        self.games_sidebar_button.setText(tr('Show games sidebar' if hidden else 'Hide games sidebar'))
        from config.preferences import read_preferences
        from PyQt6.QtWidgets import QApplication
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
        motion = getattr(QApplication.instance(), 'motion_manager', None)
        reduced = motion.reduced_motion() if motion is not None else read_preferences().get('reduce_motion', False)
        if reduced or not self.isVisible():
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
        self.games_sidebar_button.setText(tr('Show games sidebar' if self.games_sidebar_button.isChecked() else 'Hide games sidebar'))
        self.games_sidebar_button.setAccessibleDescription(tr('Show or hide the dates and games sidebar.'))
        self.home_view.retranslate()
        self.player_view.portrait.retranslate()

    def _navigate_home(self, destination: str, season: int) -> None:
        controller = getattr(self, 'controller', None)
        if controller is None:
            return
        controller.season = season
        if destination == 'player':
            self.tabs.setCurrentWidget(self.player_view)
            self.search.setFocus()
        elif destination == 'compare':
            self.tabs.setCurrentWidget(self.compare_view)
        elif destination == 'standings':
            self.tabs.setCurrentWidget(self.league_view)
            controller.load_league()
        elif destination == 'race':
            self._open_advanced_compare()
            advanced = getattr(self, '_advanced_compare_window', None)
            if advanced is not None:
                advanced.tabs.setCurrentWidget(advanced.race)

    def set_games(self, games: list[GameSummary]) -> None:
        current_pk = None
        current_row = self.game_list.currentRow()
        if 0 <= current_row < len(self._games):
            current_pk = self._games[current_row].game_pk
        self._games = games
        self.game_list.clear()
        select_row = -1
        for index, game in enumerate(games):
            away_score = "–" if game.away.score is None else str(game.away.score)
            home_score = "–" if game.home.score is None else str(game.home.score)
            inning = f" | {game.inning_state} {game.inning}" if game.inning else ""
            text = (
                f"{game.matchup}\n"
                f"{game.away.abbreviation or game.away.name} {away_score}   "
                f"{game.home.abbreviation or game.home.name} {home_score}\n"
                f"{game.detailed_status}{inning}"
            )
            item = QListWidgetItem(tr(text))
            item.setToolTip(tr(game.venue))
            self.game_list.addItem(tr(item))
            if game.game_pk == current_pk:
                select_row = index
        if games:
            self.game_list.setCurrentRow(select_row if select_row >= 0 else 0)
        else:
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

    def set_game_detail(self, detail: GameDetail) -> None:
        self.game_view.set_game(detail)
        self.lineup_view.set_game(detail)
        self.home_view.set_game_detail(detail)

    def update_search_results(self, rows: list[dict[str, object]]) -> None:
        self._search_map = {}
        labels: list[str] = []
        for row in rows:
            name = str(row.get("name", ""))
            team = str(row.get("team", ""))
            position = str(row.get("position", ""))
            label = name
            if team or position:
                label = f"{name} — {team} {position}".strip()
            self._search_map[label] = int(row.get("id", 0))
            labels.append(label)
        self.search_model.setStringList(labels)
        if labels and self.search.hasFocus():
            self.completer.complete()

    def show_player(self, bundle: PlayerBundle) -> None:
        self.player_view.set_bundle(bundle)
        self.tabs.setCurrentWidget(self.player_view)

    def show_player_loading(self, player_id: int) -> None:
        self.player_view.set_loading(player_id)
        self.tabs.setCurrentWidget(self.player_view)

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
            "Import Baseball-Reference WAR data",
            "",
            "B-Ref WAR files (*.zip *.txt *.csv);;ZIP files (*.zip);;Text/CSV (*.txt *.csv);;All files (*.*)",
        )
        if path:
            self.bref_import_requested.emit(path)

    def _on_game_row(self, row: int) -> None:
        if 0 <= row < len(self._games):
            self.game_selected.emit(self._games[row].game_pk)

    def _on_date_changed(self, qdate: QDate) -> None:
        self.date_changed.emit(qdate.toString("yyyy-MM-dd"))

    def _debounce_search(self, _text: str) -> None:
        self._search_timer.start()

    def _emit_search(self) -> None:
        text = self.search.text().strip()
        if len(text) >= 2:
            self.search_requested.emit(text)
        else:
            self.update_search_results([])

    def _on_completion(self, label: str) -> None:
        player_id = self._search_map.get(label)
        if player_id:
            self.search_player_selected.emit(player_id)

    def _on_search_enter(self) -> None:
        text = self.search.text().strip().casefold()
        for label, player_id in self._search_map.items():
            if label.casefold().startswith(text):
                self.search_player_selected.emit(player_id)
                return

    def closeEvent(self, event) -> None:
        controller = getattr(self, 'controller', None)
        if controller is not None:
            controller.refresh_timer.stop()
            controller.player_refresh_timer.stop()
            if controller._threads:
                event.ignore()
                QTimer.singleShot(100, self.close)
                return
        advanced = getattr(self, "_advanced_compare_window", None)
        if advanced is not None:
            advanced.race.cancel()
            demo = advanced.race._demo_window
            if demo is not None:
                demo.cancel()
            pending = bool(advanced._threads or advanced.race._workers or advanced.race._image_workers or (demo and demo._workers))
            if pending:
                # Let queued finished signals clean up QThreads without blocking Qt.
                event.ignore()
                QTimer.singleShot(100, self.close)
                return
            advanced.close()
        super().closeEvent(event)

# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
