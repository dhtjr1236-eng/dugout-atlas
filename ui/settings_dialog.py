from __future__ import annotations

from config.paths import exports_dir, is_frozen

import json
import sqlite3

from PyQt6.QtCore import QTimer, QUrl, Qt
from PyQt6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (QComboBox, QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox,
    QScrollArea, QTabWidget, QVBoxLayout, QWidget, QPlainTextEdit)

from config.i18n import LANGUAGES, set_language, tr, translate_widgets
from config.preferences import read_preferences, save_preferences
from config.settings import RUNTIME_ROOT
from config.theme_tokens import tokens_for
from services.settings_service import SOURCES, clear_cache, copy_data_location, diagnostics, export_diagnostics
from ui.doctor_panel import DoctorPanel


class SettingsDialog(QDialog):
    def __init__(self, window, controller):
        super().__init__(window)
        self.window, self.controller = window, controller
        self.values = read_preferences()
        self.needs_refresh = False
        self.setWindowTitle(tr('Settings'))
        screen = self.screen().availableGeometry()
        self.resize(min(720, screen.width() - 32), min(630, screen.height() - 64))
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 8, 18, 16)
        tabs = QTabWidget()
        root.addWidget(tabs)
        general = QWidget()
        form = QFormLayout(general)
        form.setContentsMargins(10, 14, 12, 12)
        form.setHorizontalSpacing(24)
        form.setVerticalSpacing(9)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.refresh = self._spin(self.values['refresh_seconds'], 15, 3600)
        self.player_refresh = self._spin(self.values['player_refresh_seconds'], 60, 3600)
        self.notifications = QCheckBox(tr('Game notifications'))
        self.notifications.setChecked(self.values['notifications'])
        self.reduce_motion = QCheckBox(tr('Reduce interface motion'))
        self.reduce_motion.setChecked(self.values['reduce_motion'])
        self.theme = QComboBox()
        for key in ('light', 'dark'):
            self.theme.addItem(tr(key.title()), key)
        self.theme.setCurrentIndex(self.theme.findData(window.theme_manager.current_theme))
        self.accent = QComboBox()
        for key, label in (
            ("blue", tr("Classic Blue")),
            ("gold", tr("Midnight Gold")),
            ("purple", tr("Obsidian Purple")),
            ("magenta", tr("Magenta White")),
            ("emerald", tr("Emerald")),
            ("neon", tr("Neon HUD")),
        ):
            self.accent.addItem(label, key)
        self.accent.setCurrentIndex(self.accent.findData(window.theme_manager.current_accent))
        self._original_theme = window.theme_manager.current_theme
        self._original_accent = window.theme_manager.current_accent
        self._swatches()
        self.theme.currentIndexChanged.connect(self._preview)
        self.accent.currentIndexChanged.connect(self._preview)
        self.font = self._spin(self.values['font_scale'], 80, 160)
        self.font.setSingleStep(10)
        self.language = QComboBox()
        for code, label in LANGUAGES.items():
            self.language.addItem(label, code)
        self.language.setCurrentIndex(self.language.findData(self.values['language']))
        appearance = QLabel(tr('Appearance'))
        appearance.setObjectName('homeSection')
        form.addRow(appearance)
        form.addRow(tr('Theme'), self.theme)
        form.addRow(tr('Accent color / style'), self.accent)
        form.addRow(tr('Font size (%)'), self.font)
        form.addRow(tr('App language'), self.language)
        self.portrait_source = QComboBox()
        self.portrait_source.addItem(tr('Official MLB photos'), 'mlb')
        self.portrait_source.addItem(tr('Saved photos only'), 'saved')
        self.portrait_source.setCurrentIndex(self.portrait_source.findData(self.values['portrait_source']))
        self.portrait_source.setToolTip(tr('Saved photos only uses existing images without downloading. Missing photos use an illustration.'))
        form.addRow(tr('Player photo source'), self.portrait_source)
        form.addRow(self.reduce_motion)
        note = QLabel(tr('Interface labels and built-in explanations switch immediately. Player names, metric abbreviations and provider text are preserved.'))
        note.setWordWrap(True)
        note.setObjectName('subtitle')
        form.addRow(note)
        refresh_heading = QLabel(tr('Refresh'))
        refresh_heading.setObjectName('homeSection')
        form.addRow(refresh_heading)
        form.addRow(tr('Game refresh interval (seconds)'), self.refresh)
        form.addRow(tr('Player refresh interval (seconds)'), self.player_refresh)
        form.addRow(self.notifications)
        tabs.addTab(self._page(general), tr('General'))

        data = QWidget()
        layout = QVBoxLayout(data)
        layout.addWidget(QLabel(tr('Data location')))
        self.location = QLineEdit(str(RUNTIME_ROOT))
        self.location.setReadOnly(True)
        layout.addWidget(self.location)
        row = QHBoxLayout()
        self.choose = QPushButton(tr('Choose folder'))
        self.choose.clicked.connect(self._choose_folder)
        row.addWidget(self.choose)
        open_button = QPushButton(tr('Open folder'))
        open_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(RUNTIME_ROOT))))
        row.addWidget(open_button)
        layout.addLayout(row)
        note = QLabel(tr('User data is stored under LOCALAPPDATA/Dugout Atlas. See the Windows packaging guide for manual migration.') if is_frozen() else tr('Data location changes apply after restarting the app. Existing data will be copied; the old folder is retained.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.clear = QPushButton(tr('Clear cache'))
        self.clear.clicked.connect(self._clear_cache)
        layout.addWidget(self.clear)
        self.export = QPushButton(tr('Export diagnostics'))
        self.export.clicked.connect(self._export)
        layout.addWidget(QLabel(tr('Refresh source')))
        row = QHBoxLayout()
        self.source = QComboBox()
        self.source.addItems(list(SOURCES))
        row.addWidget(self.source)
        self.reload = QPushButton(tr('Refresh now'))
        self.reload.clicked.connect(self._reload_source)
        row.addWidget(self.reload)
        layout.addLayout(row)
        layout.addStretch()
        tabs.addTab(self._page(data), tr('Data'))
        self.doctor_panel = DoctorPanel(
            controller,
            export_button=self.export,
            on_status=lambda text: self.status.setText(text),
            on_needs_refresh=lambda: setattr(self, 'needs_refresh', True),
            parent=self,
        )
        tabs.addTab(self.doctor_panel, tr('Diagnostics'))
        self.status = QLabel('')
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        buttons = QDialogButtonBox()
        self.save_button = buttons.addButton(tr('Save'), QDialogButtonBox.ButtonRole.AcceptRole)
        self.save_button.setProperty('primary', True)
        buttons.addButton(tr('Cancel'), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.guard = QTimer(self)
        self.guard.timeout.connect(self._update_busy)
        self.guard.start(300)
        self._update_busy()

    @staticmethod
    def _page(content):
        # Keep Save and Cancel on screen at 160% or on a notebook display.
        page = QScrollArea()
        page.setWidgetResizable(True)
        page.setFrameShape(QScrollArea.Shape.NoFrame)
        page.setWidget(content)
        return page

    def _swatches(self):
        for index in range(self.accent.count()):
            tokens = tokens_for(self.theme.currentData(), self.accent.itemData(index))
            pixmap = QPixmap(36, 36)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tokens['--color-primary']))
            painter.drawEllipse(4, 4, 28, 28)
            painter.end()
            pixmap.setDevicePixelRatio(2)
            self.accent.setItemIcon(index, QIcon(pixmap))

    def _preview(self):
        self._swatches()
        self.window.theme_manager.set_appearance(self.theme.currentData(), self.accent.currentData())
        if hasattr(self, 'doctor_panel'):
            self.doctor_panel.refresh_report()

    @staticmethod
    def _spin(value, low, high):
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setValue(value)
        return spin

    def _update_busy(self):
        busy = bool(self.controller._threads)
        for button in (self.choose, self.clear, self.export, self.reload):
            button.setEnabled(not busy)
        self.doctor_panel.set_busy(busy)
        self.save_button.setEnabled(not self._save_blocked())
        self.choose.setEnabled(not busy and not is_frozen())
        if self._save_blocked():
            self.status.setText(tr('Waiting for active requests to finish.'))
        elif self.status.text() == tr('Waiting for active requests to finish.'):
            self.status.clear()

    def _choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, tr('Choose folder'), self.location.text())
        if path:
            self.location.setText(path)

    def _clear_cache(self):
        if self.controller._threads:
            return
        answer = QMessageBox.question(self, tr('Clear cache'), tr('Clear downloaded caches? Imported B-Ref files and favorites will be kept.'))
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            clear_cache(self.controller.db)
            self.controller.players.bref._daily_source.clear()
            self.status.setText(tr('Cache cleared.'))
        except (OSError, sqlite3.Error):
            self._failed()

    def _reload_source(self):
        if self.controller._threads:
            return
        try:
            clear_cache(self.controller.db, self.source.currentText())
            if self.source.currentText() == 'Baseball-Reference':
                self.controller.players.bref._daily_source.clear()
            self.needs_refresh = True
            self.status.setText(tr('Source cache cleared. Selected player and game data will refresh after closing Settings.'))
            if self.source.currentText() != 'MLB' and self.controller.selected_player_id is None:
                self.status.setText(tr('No active player: this source will refresh on the next player lookup.'))
        except (OSError, ValueError, sqlite3.Error):
            self._failed()

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, tr('Export diagnostics'), str(exports_dir() / "dugout-atlas-diagnostics.json"), 'JSON (*.json)')
        if path:
            try:
                export_diagnostics(path, self.controller.db, read_preferences())
                self.status.setText(tr('Diagnostics saved.'))
            except (OSError, sqlite3.Error):
                self._failed()

    def _failed(self):
        QMessageBox.warning(self, tr('Settings'), tr('Operation failed. Check folder permissions and try again.'))

    def reject(self) -> None:
        manager = self.window.theme_manager
        if (manager.current_theme, manager.current_accent) != (self._original_theme, self._original_accent):
            manager.set_appearance(self._original_theme, self._original_accent)
        super().reject()

    def _save_blocked(self):
        threads = self.controller._threads
        if self.location.text() != str(RUNTIME_ROOT):
            return bool(threads)
        return bool(threads - self.controller._portrait_threads)

    def _save(self):
        if self._save_blocked():
            return
        values = {
            'portrait_source': self.portrait_source.currentData(),
            'reduce_motion': self.reduce_motion.isChecked(),
            'refresh_seconds': self.refresh.value(),
            'player_refresh_seconds': self.player_refresh.value(),
            'font_scale': self.font.value(), 'notifications': self.notifications.isChecked(),
            'language': self.language.currentData(),
            'data_root': self.values['data_root'],
        }
        try:
            if self.location.text() != str(RUNTIME_ROOT):
                values['data_root'] = copy_data_location(self.location.text(), self.controller.db)
            save_preferences(values)
        except (OSError, ValueError, sqlite3.Error) as exc:
            if isinstance(exc, ValueError):
                QMessageBox.warning(self, tr('Settings'), tr(str(exc)))
            else:
                self._failed()
            return
        manager = self.window.theme_manager
        manager.font_scale = values['font_scale']
        previous_language = str(self.values.get('language', 'en'))
        set_language(values['language'])
        manager.set_appearance(self.theme.currentData(), self.accent.currentData(), save=True)
        self._original_theme = manager.current_theme
        self._original_accent = manager.current_accent
        from PyQt6.QtWidgets import QApplication
        motion = getattr(QApplication.instance(), 'motion_manager', None)
        if motion is not None:
            motion.refresh_preferences()
        for top_level in QApplication.topLevelWidgets():
            translate_widgets(top_level)
            retranslate = getattr(top_level, "retranslate", None)
            if callable(retranslate):
                retranslate()
        if previous_language != values['language']:
            self.needs_refresh = True
        self.window.set_busy(tr('Settings saved.'))
        self.accept()


def open_settings(window, controller):
    controller.refresh_timer.stop()
    controller.player_refresh_timer.stop()
    dialog = SettingsDialog(window, controller)
    try:
        dialog.exec()
    finally:
        controller.apply_preferences()
        if dialog.needs_refresh:
            controller._refresh_requested()
        dialog.deleteLater()
