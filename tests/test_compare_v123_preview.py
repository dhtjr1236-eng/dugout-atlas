from types import SimpleNamespace
from ui.compare_view import CompareView

def _bundle(pitcher=False): return SimpleNamespace(profile=SimpleNamespace(is_pitcher=pitcher))

def test_hitter_compare_has_sprint_speed_as_27th_metric():
    labels=CompareView._labels_for(_bundle(),_bundle()); assert len(labels)==27; assert labels[26]=="Sprint Speed"

def test_oaa_is_integer_formatted():
    assert CompareView._format_metric("OAA",8.0)=="8"; assert CompareView._format_metric("OAA",-3.0)=="-3"

def test_sprint_speed_has_unit():
    assert CompareView._format_metric("Sprint Speed",29.36)=="29.4 ft/s"

def test_mixed_role_contract_is_unchanged():
    assert CompareView._labels_for(_bundle(False),_bundle(True))==["fWAR","bWAR","BB%","K%","xBA","xSLG","xwOBA"]


def test_league_bars_show_localized_top_share_without_reversing_fill():
    from PyQt6.QtWidgets import QApplication, QProgressBar
    from config.i18n import set_language, translate_widgets
    from models.player import PlayerBundle, PlayerProfile
    from services.compare_league_context import percentile

    app = QApplication.instance() or QApplication([])
    set_language("ko")
    view = CompareView()

    def bars():
        return [
            view.insights.itemAt(index).widget().findChild(QProgressBar)
            for index in range(2, 6)
        ]

    try:
        view.show()
        app.processEvents()
        view.set_player(0, PlayerBundle(PlayerProfile(1, "Example", position="CF")))
        assert bars()[0].text() == "불러오는 중…"
        pop = list(range(1, 151))
        view.set_league_context(0, {
            "AVG": {"value": .275, "percentile": percentile(130, pop)},
            "wRC+": {"value": 150, "percentile": percentile(150, pop)},
            "Sprint Speed": {"value": 24.0, "percentile": 0.0},
            "OAA": {"percentile": None},
        })
        assert [bar.value() for bar in bars()] == [87, 100, 0, 0]
        assert [bar.text() for bar in bars()] == [
            "상위 약 13%", "상위 1% 미만", "상위 약 100%", "데이터 없음",
        ]
        view.hide()
        set_language("en")
        translate_widgets(view)
        assert bars()[0].text() == "Top ~13%"
        set_language("ja")
        translate_widgets(view)
        assert bars()[0].text() == "上位約13%"
    finally:
        view.close()
        set_language("en")
