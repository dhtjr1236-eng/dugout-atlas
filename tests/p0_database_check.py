"""Opt-in migration check. Read the source bytes only, run SQL exclusively on copies."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import tempfile

from database.sqlite_manager import SQLiteManager


def digest(path):
    return sha256(path.read_bytes()).digest()


def snapshot(path):
    with closing(sqlite3.connect(path)) as conn:
        names = ("players", "player_stats", "pitch_stats", "games", "team_cache")
        return {name: sha256(repr(conn.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall()).encode()).digest()
                for name in names}


def test_migrate_copy():
    data = Path(__file__).resolve().parents[1] / "data"
    db = data / "mlb_advanced_gameday.sqlite3"
    files = [db, data / "favorites.json", *[f for f in (data / "bref").rglob("*") if f.is_file()]]
    before = {f: digest(f) for f in files if f.is_file()}
    assert not Path(str(db) + "-wal").exists(), "Use an idle source database"
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp) / "isolated.sqlite"
        copy.write_bytes(db.read_bytes())
        assert digest(copy) == before[db]
        existing = snapshot(copy)
        manager = SQLiteManager(copy)
        manager.initialize()
        assert snapshot(copy) == existing
        with manager.connection() as conn:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            plan = conn.execute("EXPLAIN QUERY PLAN SELECT data_json FROM pitch_snapshots "
                                "WHERE player_id=1 AND season=2025 AND game_type='R' AND version=2").fetchone()[3]
            assert "INDEX" in plan
            print("Migration x2, WAL, integrity, index, five legacy tables unchanged")
    assert {f: digest(f) for f in before} == before
