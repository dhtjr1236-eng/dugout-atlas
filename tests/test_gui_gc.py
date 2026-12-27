import gc
import threading

import pytest
from PyQt6.QtWidgets import QApplication

from ui.gui_gc import GuiGarbageCollector


class Node:
    pass


def cycle(thread_ids):
    node = Node()
    node.self = node
    import weakref
    weakref.finalize(node, lambda: thread_ids.append(threading.get_ident()))


@pytest.fixture
def collector():
    app = QApplication.instance() or QApplication([])
    gc.enable()
    playing = [False]
    found = GuiGarbageCollector(app, lambda: playing[0])
    found.playing = playing
    yield found
    found.stop()
    assert gc.isenabled()


def test_worker_garbage_is_freed_only_on_the_gui_thread(collector):
    freed = []
    worker = threading.Thread(target=lambda: [cycle(freed) for _ in range(5000)])
    worker.start()
    worker.join()
    assert not gc.isenabled() and not freed
    assert collector.check() >= 0
    gc.collect()
    assert len(freed) == 5000 and set(freed) == {threading.get_ident()}


def test_full_collection_waits_for_a_playing_animation(collector, monkeypatch):
    ran = []
    monkeypatch.setattr(gc, "get_count", lambda: (0, 0, 99))
    monkeypatch.setattr(gc, "collect", ran.append)
    collector.playing[0] = True
    collector.check()
    collector.playing[0] = False
    collector.check()
    assert ran == [1, 2]


def test_pending_window_deletion_finishes_before_collection(collector, monkeypatch):
    """The timer may fire before Qt reaches deleteLater(); restyling must stay safe."""
    from PyQt6.QtCore import QEventLoop, QTimer
    from config.settings import THEME_QSS_PATH
    from services.game_replay import build_timeline
    from services.mlb_api import MLBApiService
    from tests.replay_feed import feed
    from ui.main_window import MainWindow
    from ui.theme_manager import ThemeManager

    app = QApplication.instance()
    detail = MLBApiService()._parse_live_game(feed())
    detail.timeline = build_timeline(detail.raw)
    before = len(app.topLevelWidgets())
    loop, left = QEventLoop(), []
    monkeypatch.setattr(gc, "get_count", lambda: (0, 0, 99))
    collector._timer.stop()

    def show_and_drop():
        window = MainWindow()
        window.show()
        window.set_game_detail(detail)
        window.close()
        window.deleteLater()
        # Same pass of the event loop, before the deletion is delivered.
        collect_and_restyle()

    def collect_and_restyle():
        collector.check()
        left.append(len(app.topLevelWidgets()) - before)
        ThemeManager(app, THEME_QSS_PATH.read_text(encoding="utf-8"))
        loop.quit()

    QTimer.singleShot(0, show_and_drop)
    QTimer.singleShot(30_000, loop.quit)
    loop.exec()
    assert left == [0]
