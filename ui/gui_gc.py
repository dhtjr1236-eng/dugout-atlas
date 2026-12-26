"""Collect Python reference cycles only between Qt events, on the GUI thread.

Automatic collection can start inside any Python callback: while Qt restyles
or paints a list of widgets, or in a worker thread that is parsing data. If it
then frees a closed window, Qt continues with a dangling pointer and the whole
process ends with an access violation. A timer has neither problem.
"""
from __future__ import annotations

import gc
from collections.abc import Callable

from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QTimer


class GuiGarbageCollector(QObject):
    INTERVAL_MS = 1000

    def __init__(self, parent: QObject, animating: Callable[[], bool] | None = None) -> None:
        super().__init__(parent)
        self.animating = animating
        self._thresholds = gc.get_threshold()
        self._was_enabled = gc.isenabled()
        gc.disable()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.check)
        self._timer.start(self.INTERVAL_MS)

    def check(self) -> int:
        """Run the oldest generation that is due; return it, or -1."""
        counts = gc.get_count()
        due = next((g for g in (2, 1, 0) if counts[g] > self._thresholds[g]), -1)
        if due == 2 and self.animating is not None and self.animating():
            due = 1             # A full pass may take a frame or two; wait for the play to end.
        if due >= 0:
            # Finish pending deleteLater() calls first: collecting only the
            # Python half of such a window leaves Qt with freed table items.
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            gc.collect(due)
        return due

    def stop(self) -> None:
        self._timer.stop()
        if self._was_enabled:
            gc.enable()
