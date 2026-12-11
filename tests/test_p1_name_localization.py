from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
import json

from services import player_name_localization as names


def fixture_localizer(tmp_path, rows=None):
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"players": rows or []}), encoding="utf-8")
    return names.PlayerNameLocalizer(seed, tmp_path / "names.json", tmp_path / "override.json")


def test_name_writer_merges_parallel_ids_and_duplicate_locales(tmp_path, monkeypatch):
    loc = fixture_localizer(tmp_path)
    rendezvous = Barrier(4)

    def lookup(pid, name, lang):
        rendezvous.wait(timeout=10)
        return f"{lang}-{pid}", f"fake:{lang}:{pid}"

    monkeypatch.setattr(loc, "_fetch_locale_name", lookup)
    calls = ((55, "ko"), (55, "ko"), (55, "ja"), (99, "ja"))
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        futures = [pool.submit(loc.ensure_official_names, pid, f"Name {pid}", languages=(lang,))
                   for pid, lang in calls]
        for future in futures:
            future.result(timeout=12)
    disk = json.loads(loc.cache_path.read_text(encoding="utf-8"))
    assert disk == loc.cache == {
        "55": {"ko": "ko-55", "ko_source": "fake:ko:55", "ja": "ja-55",
               "ja_source": "fake:ja:55", "en": "Name 55"},
        "99": {"ja": "ja-99", "ja_source": "fake:ja:99", "en": "Name 99"},
    }
    assert not list(tmp_path.glob("*.tmp"))


def test_pair_snapshot_survives_insert_during_iteration(tmp_path, monkeypatch):
    loc = fixture_localizer(tmp_path)
    monkeypatch.setattr(names, "read_preferences", lambda: {"language": "ja"})
    monkeypatch.setattr(loc, "_fetch_locale_name", lambda pid, name, lang: (f"ALT-{pid}", "fake"))
    loc.ensure_official_names(1, "Earlier", languages=("ja",))
    building, resume = Event(), Event()
    original = loc._build_replacement_pairs

    def interleave(*args):
        building.set()
        assert resume.wait(10)
        return original(*args)

    monkeypatch.setattr(loc, "_build_replacement_pairs", interleave)
    with ThreadPoolExecutor(max_workers=1) as pool:
        reader = pool.submit(loc.replacement_pairs)
        assert building.wait(10)
        try:
            loc.ensure_official_names(2, "Later", languages=("ja",))
        finally:
            resume.set()
        old = reader.result(timeout=10)
    assert ("Earlier", "ALT-1") in old and ("Later", "ALT-2") not in old
    assert ("Later", "ALT-2") in loc.replacement_pairs()


def test_ui_can_read_new_locale_while_writer_is_waiting_on_disk(tmp_path, monkeypatch):
    loc = fixture_localizer(tmp_path)
    monkeypatch.setattr(names, "read_preferences", lambda: {"language": "ja"})
    monkeypatch.setattr(loc, "_fetch_locale_name", lambda *a: ("New locale", "fake"))
    disk_entered, stop_wait = Event(), Event()
    real_write = loc._write_snapshot

    def slow_write(snapshot):
        disk_entered.set()
        assert stop_wait.wait(8), "UI waited for disk write"
        real_write(snapshot)

    monkeypatch.setattr(loc, "_write_snapshot", slow_write)
    with ThreadPoolExecutor(max_workers=1) as pool:
        writer = pool.submit(loc.ensure_official_names, 17, "Example", languages=("ja",))
        assert disk_entered.wait(10)
        try:
            assert ("Example", "New locale") in loc.replacement_pairs()
            assert loc.display_name(17, "Example", "ja") == "New locale"
            assert not loc.cache_path.exists()
        finally:
            stop_wait.set()
        writer.result(timeout=10)
    assert json.loads(loc.cache_path.read_text(encoding="utf-8"))["17"]["ja"] == "New locale"


def test_failed_replace_preserves_disk_then_retries_without_refetch(tmp_path, monkeypatch, caplog):
    loc = fixture_localizer(tmp_path)
    calls = []

    def fetch(pid, *_):
        calls.append(pid)
        return f"Locale {pid}", "fake"

    monkeypatch.setattr(loc, "_fetch_locale_name", fetch)
    loc.ensure_official_names(42, "First", languages=("ja",))
    before = loc.cache_path.read_bytes()

    def fail(*args):
        raise PermissionError("fixture locked target")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail)
        loc.ensure_official_names(43, "Second", languages=("ja",))
    assert loc.cache_path.read_bytes() == before
    assert loc.display_name(43, "Second", "ja") == "Locale 43"
    assert not list(tmp_path.glob("*.tmp"))
    assert "will retry" in caplog.text
    loc.ensure_official_names(43, "Second", languages=("ja",))
    assert json.loads(loc.cache_path.read_text(encoding="utf-8")) == loc.cache
    assert set(loc.cache) == {"42", "43"}
    assert calls == [42, 43]


def test_language_and_override_invalidate_pairs_without_losing_original_aliases(tmp_path, monkeypatch):
    loc = fixture_localizer(tmp_path, [{"en": "Example", "ko": "이름", "ja": "仮名", "aliases": ["Alias"]}])
    language = {"language": "ko"}
    monkeypatch.setattr(names, "read_preferences", lambda: language)
    ko = loc.replacement_pairs()
    assert ("Alias", "이름") in ko
    assert ko is loc.replacement_pairs()
    language["language"] = "ja"
    assert ("Alias", "仮名") in loc.replacement_pairs()
    language["language"] = "en"
    assert ("Alias", "Example") in loc.replacement_pairs()
    language["language"] = "ko"
    override = tmp_path / "override.json"
    override.write_text(json.dumps({"players": [{"en": "Example", "ko": "새 표기"}]}), encoding="utf-8")
    assert ("Alias", "새 표기") in loc.replacement_pairs()
    assert loc.display_name(123, "Alias", "ko") == "새 표기"
    override.unlink()
    assert ("Alias", "이름") in loc.replacement_pairs()


def test_widget_localization_is_one_snapshot_and_preserves_ids(tmp_path, monkeypatch):
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import (QApplication, QGroupBox, QLabel, QListWidget,
                                 QPushButton, QTableWidget, QTableWidgetItem)
    app = QApplication.instance() or QApplication([])
    loc = fixture_localizer(tmp_path, [{"en": "Example", "ko": "스타", "aliases": ["EX."]}])
    monkeypatch.setattr(names, "LOCALIZER", loc)
    monkeypatch.setattr(names, "read_preferences", lambda: {"language": "ko"})
    snapshots = []
    lookup = loc.replacement_pairs

    def counted():
        snapshots.append(1)
        return lookup()

    monkeypatch.setattr(loc, "replacement_pairs", counted)
    group = QGroupBox("Example")
    label, button = QLabel("EX.", group), QPushButton("Example", group)
    listing = QListWidget(group)
    listing.addItem("EX.")
    listing.item(0).setData(Qt.ItemDataRole.UserRole, 789)
    table = QTableWidget(1, 2, group)
    for col, pid in enumerate((123, 456)):
        cell = QTableWidgetItem("Example")
        cell.setData(Qt.ItemDataRole.UserRole, pid)
        table.setItem(0, col, cell)
    names._replace_widget_tree(group)
    assert snapshots == [1]
    assert [group.title(), label.text(), button.text(), listing.item(0).text()] == ["스타"] * 4
    assert listing.item(0).data(Qt.ItemDataRole.UserRole) == 789
    assert [(table.item(0, i).text(), table.item(0, i).data(Qt.ItemDataRole.UserRole))
            for i in (0, 1)] == [("스타", 123), ("스타", 456)]
    group.close()



def test_new_official_locale_keeps_current_provider_english_spelling(tmp_path, monkeypatch):
    loc = fixture_localizer(tmp_path)
    loc.cache = {"32": {"en": "Former spelling", "ja": "Existing locale"}}
    monkeypatch.setattr(loc, "_fetch_locale_name", lambda *args: ("새 이름", "https://www.mlb.com/ko/player/current-spelling-32"))
    loc.ensure_official_names(32, "Current spelling", languages=("ko",))
    monkeypatch.setattr(names, "read_preferences", lambda: {"language": "ko"})
    assert ("Current spelling", "새 이름") in loc.replacement_pairs()
    assert loc.cache["32"]["ja"] == "Existing locale"
