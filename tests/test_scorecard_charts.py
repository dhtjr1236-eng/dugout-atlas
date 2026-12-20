"""Player graphs maintain their data geometry and settle one-shot motion."""
import pytest
from PyQt6.QtWidgets import QApplication, QTabWidget, QWidget
from config.i18n import set_language
from charts.scorecard import ScorecardCanvas, fit_period_ticks, set_period_ticks
from charts.pitcher_charts import run_value, velocity_history, whiff_by_pitch
from models.player import PlayerBundle, PlayerProfile
from ui.player_view import PlayerView


def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("width,language",[(480,"ko"),(670,"ja"),(980,"en")])
def test_main_player_tab_bar_layout(width,language,monkeypatch):
    qt=app()
    monkeypatch.setattr("ui.motion.reduced_motion",lambda:True)
    set_language(language)
    view=PlayerView()
    try:
        view.resize(width,730)
        view.set_bundle(PlayerBundle(PlayerProfile(2,"Pitcher","HOU","SP"),season=2025,
            pitch_table=[{"pitch_type":"FF","Usage %":54.4,"Pitches":435,"Run Value":-1.2,"Whiff %":37.5},
                         {"pitch_type":"SL","Usage %":24.8,"Pitches":198,"Run Value":2.7,"Whiff %":0.0}]))
        view.show()
        for i in [0,1,3]:
            view.chart_tabs.setCurrentIndex(i)
            qt.processEvents()
            canvas=view.chart_tabs.currentWidget().findChild(ScorecardCanvas)
            assert canvas is not None
            canvas.draw()
            ax,=canvas.figure.axes
            gutter = [*ax.get_yticklabels(),*ax.texts]
            assert canvas.height() <= 198
            assert all(canvas.figure.bbox.x0 <= label.get_window_extent().x0
                       and label.get_window_extent().x1 <= canvas.figure.bbox.x1
                       for label in gutter)
            if i!=1: assert ax.get_xlim()==(0,100)
            else: assert [round(p.get_width(),1) for p in ax.patches]==[-1.2,2.7]
    finally:
        view.close()
        qt.processEvents()
        set_language("en")


def test_no_smoothing_and_responsive_tick_budget():
    series=[{"Period":f"2025-04-{i:02d}","Avg Velocity":90+i/10} for i in range(1,15)]
    fig=velocity_history(series)
    ax,=fig.axes
    assert list(ax.lines[0].get_ydata()) == [d["Avg Velocity"] for d in series]
    fit_period_ticks(ax,450)
    few=ax.get_xticklabels()
    fit_period_ticks(ax,980)
    many=ax.get_xticklabels()
    assert len(few)<len(many)<len(series)
    assert many[0].get_text()=="2025-04-01" and many[-1].get_text()=="2025-04-14"
    assert set_period_ticks(ax,["2025-04-01","2025-04-03"])[1]-set_period_ticks(ax,["2025-04-01","2025-04-03"])[0]==2


def test_hidden_reveal_settles_no_replay_and_reduced_motion(monkeypatch):
    qt=app()
    tabs=QTabWidget()
    tabs.addTab(QWidget(),"First")
    bars=ScorecardCanvas(run_value([{"pitch_type":"FF","Run Value":-6},{"pitch_type":"CU","Run Value":2}]))
    tabs.addTab(bars,"Bars")
    monkeypatch.setattr("ui.motion.reduced_motion",lambda:False)
    bars.arm_reveal()
    tabs.resize(700,300);tabs.show();qt.processEvents()
    ax,=bars.figure.axes
    assert bars._score_motion is None and [p.get_width() for p in ax.patches]==[-6,2]
    tabs.setCurrentIndex(1)
    assert bars._score_motion is not None
    limits=ax.get_xlim()
    bars._score_frame(.64)
    assert -6<ax.patches[0].get_width()<0 and 0<ax.patches[1].get_width()<2
    assert ax.get_xlim()==limits
    tabs.setCurrentIndex(0)
    assert bars._score_motion is None and [p.get_width() for p in ax.patches]==[-6,2]
    tabs.setCurrentIndex(1)
    assert bars._score_motion is None
    line=ScorecardCanvas(velocity_history([{"Period":"2025","Avg Velocity":95},{"Period":"2026","Avg Velocity":96}]))
    tabs.addTab(line,"Line")
    line.arm_reveal()
    tabs.setCurrentIndex(2)
    assert line._score_motion is not None
    plotted=line.figure.axes[0].lines[0]
    assert plotted.get_clip_box() is not None
    assert list(plotted.get_ydata())==[95,96]
    line.finish_reveal()
    assert list(plotted.get_ydata())==[95,96]
    monkeypatch.setattr("ui.motion.reduced_motion",lambda:True)
    line.arm_reveal()
    assert line._score_motion is None
    tabs.close()
    qt.processEvents()
