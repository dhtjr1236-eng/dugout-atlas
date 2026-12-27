from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Set paths before test collection imports config.settings; never touch real profiles.
_TEST_PROFILE = tempfile.TemporaryDirectory(prefix="dugout-tests-")
for _name in ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
    os.environ[_name] = str(Path(_TEST_PROFILE.name) / _name)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


import pytest

# Isolate legacy QSettings as well as the runtime root before collection imports.
from config import preferences as _preferences

try:
    from PyQt6.QtCore import QSettings
except ModuleNotFoundError as exc:
    if exc.name not in ('PyQt6', 'PyQt6.QtCore'):
        raise
    QSettings = None

if QSettings is not None:
    def _collection_store():
        return QSettings(str(Path(_TEST_PROFILE.name) / "settings.ini"), QSettings.Format.IniFormat)

    _preferences.store = _collection_store
    _collection_settings = _collection_store()
    _collection_settings.setValue("preferences/data_root", str(Path(_TEST_PROFILE.name) / "runtime"))
    _collection_settings.sync()
else:
    _defaults = _preferences.read_preferences()
    _preferences.read_preferences = lambda: {**_defaults, 'data_root': str(Path(_TEST_PROFILE.name) / 'runtime')}


@pytest.fixture(autouse=True)
def _collect_between_tests():
    """The same rule as ui.gui_gc: never free a window inside a Qt callback."""
    import gc
    gc.disable()
    yield
    if QSettings is not None:
        from PyQt6.QtCore import QEvent
        from PyQt6.QtWidgets import QApplication
        if QApplication.instance() is not None and QApplication.topLevelWidgets():
            # A running app finishes deleteLater() before its collection timer.
            # Without an event loop the window would outlive its Python half.
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            gc.collect()


@pytest.fixture(autouse=True)
def _isolated_preferences(tmp_path, monkeypatch):
    if QSettings is None:
        return
    from config import preferences
    monkeypatch.setattr(preferences, "store", lambda: QSettings(str(tmp_path / "preferences.ini"), QSettings.Format.IniFormat))
