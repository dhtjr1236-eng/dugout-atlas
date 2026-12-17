import asyncio
from io import BytesIO
from PIL import Image
from PyQt6.QtWidgets import QApplication
from models.player import PlayerProfile


def png():
    data = BytesIO()
    Image.new('RGB', (240, 300), 'blue').save(data, format='PNG')
    return data.getvalue()


def test_profile_photo_rejects_stale_player_and_preserves_fallback():
    from ui.components.profile_portrait import ProfilePortrait
    app = QApplication.instance() or QApplication([])
    widget = ProfilePortrait()
    widget.set_profile(PlayerProfile(1, 'A'))
    widget.set_photo(2, png())
    assert widget.photo.isNull()
    widget.set_photo(1, png())
    assert not widget.photo.isNull()
    widget.set_profile(PlayerProfile(2, 'B'))
    assert widget.photo.isNull()
    widget.close()


def test_official_id_download_is_cached_separately(tmp_path, monkeypatch):
    from config import settings
    from services import headshots
    monkeypatch.setattr(settings, 'CACHE_DIR', tmp_path)
    calls = []
    async def fetch(url, **kwargs):
        calls.append(url)
        return png()
    monkeypatch.setattr(headshots, 'async_get_bytes', fetch)
    first = asyncio.run(headshots.load_profile_portrait(123))
    assert first and asyncio.run(headshots.load_profile_portrait(123)) == first
    assert len(calls) == 1 and '/people/123/' in calls[0] and 'w_320' in calls[0]
    assert not (tmp_path / 'headshots' / '123.png').exists()


def test_portrait_download_runs_with_installed_player_season_extension(tmp_path, monkeypatch):
    # The production installer patches classes process-wide. Exercise startup in
    # its own process so unrelated base-controller tests keep their own startup.
    import os
    import subprocess
    import sys
    if os.environ.get('DUGOUT_PHOTO_REGRESSION_CHILD') != '1':
        result = subprocess.run([sys.executable, '-m', 'pytest',
                                 __file__ + '::test_portrait_download_runs_with_installed_player_season_extension',
                                 '-q'], env={**os.environ, 'DUGOUT_PHOTO_REGRESSION_CHILD': '1'},
                                capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
        return
    from services import player_enhancements, headshots
    from ui.main_window import MainWindow
    from controllers.app_controller import AppController
    from database.sqlite_manager import SQLiteManager
    from models.player import PlayerBundle
    app = QApplication.instance() or QApplication([])
    player_enhancements.install_player_enhancements()
    window = MainWindow()
    controller = AppController(window, SQLiteManager(tmp_path / 'test.sqlite3'))
    async def seasons(_player):
        return [2026]
    async def bundle(player, _season):
        return PlayerBundle(PlayerProfile(player, f'Player {player}'))
    downloads = []
    async def portrait(player, *, saved_only=False):
        downloads.append(player)
        return png()
    monkeypatch.setattr(player_enhancements, '_available_player_seasons', seasons)
    monkeypatch.setattr(controller.players, 'get_bundle', bundle)
    monkeypatch.setattr(headshots, 'load_profile_portrait', portrait)
    # Keep this integration test offline and model TaskThread's sync/async contract.
    tracking_requests = []
    def bat_tracking(season, player_id):
        tracking_requests.append((season, player_id))
        return {}
    def run_inline(task, success, **_):
        import inspect
        value = task()
        success(asyncio.run(value) if inspect.isawaitable(value) else value)
    monkeypatch.setattr(controller.bat_tracking, 'fetch_player', bat_tracking)
    monkeypatch.setattr(controller, '_run', run_inline)
    try:
        for player in (677594, 808982):
            controller.load_player(player, 2026)
            assert downloads[-1:] == [player]
            assert tracking_requests[-1:] == [(2026, player)]
            assert not window.player_view.portrait.photo.isNull()
    finally:
        window.close()


def test_saved_photos_do_not_fetch_and_reject_normalized_generic(tmp_path, monkeypatch):
    from hashlib import sha256
    from services import headshots
    from config import settings
    from cache.file_cache import HeadshotCache

    monkeypatch.setattr(settings, 'CACHE_DIR', tmp_path)
    data = png()
    normalized = headshots._profile_photo(data)
    with Image.open(BytesIO(normalized)) as image:
        digest = sha256(image.tobytes()).hexdigest()
    monkeypatch.setattr(headshots, '_PROFILE_PLACEHOLDERS', {digest})
    profile_cache = HeadshotCache(tmp_path / 'portraits')
    profile_cache.write(1, normalized)
    real = BytesIO()
    Image.new('RGBA', (120, 160), 'red').save(real, format='PNG')
    profile_cache.write(2, real.getvalue())
    calls = []

    async def fetch(*args, **kwargs):
        calls.append(args)
        return data

    monkeypatch.setattr(headshots, 'async_get_bytes', fetch)
    race_cache = HeadshotCache(tmp_path)
    assert asyncio.run(headshots.load_profile_portrait(1, saved_only=True)) is None
    assert asyncio.run(headshots.load_headshot(1, race_cache, saved_only=True)) is None
    assert asyncio.run(headshots.load_profile_portrait(2, saved_only=True))
    assert asyncio.run(headshots.load_headshot(2, race_cache, saved_only=True)).shape == (32, 32, 4)
    assert asyncio.run(headshots.load_profile_portrait(3, saved_only=True)) is None
    assert asyncio.run(headshots.load_headshot(3, race_cache, saved_only=True)) is None
    assert asyncio.run(headshots.load_profile_portrait(-1, saved_only=True)) is None
    assert not calls
    assert not race_cache.root.exists()


def test_official_profile_placeholder_cannot_replace_old_real_photo(tmp_path, monkeypatch):
    import os
    from hashlib import sha256
    from services import headshots
    from config import settings
    from cache.file_cache import HeadshotCache

    monkeypatch.setattr(settings, 'CACHE_DIR', tmp_path)
    old_photo = png()
    cache = HeadshotCache(tmp_path / 'portraits')
    cache.write(1, old_photo)
    os.utime(cache.path_for(1), (1, 1))
    placeholder = BytesIO()
    Image.new('RGBA', (320, 480), 'grey').save(placeholder, format='PNG')
    with Image.open(BytesIO(headshots._profile_photo(placeholder.getvalue()))) as image:
        digest = sha256(image.tobytes()).hexdigest()
    monkeypatch.setattr(headshots, '_PROFILE_PLACEHOLDERS', {digest})

    async def fetch(*args, **kwargs):
        return placeholder.getvalue()

    monkeypatch.setattr(headshots, 'async_get_bytes', fetch)
    assert asyncio.run(headshots.load_profile_portrait(1)) == headshots._profile_photo(old_photo)
    assert cache.path_for(1).read_bytes() == old_photo
    assert asyncio.run(headshots.load_profile_portrait(2)) is None
    assert not cache.path_for(2).exists()


def test_settings_switch_rejects_delayed_same_player_and_persists(tmp_path, monkeypatch):
    from PyQt6.QtCore import QObject, QSettings
    from config import preferences
    from controllers.app_controller import AppController
    from database.sqlite_manager import SQLiteManager
    from ui.main_window import MainWindow
    from ui.settings_dialog import SettingsDialog
    from ui.theme_manager import ThemeManager
    from config.settings import THEME_QSS_PATH

    monkeypatch.setattr(preferences, 'store', lambda: QSettings(
        str(tmp_path / 'preferences.ini'), QSettings.Format.IniFormat))
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.theme_manager = ThemeManager(app, THEME_QSS_PATH.read_text())
    window.theme_manager.settings = preferences.store()
    controller = AppController(window, SQLiteManager(tmp_path / 'test.sqlite3'))
    portrait = window.player_view.portrait
    portrait.set_profile(PlayerProfile(123, 'Player'))
    controller.selected_player_id = 123
    results = []
    monkeypatch.setattr(controller, '_run', lambda fn, callback, **kw: results.append(callback))
    controller.load_player_portrait(123)
    worker = QObject()
    controller._portrait_threads.add(worker)
    controller._threads.add(worker)
    try:
        dialog = SettingsDialog(window, controller)
        assert dialog.save_button.isEnabled()
        dialog.portrait_source.setCurrentIndex(dialog.portrait_source.findData('saved'))
        dialog._save()
        assert dialog.result() == dialog.DialogCode.Accepted
        assert preferences.read_preferences()['portrait_source'] == 'saved'
        controller.apply_preferences()
        results[0](png())
        assert portrait.photo.isNull()
        results[1](png())
        assert not portrait.photo.isNull() and portrait.source == 'saved'

        restored = SettingsDialog(window, controller)
        assert restored.portrait_source.currentData() == 'saved'
        restored.portrait_source.setCurrentIndex(restored.portrait_source.findData('mlb'))
        restored._save()
        controller.apply_preferences()
        results[0](png())
        results[1](png())
        assert portrait.photo.isNull()
        results[2](png())
        assert not portrait.photo.isNull() and portrait.source == 'mlb'
        assert preferences.read_preferences()['portrait_source'] == 'mlb'
    finally:
        controller._threads.clear()
        controller._portrait_threads.clear()
        controller.refresh_timer.stop()
        controller.player_refresh_timer.stop()
        window.close()
