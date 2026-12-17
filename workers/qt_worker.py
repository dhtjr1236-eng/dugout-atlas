from __future__ import annotations

import asyncio
import inspect
import traceback
from threading import Event, Lock
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QThread, pyqtSignal


class TaskThread(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, task: Callable[[], Any], parent: object | None = None) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self.task = task

        self.cancelled = Event()
        self._task_lock = Lock()
        self._async_task: asyncio.Task | None = None

    def cancel(self) -> None:
        """Stop pending async I/O; let any running synchronous call return safely."""
        self.cancelled.set()
        with self._task_lock:
            task = self._async_task
            if task is not None:
                task.get_loop().call_soon_threadsafe(task.cancel)

    async def _await_result(self, result: Any) -> Any:
        with self._task_lock:
            task = self._async_task = asyncio.ensure_future(result)
            if self.cancelled.is_set():
                task.cancel()
        try:
            return await task
        finally:
            # Clear before asyncio.run closes the event loop.
            with self._task_lock:
                self._async_task = None

    def run(self) -> None:
        if self.cancelled.is_set():
            return
        try:
            result = self.task()
            if inspect.isawaitable(result):
                result = asyncio.run(self._await_result(result))
            if not self.cancelled.is_set():
                self.succeeded.emit(result)
        except asyncio.CancelledError:
            if not self.cancelled.is_set():
                self.failed.emit(traceback.format_exc())
        except Exception:
            if not self.cancelled.is_set():
                self.failed.emit(traceback.format_exc())
