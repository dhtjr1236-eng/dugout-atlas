from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PyQt6.QtCore import QSettings


def store_identity() -> tuple[str, str]:
    from config.paths import app_identity
    app_name = 'Dugout Atlas Dev' if app_identity() == 'dev' else 'Dugout Atlas'
    return ('Dugout Atlas', app_name)


def store() -> QSettings:
    from PyQt6.QtCore import QSettings
    org, app_name = store_identity()
    return QSettings(org, app_name)


def _preference_key(key: str) -> str:
    # Source and installed editions historically use different data locations.
    if key == "data_root":
        from config.paths import is_frozen
        if is_frozen():
            return "preferences/installed_data_root"
    return "preferences/" + key


def read_preferences() -> dict:
    # Non-UI diagnostics and data tools can run without Qt. Never simulate writes.
    try:
        settings = store()
    except ModuleNotFoundError as exc:
        if exc.name not in ("PyQt6", "PyQt6.QtCore"):
            raise
        settings = None

    def value(key, default):
        return default if settings is None else settings.value(key, default)

    def number(key, default, low, high):
        try:
            return max(low, min(high, int(value('preferences/' + key, default))))
        except (TypeError, ValueError):
            return default
    language = str(value('preferences/language', 'ko'))
    portrait_source = str(value('preferences/portrait_source', 'mlb'))
    return {
        'portrait_source': portrait_source if portrait_source in {'mlb', 'saved'} else 'mlb',
        'refresh_seconds': number('refresh_seconds', 30, 15, 3600),
        'player_refresh_seconds': number('player_refresh_seconds', 300, 60, 3600),
        'font_scale': number('font_scale', 100, 80, 160),
        'notifications': str(value('preferences/notifications', True)).lower() in {'true', '1'},
        'reduce_motion': str(value('preferences/reduce_motion', False)).lower() in {'true', '1'},
        'language': language if language in {'en', 'ko', 'ja'} else 'ko',
        'data_root': str(value(_preference_key('data_root'), '') or ''),
    }


def save_preferences(values: dict) -> None:
    from PyQt6.QtCore import QSettings
    settings = store()
    for key, value in values.items():
        settings.setValue(_preference_key(key), value)
    settings.sync()
    if settings.status() != QSettings.Status.NoError:
        import logging
        logging.getLogger(__name__).error('Cannot save application preferences')
        raise OSError('Could not save settings')
