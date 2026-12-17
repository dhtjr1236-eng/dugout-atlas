"""Source drawer contracts. Deliberately no HTTP, profile or disk access."""
import pytest
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication, QPushButton

from config import i18n
from models.player import PlayerBundle, PlayerProfile
from ui.source_guide import SourceGuide, safe_source_url, source_lines


@pytest.fixture(autouse=True)
def language():
    original = i18n._language
    i18n.set_language("en")
    yield
    i18n.set_language(original)


def test_season_snapshot_uses_source_keys_and_counts_only():
    bundle = PlayerBundle(PlayerProfile(100001, "Test batter", position="OF"), season=2025,
                          basic={"ops": ".745", "plateAppearances": 410},
                          statcast={"xwOBA": .321, "Whiff %": 19.8, "Swings": 657},
                          fangraphs={"fWAR": 0, "wRC+": 112.3, "_source": {"as_of": "2026-01-01T08:09:00Z"}},
                          bref={"bWAR": -1.25, "OPS+": None, "_status": "partial",
                                "_sources": [{"as_of": "2026-03-02T02:00:00+00:00",
                                              "local_file": "private/statistics.csv"}]})
    mlb, savant, fg, br = source_lines(bundle)
    assert mlb.metrics == "OPS 0.745    PA 410" and mlb.url.endswith("/100001")
    assert savant.metrics == "xwOBA 0.321    Whiff 19.8%" and "n=657" in savant.note
    assert fg.metrics == "fWAR 0.00    wRC+ 112" and "season=2025" in fg.url
    assert "2026-01-01" in fg.note
    assert br.metrics == "bWAR -1.25    OPS+ N/A"
    assert "Partial data" in br.note and "File import 2026-03-02" in br.note
    assert "private" not in repr(br)


def test_missing_cannot_masquerade_as_available_or_borrow_other_war():
    bundle = PlayerBundle(PlayerProfile(100002, "Test pitcher", position="SP"), season=2024,
                          basic={"era": "NaN", "gamesPlayed": -4},
                          statcast={"Whiff %": 120, "Swings": 200, "xERA": float("inf")},
                          fangraphs={"fWAR": 3.25, "FIP": 2.13},
                          bref={"_status": "unavailable", "bWAR": 6.5, "ERA+": None,
                                "_sources": [{"url": "file:///private"}]})
    mlb, savant, fg, br = source_lines(bundle)
    assert mlb.metrics == "ERA N/A    G N/A" and "No matching" in mlb.note
    assert savant.metrics == "xERA N/A    Whiff N/A" and "n=" not in savant.note
    assert fg.metrics == "fWAR 3.25    FIP 2.13" and "stats=pit" in fg.url
    assert br.metrics == "bWAR N/A    ERA+ N/A" and "Unavailable" in br.note
    assert br.url.startswith("https://www.baseball-reference.com/")
    bundle.errors.append("statcast: unavailable")
    assert source_lines(bundle)[1].note == "Unavailable"


@pytest.mark.parametrize("bad", [
    "file:///C:/Users/test", "https://baseballsavant.mlb.com.fake.org/",
    "http://www.mlb.com/stats", "https://www.mlb.com@fake.org/", "https://user@www.mlb.com/",
    "https://www.fangraphs.com:8443/", "https://www.mlb.com\\@fake.org", "https://[", None,
])
def test_source_links_are_known_https_origins_only(bad):
    assert safe_source_url(bad) == ""
    good = "https://www.fangraphs.com/leaders/major-league?stats=pit&season=2025"
    assert safe_source_url(good) == good


def test_refresh_clears_previous_player_and_never_opens_links_automatically(monkeypatch):
    app = QApplication.instance() or QApplication([])
    browser = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: browser.append(url.toString()))
    drawer = SourceGuide(QPushButton(), QPushButton())
    try:
        drawer.bind(PlayerBundle(PlayerProfile(100003, "<b>Test</b>", position="RP"), season=2025))
        for language, role in (("ko", "투구"), ("ja", "投球"), ("en", "Pitching")):
            i18n.set_language(language)
            i18n.translate_widgets(drawer)
            assert all(piece in drawer.context.text() for piece in ("2025", role, "MLBAM 100003"))
            assert len(drawer.lines) == 4
        assert not browser
        drawer.fields[0][0].click()
        assert browser == ["https://www.mlb.com/player/100003"]
        drawer.bind(None)
        assert "100003" not in drawer.context.text()
        assert all("100003" not in line.url for line in drawer.lines)
    finally:
        drawer.close()
        drawer.deleteLater()
        app.processEvents()
