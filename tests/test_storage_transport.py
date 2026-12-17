"""Local-only transport, storage and recovery checks. No requests leave the process."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
from unittest.mock import AsyncMock

import pytest
import requests

from cache.json_cache import JsonCache
from config import paths, settings
from database.sqlite_manager import SQLiteManager
from services import base_http as http, bref_local_store
from services.favorites_service import FavoritesService


def test_sync_json_retries_decoding_but_not_client_error(monkeypatch):
    url = "https://statsapi.mlb.com/api/v1/schedule"
    items = iter([(200, b""), (200, b"{}"), (404, b""), (429, b"")])
    events = []

    def get(self, target, **kwargs):
        assert kwargs["stream"] and not kwargs["allow_redirects"]
        assert url == target
        response = requests.Response()
        response.status_code, response._content = next(items)
        response._content_consumed = True
        response.headers["Retry-After"] = "7"
        events.append(response.status_code)
        return response

    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.setattr(http.time, "sleep", lambda *a: None)
    assert http.sync_get_json(url) == {}
    with pytest.raises(http.HttpError) as missing:
        http.sync_get_json(url)
    assert missing.value.status == 404
    with pytest.raises(http.HttpError) as limited:
        http.sync_get_text(url, retries=1)
    assert limited.value.status == 429 and limited.value.retry_after == 7
    assert events == [200, 200, 404, 429]
    assert http._decode_text("José".encode(), "ISO-8859-1") == "José"


def test_async_json_keeps_rate_limit_and_retries_invalid_json(monkeypatch):
    replies = iter([(200, b""), (200, b"{}"), (429, b"")])

    class Session:
        headers = {"Retry-After": "8"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        def get(self, url, **kwargs):
            assert not kwargs["allow_redirects"]
            self.status, self.data = next(replies)
            self.content = self
            return self

        async def iter_chunked(self, size):
            yield self.data

    monkeypatch.setattr(http.aiohttp, "ClientSession", lambda **kwargs: Session())
    monkeypatch.setattr(http.asyncio, "sleep", AsyncMock())
    url = "https://statsapi.mlb.com/api/v1/schedule"
    assert asyncio.run(http.async_get_json(url)) == {}
    with pytest.raises(http.HttpError) as limited:
        asyncio.run(http.async_get_json(url, retries=1))
    assert limited.value.status == 429 and limited.value.retry_after == 8


def test_bounded_provider_routing_and_reading(monkeypatch):
    url = "https://www.mlb.com/en/player/example-1"
    assert http._check(302, {"Location": "/ko/player/example-1"}, url, 0, 100) == url.replace("/en/", "/ko/")
    with pytest.raises(http.HttpError):
        http._check(302, {"Location": "https://www.fangraphs.com/"}, url, 0, 100)
    with pytest.raises(http.HttpError):
        http._check(200, {"Content-Length": "101"}, url, 0, 100)
    monkeypatch.setattr(bref_local_store, "MAX_MEMBER_BYTES", 4)
    assert bref_local_store._bounded_bytes(BytesIO(b"abcd"), 4) == b"abcd"
    for cap in (3, 10):
        with pytest.raises(ValueError, match="size limit"):
            bref_local_store._bounded_bytes(BytesIO(b"abcde"), cap)


def test_parallel_json_and_favorites_keep_valid_complete_records(tmp_path, monkeypatch):
    cache = JsonCache(tmp_path)
    favorites = tmp_path / "favorites.json"

    def update(i):
        cache.set("stats", "same", {"row": i})
        FavoritesService(favorites).toggle_player(i, str(i))

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(update, range(1, 13)))
    assert cache.get("stats", "same", 1)["row"] in range(1, 13)
    assert {r["id"] for r in json.loads(favorites.read_bytes())["players"]} == set(range(1, 13))
    original = favorites.read_bytes()

    def locked(*args):
        raise PermissionError("temporary lock")

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(PermissionError):
        FavoritesService(favorites).toggle_player(13, "thirteen")
    assert favorites.read_bytes() == original
    assert not list(tmp_path.rglob("*.tmp"))


def test_sqlite_corrupt_cache_uses_separate_recovery_database(tmp_path):
    path = tmp_path / "original.sqlite3"
    path.write_bytes(b"not a sqlite database")
    first = SQLiteManager(path)
    assert first.recovered_from == path and first.db_path != path
    first.set_player_stats(1, "example", 2025, "batter", {"HR": 2})
    second = SQLiteManager(path)
    assert second.get_player_stats(1, "example", 2025, "batter", 30) == {"HR": 2}
    assert path.read_bytes() == b"not a sqlite database"
    broken_schema = tmp_path / "broken.sql"
    broken_schema.write_text("NOT SQL", encoding="utf-8")
    with pytest.raises(sqlite3.OperationalError):
        SQLiteManager(tmp_path / "other.sqlite3", broken_schema)
    assert not (tmp_path / "other.recovery.sqlite3").exists()


def test_runtime_root_and_platform_defaults_are_consistent(tmp_path, monkeypatch):
    from config import preferences
    monkeypatch.setattr(preferences, "read_preferences", lambda: {"data_root": str(tmp_path)})
    assert paths.runtime_root() == tmp_path
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "installed"))
    legacy = paths._user_root() / "config/player_names_override.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("{}", encoding="utf-8")
    assert paths.player_override_path(tmp_path) == legacy
    override = tmp_path / "config/player_names_override.json"
    override.parent.mkdir()
    override.write_text("{}", encoding="utf-8")
    assert paths.player_override_path(tmp_path) == override
    monkeypatch.setattr(settings, "RUNTIME_ROOT", tmp_path)
    assert paths.exports_dir() == tmp_path / "exports"
    assert paths.database_dir() == tmp_path / "data"
    assert paths.data_path("config", "names.json", create_parent=False) == tmp_path / "config/names.json"
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(sys, "platform", "darwin")
    assert paths._user_root() == tmp_path / "Library/Application Support/Dugout Atlas"
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert paths._user_root() == tmp_path / "xdg/Dugout Atlas"
