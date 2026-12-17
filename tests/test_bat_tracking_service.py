from types import SimpleNamespace

import pytest

from controllers.app_controller import AppController
from services import provider_cache
from services import bat_tracking_service as tracking

CSV = (
    '\ufeff"id","name","swings_competitive","avg_bat_speed","hard_swing_rate",'
    '"squared_up_per_bat_contact","squared_up_per_swing","blast_per_swing","swing_length"\n'
    '519317,"Stanton, Giancarlo",159,79.380018994,0.937106918,0.297029703,0.188679245,0.13836478,8.460681006\n'
    '691406,"Caminero, Junior",1164,79.318785747,0,0,NaN,1.1,\n'
)


def test_savant_snapshot_mlbam_units_missing_values_and_single_download(monkeypatch):
    calls = []
    def query(url, *, params, **_):
        calls.append((url, params))
        return CSV
    monkeypatch.setattr(tracking, "sync_get_text", query)
    service = tracking.BatTrackingService()
    stanton = service.fetch_player(2026, 519317)
    assert stanton["avg_bat_speed"] == pytest.approx(79.380018994)
    assert stanton["swing_length"] == pytest.approx(8.460681006)
    assert stanton["fast_swing_rate"] == pytest.approx(93.7106918)
    assert stanton["squared_up_per_contact"] == pytest.approx(29.7029703)
    assert stanton["squared_up_per_swing"] == pytest.approx(18.8679245)
    assert stanton["blast_rate_swing"] == pytest.approx(13.836478)
    assert stanton["competitive_swings"] == 159
    assert "2026" in stanton["source_url"]
    assert stanton["fetched_at"].endswith("+00:00")
    stanton["avg_bat_speed"] = 0
    assert service.fetch_player(2026, 519317)["avg_bat_speed"] > 0
    caminero = service.fetch_player(2026, 691406)
    assert caminero["fast_swing_rate"] == 0
    assert caminero["swing_length"] is None
    assert caminero["squared_up_per_swing"] is None
    assert caminero["blast_rate_swing"] is None
    assert service.fetch_player(2026, 123) == {}
    assert service.fetch_player(2022, 519317) == {}
    assert len(calls) == 1
    assert calls[0] == (tracking.URL, {"seasonStart": 2026, "seasonEnd": 2026,
                                     "type": "batter", "minSwings": 1, "gameType": "R", "csv": "true"})
    with provider_cache.refresh("Savant"):
        pass
    service.fetch_player(2026, 519317)
    assert len(calls) == 2


def test_parse_duplicate_and_bad_schema():
    rows = tracking._parse_csv(CSV + CSV.splitlines()[1] + "\n")
    assert 519317 not in rows
    assert 691406 in rows
    with pytest.raises(ValueError):
        tracking._parse_csv("<html>Savant is unavailable</html>")


def test_lookup_ignores_a_b_a_stale_results_and_supports_two_way():
    deliveries = []
    requests = []
    view = SimpleNamespace(
        set_bat_tracking_loading=lambda *args: deliveries.append(("loading", args)),
        set_bat_tracking=lambda *args, **kwargs: deliveries.append(("result", args, kwargs)),
    )
    owner = SimpleNamespace(window=SimpleNamespace(player_view=view), selected_player_id=1,
                            _player_generation=1, bat_tracking=SimpleNamespace(),
                            _run_latest=lambda *args: requests.append(args))
    twp = SimpleNamespace(id=1, is_pitcher=True, position="TWP")
    AppController._load_bat_tracking(owner, twp, 2026, 1)
    owner._player_generation = 3
    AppController._load_bat_tracking(owner, twp, 2026, 3)
    requests[0][3]({"avg_bat_speed": 10})
    requests[1][3]({"avg_bat_speed": 76})
    assert len(deliveries) == 3
    assert deliveries[-1] == ("result", (1, 2026, {"avg_bat_speed": 76}), {"failed": False})
    with provider_cache.refresh("Savant"):
        pass
    requests[1][4]("stale failure")
    assert len(deliveries) == 3
    AppController._load_bat_tracking(owner, SimpleNamespace(id=1, is_pitcher=True, position="P"), 2026, 3)
    assert len(requests) == 2
