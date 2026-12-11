"""Multilingual identity and the three native Qt search entry points."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from services import player_name_localization as names, player_search as discovery

DET = {"id": 672282, "name": "Reid Detmers", "team": "Los Angeles Angels", "position": "P"}
JUDGE = {"id": 592450, "name": "Aaron Judge", "team": "New York Yankees", "position": "RF"}
LEE = {"id": 808982, "name": "Jung Hoo Lee", "team": "San Francisco Giants", "position": "CF"}
DERIVED_DET = {"en": DET["name"], "ko": "리도 데토마즈", "ko_source": "derived-from-mlb-japan-katakana",
               "ja": "リード デトマーズ", "ja_source": "https://www.mlb.com/ja/player/reid-detmers-672282"}
_CHILD = "DUGOUT_MULTILINGUAL_SEARCH_CHILD"


def localizer(tmp_path, monkeypatch, cache=None, seed=None):
    seed_file = names.SEED_PATH
    if seed is not None:
        seed_file = tmp_path / "seed.json"
        seed_file.write_text(json.dumps({"players": seed}), encoding="utf-8")
    cache_path = tmp_path / "names.json"
    cache_path.write_text(json.dumps(cache or {}), encoding="utf-8")
    local = names.PlayerNameLocalizer(seed_file, cache_path, tmp_path / "override.json")
    monkeypatch.setattr(names, "LOCALIZER", local)
    monkeypatch.setattr(discovery, "_ROSTER_CACHE", {})
    return local


class API:
    base = "https://example.test/api"

    def __init__(self, response=None):
        self.response = response if response is not None else {}
        self.calls = []

    async def search_people(self, text):
        self.calls.append(text)
        return list(self.response.get(text, ()))


def search(api, text):
    return asyncio.run(discovery.search_players(api, text))


@pytest.mark.parametrize("query", ["리드 뎃머스", "리드뎃머스", "뎃머스", "리도 데토마즈", "リード・デトマーズ", "리드 Detmers"])
def test_detmers_aliases_keep_mlbam_and_never_overwrite_user_cache(tmp_path, monkeypatch, query):
    local = localizer(tmp_path, monkeypatch, {"672282": DERIVED_DET})
    before = local.cache_path.read_bytes()
    api = API()
    assert [r["id"] for r in search(api, query)] == [672282]
    assert api.calls == []
    assert local.display_name(672282, DET["name"], "ko") == "리드 뎃머스"
    assert local.display_name(672282, DET["name"], "ja") == DERIVED_DET["ja"]
    assert local.display_name(672282, DET["name"], "en") == DET["name"]
    assert local.cache_path.read_bytes() == before
    # The correction is keyed by verified MLBAM ID, not copied to a same-name collision.
    assert local.display_name(672283, DET["name"], "ko") == DET["name"]


def test_cached_names_extend_search_outside_seed_only_with_id_provenance(tmp_path, monkeypatch):
    local = localizer(tmp_path, monkeypatch, {
        "110001": {"en": "Name One", "ko": "별칭 가나다", "ko_source": "https://www.mlb.com/ko/player/name-one-110001"},
        "110002": {"en": "Name Two", "ko": "별칭 가나다", "ko_source": "https://www.mlb.com/ko/player/name-one-110001"},
        "110003": {"en": "Name Three", "ko": "카나 음역", "ko_source": "derived-from-mlb-japan-katakana",
                   "ja": "カナ", "ja_source": "https://www.mlb.com/ja/player/name-three-110003"},
    }, [])
    api = API()
    assert [r["id"] for r in search(api, "별칭가나다")] == [110001]
    assert [r["id"] for r in search(api, "카나 음역")] == [110003]
    assert local.display_name(110001, "Name One", "ko") == "별칭 가나다"
    assert local.display_name(110002, "Name Two", "ko") == "Name Two"
    assert local.display_name(110003, "Name Three", "ko") == "Name Three"
    assert search(api, "없는별칭") == []
    assert api.calls == []


def test_legacy_alias_preserves_distinct_ids_and_strict_canonical_lookup(tmp_path, monkeypatch):
    localizer(tmp_path, monkeypatch, seed=[{"en": "Will Smith", "ko": "윌 스미스", "aliases": ["윌스미쓰"]}])
    players = [{"id": 11, "name": "Will Smith", "team": "Dodgers"}, {"id": 22, "name": "Will Smith", "team": "Rangers"},
               {"id": 33, "name": "William Smith", "team": "Mets"}]
    api = API({"Will Smith": players})
    rows = search(api, "윌스미쓰")
    assert [r["id"] for r in rows] == [11, 22]
    assert [r["_search_rank"] for r in rows] == [0, 0]
    assert api.calls == ["Will Smith"]


def test_many_legacy_matches_share_roster_not_requests_per_player(tmp_path, monkeypatch):
    localizer(tmp_path, monkeypatch, seed=[
        {"en": "Will Smith", "ko": "윌 스미스"}, {"en": "Joe Smith", "ko": "조 스미스"}
    ])
    calls = []

    async def roster(url, **kwargs):
        calls.append((url, kwargs))
        await asyncio.sleep(0.01)
        return {"people": [
            {"id": 11, "fullName": "Will Smith", "currentTeam": {"name": "Dodgers"}, "primaryPosition": {"abbreviation": "C"}},
            {"id": 22, "fullName": "Joe Smith", "currentTeam": {"name": "Rangers"}, "primaryPosition": {"abbreviation": "P"}},
        ]}

    monkeypatch.setattr(discovery, "async_get_json", roster)
    api = API()

    async def twice():
        return await asyncio.gather(discovery.search_players(api, "스미스"), discovery.search_players(api, "스 미 스"))

    a, b = asyncio.run(twice())
    assert a == b and {r["id"] for r in a} == {11, 22}
    assert next(r for r in a if r["id"] == 11)["team"] == "Dodgers"
    assert search(api, "윌 스미스")[0]["id"] == 11
    assert len(calls) == 1 and api.calls == []


def test_roman_online_and_network_failure_keeps_matching_local_ids(tmp_path, monkeypatch):
    localizer(tmp_path, monkeypatch, {"672282": DERIVED_DET})
    api = API({"detmers": [DET], "José": [{"id": 17, "name": "José Ramírez"}]})
    rows = search(api, "detmers")
    assert rows == [{**DET, "_search_rank": 1}]
    assert api.calls == ["detmers"]

    class Offline:
        async def search_people(self, _text):
            raise OSError("offline")

    assert [r["id"] for r in search(Offline(), "Reid Detmers")] == [672282]


@pytest.mark.parametrize(("pid", "korean", "english"), [
    (694973, "폴 스킨스", "Paul Skenes"), (694819, "제이콥 미즈로우스키", "Jacob Misiorowski"),
    (691406, "주니어 카미네로", "Junior Caminero"), (701762, "닉 커츠", "Nick Kurtz"),
    (694192, "잭슨 추리오", "Jackson Chourio"), (695578, "제임스 우드", "James Wood"),
    (701350, "로만 앤서니", "Roman Anthony"), (695243, "메이슨 밀러", "Mason Miller"),
])
def test_new_curated_mlb_korea_names_have_identity_and_support_offline_search(tmp_path, monkeypatch, pid, korean, english):
    local = localizer(tmp_path, monkeypatch)
    seed, verified, _ = local.search_snapshot()
    assert all(row["en"] != english for row in seed)
    assert verified[pid]["ko_source"].startswith("https://www.mlbkor.com/news/articleView.html?idxno=")
    assert verified[pid]["identity_source"].endswith(f"-{pid}")
    assert local.display_name(pid, english, "ko") == korean
    api = API()
    assert [(r["id"], r["name"]) for r in search(api, korean)] == [(pid, english)]
    assert not api.calls


def test_curated_same_english_name_is_matched_by_id_not_shared_spelling(tmp_path, monkeypatch):
    local = localizer(tmp_path, monkeypatch)
    api = API({"Mason Miller": [{"id": 695243, "name": "Mason Miller"}, {"id": 692223, "name": "Mason Miller"}]})
    assert {r["id"] for r in search(api, "Mason Miller")} == {695243, 692223}
    assert [r["id"] for r in search(api, "메이슨 밀러")] == [695243]
    assert local.display_name(692223, "Mason Miller", "ko") == "Mason Miller"


def test_match_folds_latin_accents_but_keeps_japanese_voicing(tmp_path, monkeypatch):
    localizer(tmp_path, monkeypatch, {
        "110001": {"en": "Voiced Name", "ja": "バラ", "ja_source": "https://www.mlb.com/ja/player/voiced-name-110001"},
        "110002": {"en": "Plain Name", "ja": "ハラ", "ja_source": "https://www.mlb.com/ja/player/plain-name-110002"},
    })
    api = API({"Jose": [{"id": 17, "name": "José Ramírez"}]})
    assert [r["id"] for r in search(api, "ﾊﾞﾗ")] == [110001]
    assert search(api, "Jose")[0]["_search_rank"] == 1


def test_main_installed_native_qt_cases():
    result = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "python_functions=case_*", __file__],
        env={**os.environ, _CHILD: "1"}, capture_output=True, text=True, errors="replace", timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture(scope="module")
def qt_app():
    assert os.environ.get(_CHILD), "isolate main's extension installation"
    import main
    from config.settings import RUNTIME_ROOT, BASE_DIR
    from PyQt6.QtWidgets import QApplication

    assert RUNTIME_ROOT != BASE_DIR

    class Installed(Exception):
        pass

    def stop(_args):
        raise Installed

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("config.logging_config.configure_logging", lambda: None)
        patch.setattr(main, "QApplication", stop)
        with pytest.raises(Installed):
            main.main()
    return QApplication.instance() or QApplication([])


@pytest.fixture
def scene(qt_app, tmp_path, monkeypatch):
    from config import preferences
    from controllers.app_controller import AppController
    from database.sqlite_manager import SQLiteManager
    from ui.main_window import MainWindow

    localizer(tmp_path, monkeypatch, {"672282": DERIVED_DET})
    window = MainWindow()
    controller = AppController(window, SQLiteManager(tmp_path / "search.sqlite3"))
    window.controller = controller
    api = API({"Detmers": [DET], "Reid Detmers": [DET], "Judge": [JUDGE], "Aaron Judge": [JUDGE], "Jung Hoo Lee": [LEE]})
    controller.players.mlb_api = api
    main_jobs = []
    monkeypatch.setattr(controller, "_run", lambda task, done, **kwargs: main_jobs.append((task, done)))
    monkeypatch.setattr(controller, "load_home", lambda: None)
    window.show()
    qt_app.processEvents()
    try:
        yield SimpleNamespace(window=window, controller=controller, jobs=main_jobs, api=api, app=qt_app,
                              language=lambda lang: preferences.save_preferences({"language": lang}))
    finally:
        window.close()
        window.deleteLater()
        qt_app.processEvents()


def _choose_path(scene, surface, monkeypatch):
    from ui.advanced_compare_window import AdvancedCompareWindow

    w = scene.window
    if surface == "main":
        return w, w.search, scene.jobs
    if surface == "compare":
        w.tabs.setCurrentWidget(w.compare_view)
        return w, w.compare_view._searches[0], scene.jobs
    adv = AdvancedCompareWindow(scene.controller.players, 2026, parent=w)
    w._advanced_compare_window = adv
    jobs = []
    monkeypatch.setattr(adv, "_run", lambda task, done, on_error=None: jobs.append((task, done)))
    adv.show()
    return adv, adv.slots[0].edit, jobs


@pytest.mark.parametrize("surface", ["main", "compare", "advanced"])
@pytest.mark.parametrize(("language", "query", "how", "primary", "pid"), [
    ("ko", "Detmers", "mouse", "리드 뎃머스", 672282),
    ("en", "리드뎃머스", "arrow", "Reid Detmers", 672282),
    ("ja", "リード デトマーズ", "plain", "リード デトマーズ", 672282),
    ("ko", "Judge", "early", "애런 저지", 592450),
    ("ja", "이 정후", "early", "李政厚", 808982),
])
def case_search_all_three_native_fields(scene, surface, language, query, how, primary, pid, monkeypatch):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    scene.language(language)
    shell, edit, jobs = _choose_path(scene, surface, monkeypatch)
    shell.activateWindow()
    edit.setFocus()
    scene.app.processEvents()
    assert edit.hasFocus()
    selected = []
    edit.player_selected.connect(selected.append)
    edit.setText(query)
    if how == "early":
        QTest.keyClick(edit, Qt.Key.Key_Return)
    else:
        edit._timer.timeout.emit()  # Same callback as natural debounce, without a sleep.
    task, display = jobs.pop(0)
    display(asyncio.run(task()))
    scene.app.processEvents()
    if how != "early":
        assert edit.text() == query
        popup = edit.completer().popup()
        assert edit.completer().completionCount() == 1 and popup.isVisible()
        assert primary in popup.model().index(0, 0).data(Qt.ItemDataRole.DisplayRole)
        if how == "mouse":
            p = popup.visualRect(popup.model().index(0, 0)).center()
            QTest.mouseClick(popup.viewport(), Qt.MouseButton.LeftButton, pos=p)
        elif how == "arrow":
            QTest.keyClick(popup, Qt.Key.Key_Down)
            QTest.keyClick(popup, Qt.Key.Key_Return)
        else:
            QTest.keyClick(edit, Qt.Key.Key_Return)
        scene.app.processEvents()
    assert selected == [pid]
    assert edit.text() == primary and not edit._timer.isActive()
    assert len(jobs) == 1  # real selection queued one load, not another search


@pytest.mark.parametrize("surface", ["main", "compare", "advanced"])
def case_a_b_a_only_displays_latest_result(scene, surface, monkeypatch):
    view, edit, jobs = _choose_path(scene, surface, monkeypatch)
    view.activateWindow()
    edit.setFocus()

    for query in ("Lee", "Judge", "Lee"):
        edit.setText(query)
        edit._timer.timeout.emit()
    assert len(jobs) == 3
    jobs[0][1]([{"id": 123, "name": "Old Lee"}])
    jobs[1][1]([JUDGE])
    model = edit.completer().model()
    assert model.rowCount() == 0
    jobs[2][1]([LEE])
    assert model.rowCount() == 1 and model.index(0, 0).data(256) == LEE["id"]


def case_compare_selection_display_follows_ui_language(scene):
    from config.i18n import set_language, translate_widgets
    from models.player import PlayerBundle, PlayerProfile

    scene.language("ko")
    bundle = PlayerBundle(PlayerProfile(672282, DET["name"], team=DET["team"], position="P"), basic={"era": "2.10"})
    other = PlayerBundle(PlayerProfile(9, "Another Pitcher", position="P"), basic={"era": "4.10"})
    compare = scene.window.compare_view
    compare.set_player(0, bundle)
    compare.set_player(1, other)
    scene.window.show_player(bundle)
    assert compare._name_labels[0].text() == "리드 뎃머스"
    assert compare.table.horizontalHeaderItem(1).text() == "리드 뎃머스"
    assert scene.window.player_view.name_label.text() == "리드 뎃머스"
    scene.window.player_view.show_preview(2026, bundle, {"MLB": "ok"})
    assert "리드 뎃머스" in scene.window.player_view.preview.text()
    assert bundle.profile.full_name == DET["name"]
    scene.language("en")
    try:
        set_language("en")
        translate_widgets(scene.window)
        assert compare._name_labels[0].text() == DET["name"]
        assert compare.table.horizontalHeaderItem(1).text() == DET["name"]
    finally:
        set_language("ko")


def case_ambiguous_keyboard_preserves_ids_even_when_visible_names_are_identical(scene):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    e = scene.window.search
    e.setFocus()
    scene.app.processEvents()
    e.setText("Smith")
    e._timer.timeout.emit()
    selected = []
    e.player_selected.connect(selected.append)
    scene.jobs[0][1]([{"id": 11, "name": "Will Smith"}, {"id": 22, "name": "Will Smith"}])
    popup = e.completer().popup()
    assert "[MLBAM 11]" in popup.model().index(0, 0).data()
    assert "[MLBAM 22]" in popup.model().index(1, 0).data()
    QTest.keyClick(e, Qt.Key.Key_Return)
    assert selected == []
    QTest.keyClick(popup, Qt.Key.Key_Down)
    QTest.keyClick(popup, Qt.Key.Key_Down)
    QTest.keyClick(popup, Qt.Key.Key_Return)
    scene.app.processEvents()
    assert selected == [22]
