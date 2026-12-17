"""Dugout Atlas 2.0 desktop interactions, isolated by tests/conftest.py."""
from PyQt6.QtCore import QDate, Qt
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication

from config import preferences
from models.game import GameSummary, TeamRef
from ui.main_window import MainWindow
from ui.motion import MotionManager


def test_shell_motion_and_live_preferences(monkeypatch):
    app = QApplication.instance() or QApplication([])
    motion = MotionManager(app)
    monkeypatch.setattr(app, 'motion_manager', motion, raising=False)
    window = MainWindow()
    window.show()
    app.processEvents()
    try:
        assert window.tabs.widget(0) is window.home_view
        drawer = window.bref_drawer
        limit = drawer.maximumHeight()
        window.bref_button.click()
        drawer._reveal_animation.setCurrentTime(70)
        window.bref_button.click()
        window.bref_button.click()
        window.set_request_count(2)
        marker = window.loading_companion
        assert marker.isVisible() and '2' in marker.accessibleName()
        assert marker.animation.state() == marker.animation.State.Running
        preferences.save_preferences({'reduce_motion': True})
        motion.refresh_preferences()
        assert drawer._reveal_animation is None and drawer.isVisible()
        assert drawer.maximumHeight() == limit
        assert marker.animation.state() == marker.animation.State.Stopped and marker.phase == 0
        window.bref_button.click()
        assert drawer.isHidden()
        window.set_request_count(0)
        assert window.brand_logo.isVisible() and not marker.isVisible()
    finally:
        window.close()
        app.removeEventFilter(motion)
        motion.deleteLater()
        window.deleteLater()


def test_schedule_selection_ids_and_empty_state():
    app = QApplication.instance() or QApplication([])
    preferences.save_preferences({'reduce_motion': True})
    window = MainWindow()
    window.show()
    app.processEvents()
    try:
        window.date_edit.setDate(QDate(2026, 1, 1))
        window.previous_day.click()
        assert window.date_edit.date() == QDate(2025, 12, 31)
        window.next_day.click()
        assert window.date_edit.date() == QDate(2026, 1, 1)
        games = [GameSummary(pk, '2026-01-01', 'Scheduled', 'Scheduled',
                             TeamRef(1, 'Away', 'SD', 0), TeamRef(2, 'Home', 'LAD')) for pk in (12, 34)]
        chosen = QSignalSpy(window.game_selected)
        window.set_games(games)
        assert window.game_list.item(0).data(Qt.ItemDataRole.UserRole) == games[0]
        assert 'SD 0' in window.game_list.item(0).text()
        assert 'LAD –' in window.game_list.item(0).text()
        window.game_list.setCurrentRow(1)
        window.set_games(games[::-1])
        assert window.game_list.currentRow() == 0
        assert chosen[-1][0] == 34
        window.set_games([])
        assert not window.game_list.count() and window.no_games.isVisible()
        assert not window.game_view.empty.isHidden()
        window.games_sidebar_button.click()
        window.game_view.date_focus_requested.emit()
        assert window.games_sidebar.isVisible()
    finally:
        window.close()
        window.deleteLater()
