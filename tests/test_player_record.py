"""Player season record tests use only offline, synthetic data."""
from copy import deepcopy

from PyQt6.QtWidgets import QApplication

from config.i18n import set_language, tr, translate_widgets
from models.player import PlayerBundle, PlayerProfile
from ui.player_view import PlayerView
from ui.widgets.player_record import SeasonBook, display_metric, season_lines


def records(bundle):
    return [{row.label: (row.text, row.source) for row in section}
            for section in season_lines(bundle)]


def test_provider_tabs_do_not_substitute_data_or_sum_war():
    hitter = PlayerBundle(
        PlayerProfile(11, "Batter", position="CF"),
        basic={"avg": ".281", "homeRuns": 0, "stolenBases": None},
        fangraphs={"AVG": .285, "HR": 1, "SB": 4, "fWAR": 2.3, "K%": "11.9%"},
        bref={"bWAR": -1.1, "OPS+": 120},
        statcast={"Swings": 1220, "Hard Hit %": 0, "Barrel %": float("nan")},
    )
    original = deepcopy(hitter)
    overview, mlb, fg, bref, savant = records(hitter)
    assert overview["AVG"] == mlb["AVG"] == ("0.281", "MLB.com")
    assert overview["HR"] == ("0", "MLB.com")
    assert overview["SB"] == ("4", "FanGraphs")
    assert fg["AVG"][0] == "0.285" and mlb["SB"][0] == "N/A"
    assert fg["K%"][0] == "11.9%"
    assert fg["fWAR"][0] == "2.30" and bref["bWAR"][0] == "-1.10"
    assert "fWAR" not in bref and "bWAR" not in fg
    assert savant["Swings"][0] == "1,220"
    assert savant["Hard Hit %"][0] == "0.0%" and savant["Barrel %"][0] == "N/A"
    assert hitter == original


def test_two_way_overview_uses_existing_bf_rates_with_verified_fallback():
    twp = PlayerBundle(
        PlayerProfile(12, "Two way", position="TWP"),
        basic={"inningsPitched": "115.2", "strikeOuts": 35, "battersFaced": 100},
        fangraphs={"K%": 33, "BB%": 5.6}, bref={"ERA+": 121}, statcast={"xERA": 3.18},
    )
    overview, _, fg, _, _ = records(twp)
    assert overview["IP"][0] == "115.2"
    assert overview["K%"] == ("35.0%", "MLB · 35/100 BF") and fg["K%"][0] == "33.0%"
    assert overview["BB%"] == ("5.6%", "FanGraphs")
    assert overview["xERA"] == ("3.18", "Baseball Savant")
    assert "OPS+" not in overview
    assert display_metric("IP", "115.3") == "N/A"
    assert all(display_metric(key, bad) == "N/A" for key, bad in (
        ("HR", True), ("HR", -1), ("PA", .25), ("ERA", float("inf")), ("K%", 101)))


def test_source_switch_and_locale_change_use_only_the_bound_snapshot():
    app = QApplication.instance() or QApplication([])
    book = SeasonBook()
    try:
        book.resize(760, 300)
        bundle = PlayerBundle(PlayerProfile(55, "Batter", position="LF"),
                              basic={"avg": .272}, bref={"bWAR": 0}, season=2025)
        book.bind(bundle, 2025)
        app.processEvents()
        assert book.tabs.count() == 5
        assert book.cells[0].value.text() == "0.272"
        book.tabs.setCurrentIndex(3)
        for language in ("ja", "ko", "en"):
            set_language(language)
            translate_widgets(book)
            book.refresh_presentation()
            assert str(bundle.season) in book.scope.text() and tr("Batting") in book.scope.text()
            assert book.cells[0].value.text() == "0.00" and "fWAR" in book.note.text()
            assert book.cells[2].isHidden()
        book.tabs.setCurrentIndex(4)
        assert book.note.text() == tr("No data")
    finally:
        book.close()
        set_language("en")


def test_chart_season_and_profile_season_are_independent(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(PlayerView, "_render_batter_charts", lambda *_: None)
    view = PlayerView()
    try:
        hitter = PlayerBundle(PlayerProfile(5, "Batter", position="CF"),
                              basic={"avg": .301}, history=[{"Season": 2024}],
                              statcast={"Hard Hit %": 42}, season=2025)
        view.set_bundle(hitter)
        assert view.current_trend_season == 2025
        view.trend_season.setCurrentIndex(view.trend_season.findData(2024))
        view.set_chart_statcast(2024, {"Hard Hit %": 10})
        assert view.current_chart_statcast_season == 2024
        assert view.summary_cards[3].value_label.text() == "42.0%"
        assert "2025" in view.analysis_panel.scope.text()
        view.set_bat_tracking_loading(5, 2024)
        assert view.bat_tracking.isHidden()
        view.set_bat_tracking_loading(5, 2025)
        view.set_bat_tracking(5, 2025, {"avg_bat_speed": 71.5})
        assert view.bat_tracking.values["avg_bat_speed"].text() == "71.5 mph"
        view.set_loading(5)
        assert view.analysis_panel.isHidden() and view.bat_tracking.isHidden()
        view.set_bundle(PlayerBundle(hitter.profile, basic={"avg": .295}, season=2024))
        assert view.current_trend_season == 2024
        assert view.analysis_panel.cells[0].value.text() == "0.295"
        assert view.summary_cards[3].value_label.text() == "N/A"
        view.set_bat_tracking(5, 2025, {"avg_bat_speed": 88})
        assert view.bat_tracking.isHidden()
    finally:
        view.close()
        app.processEvents()


def test_source_references_render_only_official_links_and_hide_local_paths():
    app = QApplication.instance() or QApplication([])
    view = PlayerView()
    try:
        bundle = PlayerBundle(PlayerProfile(5, "Batter"), basic={"ops": .840},
                              bref={"_source": {"name": "B-Ref", "url": "file:///secret",
                                                "local_file": "private/path.csv"}},
                              statcast={"_sources": [{"name": "<not markup>",
                                                      "url": "https://mlb.com.fake.site/data"}]})
        view._show_sources(bundle)
        html = view.source_label.text()
        assert html.count("href=") == 1 and "https://www.mlb.com/player/5" in html
        assert "secret" not in html and "private" not in html and "&lt;not markup&gt;" in html
    finally:
        view.close()
        app.processEvents()


def test_partial_mix_does_not_renormalize_or_invent_missing_pitch_usage():
    from ui.widgets.player_record import pitch_distribution

    plot = pitch_distribution([{"pitch_type": "FF", "Usage %": 54.4, "Pitches": 435},
                               {"pitch_type": "SL", "Usage %": None},
                               {"pitch_type": "CH", "Usage %": 0, "Pitches": 0}])
    assert [text.get_text() for text in plot.axes[0].texts] == ["54.4% · n=435", "0.0% · n=0"]
    assert not pitch_distribution([{"pitch_type": "CH", "Usage %": float("inf")}]).axes
    batter = PlayerBundle(PlayerProfile(9, "Test"), bref={"_status": "unavailable", "bWAR": 5})
    assert records(batter)[3]["bWAR"][0] == "N/A"
    assert batter.bref["bWAR"] == 5
