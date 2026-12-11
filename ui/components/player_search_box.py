# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
"""Shared result model for the main, compare and advanced compare search boxes."""
from __future__ import annotations

from PyQt6.QtCore import QModelIndex, QSignalBlocker, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QStandardItem, QStandardItemModel
from PyQt6.QtWidgets import QCompleter, QLineEdit

from config.i18n import tr
from services.player_name_localization import localized_player_name
from services.player_search import player_id
from services.team_localization import localized_team_name

_ID = Qt.ItemDataRole.UserRole


class _ResultCompleter(QCompleter):
    def pathFromIndex(self, index: QModelIndex) -> str:
        # The Qt line-edit completion hook must not replace a user's query with the
        # rendered label (and thus enqueue a second network lookup on activation).
        return self.widget().text()


class PlayerSearchBox(QLineEdit):
    search_requested = pyqtSignal(str)
    player_selected = pyqtSignal(int)

    def __init__(self, debounce_ms=350):
        super().__init__()
        self.setPlaceholderText(tr("Search player (e.g. Judge)"))
        self.query_version = 0
        self._sent = None
        self._pending_enter = False
        self._rows = {}
        self._selected = None
        self._activating = 0
        self._model = QStandardItemModel(self)
        self._completer = _ResultCompleter(self._model, self)
        self._completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.setCompleter(self._completer)
        self._completer.activated[QModelIndex].connect(self._activate)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(debounce_ms)
        self._timer.timeout.connect(self._request)
        self._activation_timer = QTimer(self)
        self._activation_timer.setSingleShot(True)
        self._activation_timer.timeout.connect(self._finish_activation)
        self.textChanged.connect(self._changed)
        self.returnPressed.connect(self._enter)

    def query(self):
        return self.text().strip()

    def _clear_rows(self):
        self._rows.clear()
        self._completer.popup().hide()
        self._model.clear()

    def _invalidate(self):
        self.query_version += 1
        self._sent = None
        self._pending_enter = False
        self._timer.stop()
        self._activation_timer.stop()
        self._activating = 0
        self._clear_rows()

    def _changed(self, _text):
        self._invalidate()
        self._selected = None
        if 2 <= len(self.query()) <= 128:
            self._timer.start()

    def _request(self):
        q = self.query()
        if self._selected is None and self._sent != self.query_version and 2 <= len(q) <= 128:
            self._sent = self.query_version
            self.search_requested.emit(q)

    def _enter(self):
        if self._activating:
            return
        if self._rows:
            pid = self._unambiguous()
            if pid:
                self._choose(pid)
            else:
                self._show_candidates()
        elif self._selected is None:
            self._pending_enter = True
            self._timer.stop()
            self._request()

    def _unambiguous(self):
        if len(self._rows) == 1:
            return next(iter(self._rows))
        exact = [pid for pid, row in self._rows.items() if row.get("_search_rank") == 0]
        return exact[0] if len(exact) == 1 else 0

    def _activate(self, index):
        pid = player_id(index.data(_ID))
        if pid in self._rows:
            # QCompleter emits the label signal after the index signal. Let its
            # line-edit hook finish before replacing the query with the chosen name.
            self._activating = pid
            self._activation_timer.start(0)

    def _finish_activation(self):
        self._choose(self._activating)

    def _choose(self, pid):
        row = self._rows.get(pid)
        if row is None:
            return
        self._invalidate()
        self._selected = row
        self._show_selected()
        self.player_selected.emit(pid)

    def _show_selected(self):
        if self._selected is not None:
            row = self._selected
            with QSignalBlocker(self):
                self.setText(localized_player_name(row["id"], row["name"]))

    def update_selected_name(self, pid, english):
        if self._selected is not None and self._selected["id"] == pid:
            self._selected = {**self._selected, "name": english}
            self._show_selected()

    def reset_candidates(self):
        """Discard a removed comparison slot, including any pending network result."""
        self._invalidate()
        self._selected = None
        with QSignalBlocker(self):
            self.clear()

    def set_results(self, rows):
        self._clear_rows()
        for row in rows:
            pid = player_id(row.get("id"))
            name = str(row.get("name") or "").strip()
            if pid and name:
                self._rows.setdefault(pid, {**row, "id": pid, "name": name})
        self._rebuild_model()
        if not self._rows:
            self._sent = None  # Enter can retry a failed lookup or an empty result.
        enter, self._pending_enter = self._pending_enter, False
        if self.hasFocus() and enter and (pid := self._unambiguous()):
            self._choose(pid)
        elif self.hasFocus():
            self._show_candidates()

    def _rebuild_model(self):
        labelled = []
        for pid, row in self._rows.items():
            english = row["name"]
            local = localized_player_name(pid, english)
            label = f"{local} · {english}" if local != english else english
            team = localized_team_name(None, str(row.get("team") or ""))
            detail = " ".join(part for part in (team, str(row.get("position") or "")) if part)
            labelled.append((f"{label} — {detail}" if detail else label, pid))
        counts = {}
        for label, _pid in labelled:
            counts[label] = counts.get(label, 0) + 1
        self._model.clear()
        for label, pid in labelled:
            item = QStandardItem(f"{label} [MLBAM {pid}]" if counts[label] > 1 else label)
            item.setData(pid, _ID)
            self._model.appendRow(item)

    def _show_candidates(self):
        if self._rows:
            self._completer.setCompletionPrefix("")
            self._completer.complete()
            self._completer.popup().setCurrentIndex(QModelIndex())

    def refresh_presentation(self):
        if self._selected is not None:
            self._show_selected()
        elif self._rows:
            self._completer.popup().hide()
            self._rebuild_model()
