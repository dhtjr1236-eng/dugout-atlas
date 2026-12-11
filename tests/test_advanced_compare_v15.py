from __future__ import annotations

import csv

from services.advanced_compare_service import percentile

def test_advanced_compare_percentile() -> None:
    assert percentile(3.0,[1.0,2.0,3.0,4.0]) == 75.0
    assert percentile(None,[1.0]) is None


def test_independent_seasons_and_race_guard(monkeypatch):
    from types import SimpleNamespace
    from PyQt6.QtWidgets import QApplication
    from models.player import PlayerBundle, PlayerProfile
    from ui.advanced_compare_window import AdvancedCompareWindow

    app = QApplication.instance() or QApplication([])
    window = AdvancedCompareWindow(SimpleNamespace(fangraphs=SimpleNamespace(db=SimpleNamespace())), 2026)
    pending = []
    monkeypatch.setattr(window, '_run', lambda task, success, on_error=None: pending.append((task, success)))
    monkeypatch.setattr(window.service, 'core_metrics', lambda bundle: {'OPS': bundle.basic.get('ops')})
    calls = []
    monkeypatch.setattr(window.service, 'statcast_percentiles', lambda bundle, season: calls.append((bundle.profile.id, season)) or {})
    try:
        window._load_slot(0, 1)
        window.slots[0].season.setValue(2025)
        window._load_slot(1, 2)
        assert not window.tabs.isTabEnabled(1)
        pending[0][1](PlayerBundle(PlayerProfile(1, 'old')))
        assert window.slots[0].bundle is None
        pending[1][1](PlayerBundle(PlayerProfile(1, 'Julio'), basic={'ops': .8}))
        pending[2][1](PlayerBundle(PlayerProfile(2, 'Lee'), basic={'ops': .9}))
        assert (1, 2025) in calls and (2, 2026) in calls
        assert '2025' in window.core_table.horizontalHeaderItem(1).text()
        assert '2026' in window.core_table.horizontalHeaderItem(2).text()
        window.slots[0].season.setValue(2026)
        assert window.tabs.isTabEnabled(1)
        assert window.slots[0].bundle is None
        pending[-1][1](PlayerBundle(PlayerProfile(1, 'Julio')))
        assert window.slots[0].bundle.profile.id == 1
    finally:
        window.close()
        app.processEvents()


def test_third_player_appears_in_race_and_mismatched_season_disables_tab(monkeypatch):
    from types import SimpleNamespace
    from PyQt6.QtWidgets import QApplication
    from models.player import PlayerBundle, PlayerProfile
    from ui.advanced_compare_window import AdvancedCompareWindow

    app = QApplication.instance() or QApplication([])
    window = AdvancedCompareWindow(SimpleNamespace(fangraphs=SimpleNamespace(db=SimpleNamespace())), 2025)
    pending = []
    monkeypatch.setattr(window, '_run', lambda task, success, on_error=None: pending.append(success))
    monkeypatch.setattr(window.service, 'core_metrics', lambda bundle: {'OPS': bundle.basic.get('ops')})
    monkeypatch.setattr(window.service, 'statcast_percentiles', lambda bundle, season: {})
    try:
        window._add_slot()
        for index in range(3):
            window._load_slot(index, index + 1)
            pending[-1](PlayerBundle(PlayerProfile(index + 1, f'Player {index + 1}'), basic={'ops': .8 + index / 10}))
        assert len(window.race.players) == 3
        assert window.tabs.isTabEnabled(1)
        assert window.core_table.columnCount() == 4
        window.slots[2].season.setValue(2024)
        assert not window.tabs.isTabEnabled(1)
        assert window.race.players == []
        pending[-1](PlayerBundle(PlayerProfile(3, 'Player 3')))
        assert not window.tabs.isTabEnabled(1)
        window.slots[2].season.setValue(2025)
        pending[-1](PlayerBundle(PlayerProfile(3, 'Player 3'), basic={'ops': 1.0}))
        assert window.tabs.isTabEnabled(1) and len(window.race.players) == 3
        window._add_slot()
        window.slots[3].season.setValue(2023)
        window._load_slot(3, 4)
        pending[-1](PlayerBundle(PlayerProfile(4, 'Player 4'), basic={'ops': .7}))
        assert window.tabs.isTabEnabled(1) and len(window.race.players) == 3
        assert window.core_table.columnCount() == 5
        window._load_slot(2, 5)
        stale = pending[-1]
        window.slots[2].clear_button.click()
        stale(PlayerBundle(PlayerProfile(5, 'Late response')))
        assert window.slots[2].bundle is None and window.slots[2].player_id is None
        assert len(window.race.players) == 2
        assert window.tabs.isTabEnabled(1)
    finally:
        window.close()
        app.processEvents()


def test_export_comparison_csv_uses_loaded_players_and_their_seasons(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from PyQt6.QtWidgets import QApplication, QFileDialog
    from models.player import PlayerBundle, PlayerProfile
    from ui.advanced_compare_window import AdvancedCompareWindow

    app = QApplication.instance() or QApplication([])
    window = AdvancedCompareWindow(SimpleNamespace(fangraphs=SimpleNamespace(db=SimpleNamespace())), 2025)
    window._add_slot()
    target = tmp_path / '비교.csv'
    monkeypatch.setattr(QFileDialog, 'exec', lambda _dialog: 1)
    monkeypatch.setattr(QFileDialog, 'selectedFiles', lambda _dialog: [str(target)])
    monkeypatch.setattr(window.service, 'statcast_percentiles',
                        lambda bundle, season: {'OPS': 88.6} if season == 2025 else {})
    try:
        assert not window.csv_button.isEnabled()
        window.slots[2].season.setValue(2024)
        window._loaded(0, PlayerBundle(PlayerProfile(1, '테스트, 선수'), basic={'ops': 0.91}))
        window._loaded(2, PlayerBundle(PlayerProfile(3, '=example')))
        assert window.csv_button.isEnabled()
        window.csv_button.click()
        for thread in list(window._threads):
            assert thread.wait(5000)
        app.processEvents()
        assert target.read_bytes().startswith(b'\xef\xbb\xbf')
        with target.open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream))
        ops = {(row['mlbam_id'], row['section']): row for row in rows if row['metric'] == 'OPS'}
        assert ops['1', 'basic']['player'] == '테스트, 선수'
        assert ops['1', 'basic']['value'] == '0.910'
        assert ops['3', 'basic']['player'] == "'=example"
        assert ops['3', 'basic']['season'] == '2024'
        assert ops['3', 'basic']['value'] == ''
        assert ops['1', 'statcast_percentile']['value'] == '89'
        assert ops['3', 'statcast_percentile']['value'] == ''

        monkeypatch.setattr(window.service, 'statcast_percentiles', lambda _bundle, _season: {})
        window._render()
        assert window.stat_table.rowCount() == 0
        window._clear_slot(0)
        assert not window.csv_button.isEnabled()
    finally:
        window.close()
        app.processEvents()


def test_reload_recovers_one_failed_statcast_population(monkeypatch):
    import asyncio
    from collections import Counter
    from types import SimpleNamespace

    import pandas as pd
    from PyQt6.QtWidgets import QApplication

    from models.player import PlayerBundle, PlayerProfile
    from services.advanced_compare_service import CONTACT_URL, EXPECTED_URL, SPRINT_SPEED_URL
    from ui.advanced_compare_window import AdvancedCompareWindow

    calls = Counter()

    def savant_csv(url, params, *, fallback):
        calls[url] += 1
        if url == EXPECTED_URL:
            return pd.DataFrame({"est_ba": [0.240, 0.280]})
        if url == CONTACT_URL:
            return pd.DataFrame()  # Complete request, but genuinely no data.
        assert url == SPRINT_SPEED_URL
        if calls[url] == 1:
            raise TimeoutError("simulated one-off timeout")
        return pd.DataFrame({"sprint_speed": [25.0, 28.0, 30.0]})

    bundle = PlayerBundle(
        PlayerProfile(1, "Runner"),
        statcast={"xBA": 0.260, "Average Exit Velocity": 90.0, "Sprint Speed Value": 28.0},
    )

    async def load_bundle(player_id, season):
        assert (player_id, season) == (1, 2026)
        return bundle

    app = QApplication.instance() or QApplication([])
    window = AdvancedCompareWindow(
        SimpleNamespace(
            fangraphs=SimpleNamespace(db=SimpleNamespace(), _fetch_api=lambda *_: pd.DataFrame()),
            statcast=SimpleNamespace(_savant_csv=savant_csv),
            get_bundle=load_bundle,
        ),
        2026,
    )
    pending = []
    monkeypatch.setattr(window, "_run", lambda task, success, on_error=None: pending.append((task, success)))

    def finish_load():
        task, success = pending.pop(0)
        success(asyncio.run(task()))

    try:
        window._load_slot(0, 1)
        finish_load()
        assert window.service.core_metrics(bundle)["Sprint Speed"] == 28.0
        assert window.service.statcast_percentiles(bundle, 2026) == {"xBA": 50.0}

        window._reload_selected()
        finish_load()
        assert round(window.service.statcast_percentiles(bundle, 2026)["Sprint Speed"], 6) == 66.666667
        assert window.service.statcast_percentiles(bundle, 2026)["xBA"] == 50.0
        assert calls == Counter({EXPECTED_URL: 1, CONTACT_URL: 1, SPRINT_SPEED_URL: 2})
    finally:
        window.close()
        app.processEvents()


def test_search_ignores_late_response_when_query_repeated(monkeypatch):
    from types import SimpleNamespace

    from PyQt6.QtWidgets import QApplication

    from ui.advanced_compare_window import AdvancedCompareWindow

    app = QApplication.instance() or QApplication([])
    window = AdvancedCompareWindow(SimpleNamespace(fangraphs=SimpleNamespace(db=SimpleNamespace())), 2026)
    pending = []
    monkeypatch.setattr(window, "_run", lambda _task, success, on_error=None: pending.append(success))
    slot = window.slots[0]
    try:
        slot.edit.setText("Lee")
        window._search(0)
        slot.edit.setText("Judge")
        slot.edit.setText("Lee")
        # A response from before the edit is stale even before debounce fires.
        pending[0]([{"id": 1, "name": "Old Lee"}])
        assert slot.edit.completer().model().rowCount() == 0

        window._search(0)
        window._search(0)
        pending[2]([{"id": 2, "name": "New Lee"}])
        pending[1]([{"id": 1, "name": "Old Lee"}])
        from PyQt6.QtCore import Qt

        model = slot.edit.completer().model()
        assert model.rowCount() == 1
        assert model.index(0, 0).data(Qt.ItemDataRole.UserRole) == 2
    finally:
        window.close()
        app.processEvents()


def test_pitcher_bars_use_fangraphs_season_fallback(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    import pandas as pd
    import pytest
    from PyQt6.QtWidgets import QApplication

    from models.player import PlayerBundle, PlayerProfile
    from services.fangraphs_service import FanGraphsService
    from ui.advanced_compare_window import AdvancedCompareWindow, VALUE_ROLE

    db = SimpleNamespace(
        get_player_stats=lambda *args: None,
        set_player_stats=lambda *args: None,
    )
    fangraphs = FanGraphsService(db)
    population = pd.DataFrame({
        "IDfg": [101, 102, 103],
        "Name": ["Pitcher A", "Pitcher B", "Pitcher C"],
        "ERA": [2.0, 3.0, 4.0],
        "WAR": [3.0, 2.0, 1.0],
        "K%": ["30%", "25%", "20%"],
    })
    monkeypatch.setattr(fangraphs, "_fangraphs_id", lambda player_id: player_id - 100)
    monkeypatch.setattr(fangraphs, "_fetch_api",
                        lambda *args: pd.DataFrame())
    fallback_calls = []

    def pitching_stats(start, end, *, qual, ind):
        fallback_calls.append((start, end, qual, ind))
        return population

    monkeypatch.setattr(fangraphs, "_pybaseball",
                        lambda: SimpleNamespace(pitching_stats=pitching_stats))

    async def get_bundle(player_id, season):
        profile = PlayerProfile(player_id, "Pitcher A" if player_id == 201 else "Pitcher B",
                                position="SP")
        return PlayerBundle(profile, fangraphs=raw_stats[player_id])

    raw_stats = {pid: fangraphs.get_pitcher(pid, name, 2025)
                 for pid, name in [(201, "Pitcher A"), (202, "Pitcher B")]}
    app = QApplication.instance() or QApplication([])
    window = AdvancedCompareWindow(SimpleNamespace(fangraphs=fangraphs, get_bundle=get_bundle), 2025)

    def render():
        for i, player_id in enumerate((201, 202)):
            window.slots[i].bundle = asyncio.run(window.service.load(player_id, 2025))
        window._render()
        row = next(i for i in range(window.core_table.rowCount())
                   if window.core_table.item(i, 0).text() == "ERA")
        return window.core_table.item(row, 2)

    try:
        era = render()
        assert float(era.text()) == 3.0
        assert era.data(VALUE_ROLE) == pytest.approx(200 / 3)
        assert window.service.core_percentiles(window.slots[1].bundle, 2025)["K%"] == pytest.approx(200 / 3)
        assert fallback_calls == [(2025, 2025, 0, 1)] * 3
        render()
        assert len(fallback_calls) == 3

        # Previously available raw stats remain visible if neither population path works.
        population = pd.DataFrame()
        window.service._core_cache.clear()
        era = render()
        assert float(era.text()) == 3.0
        assert era.data(VALUE_ROLE) is None
        assert (2025, True) not in window.service._core_cache
    finally:
        window.close()
        app.processEvents()


def test_compare_uses_available_value_when_preferred_source_is_missing():
    from types import SimpleNamespace

    from PyQt6.QtWidgets import QApplication

    from models.player import PlayerBundle, PlayerProfile
    from ui.advanced_compare_window import AdvancedCompareWindow

    app = QApplication.instance() or QApplication([])
    window = AdvancedCompareWindow(SimpleNamespace(fangraphs=SimpleNamespace(db=SimpleNamespace())), 2025)
    batter = PlayerBundle(
        PlayerProfile(1, 'Batter'),
        basic={'ops': None, 'avg': '—', 'obp': '0.000', 'slg': None},
        fangraphs={'OPS': .910, 'AVG': .280, 'OBP': .350},
        statcast={'Sprint Speed Value': float('nan'), 'Sprint Speed': 26.4},
    )
    pitcher = PlayerBundle(
        PlayerProfile(2, 'Pitcher', position='P'),
        basic={'era': '0.00', 'whip': '1.10'},
        fangraphs={'ERA': None, 'WHIP': ''},
    )
    try:
        window._loaded(0, batter)
        window._loaded(1, pitcher)
        for label, column, value in (
            ('OPS', 1, '0.910'), ('AVG', 1, '0.280'),
            ('OBP', 1, '0.000'), ('ERA', 2, '0.00'), ('WHIP', 2, '1.10'),
        ):
            row = next(i for i in range(window.core_table.rowCount())
                       if window.core_table.item(i, 0).text() == label)
            assert window.core_table.item(row, column).text() == value

        rows = list(csv.DictReader(window._comparison_csv_contents().decode('utf-8-sig').splitlines()))
        values = {(r['mlbam_id'], r['metric']): r['value'] for r in rows if r['section'] == 'basic'}
        assert values['1', 'Sprint Speed'] == '26.40'
        assert values['1', 'SLG'] == ''
        assert values['2', 'WHIP'] == '1.10'
    finally:
        window.close()
        app.processEvents()
