"""Player presentation from the production entry point with offline fixture data."""
import os
import subprocess
import sys
from pathlib import Path


def test_installed_player_presentation():
    run = subprocess.run(
        [sys.executable, '-m', 'pytest', '-q', '-s', '--tb=short', '-p', 'no:cacheprovider',
         '-o', 'python_functions=case_*', __file__],
        env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, errors='replace',
        capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout + run.stderr
    print(run.stdout)


def case_actual_player_window(monkeypatch):
    from copy import deepcopy
    import main
    from PyQt6.QtCore import Qt, QTimer
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
    from config.i18n import set_language
    from controllers.app_controller import AppController
    from models.player import PlayerBundle, PlayerProfile
    from services.pitch_analysis import analyze_pitches
    from services.pitch_change import analyze_change
    from tests.test_pitch_analysis import actual
    from tests.test_pitch_change import frame

    outcomes = []
    def offline_start(controller):
        def exercise():
            try:
                run_checks(controller)
                outcomes.append(None)
            except BaseException as exc:
                outcomes.append(exc)
            finally:
                QApplication.instance().quit()
        QTimer.singleShot(0, exercise)

    def run_checks(controller):
        app = QApplication.instance()
        win = controller.window
        set_language('ko')
        panel = win.player_view
        win.tabs.setCurrentWidget(panel)
        win.resize(1280, 800)
        # Synthetic profile (no portrait fetch); real pitch distribution comes from
        # the archived regular-season fixture. No production requests or databases.
        p = PlayerBundle(PlayerProfile(669373, 'Pitcher fixture', position='P'),
                         fangraphs={'fWAR': 0.0}, bref={'bWAR': -1.25})
        b = PlayerBundle(PlayerProfile(2, 'Batter fixture', position='CF'),
                         fangraphs={'fWAR': -2., 'wOBA': .381}, bref={})
        fg, br = deepcopy(p.fangraphs), deepcopy(p.bref)
        win.show_player(p)
        app.motion_manager._reduced = False
        def settle():
            QTest.qWait(80)
        def snap(name, widget):
            directory = os.environ.get('DUGOUT_PLAYER_UI_QA_DIR')
            if directory:
                Path(directory).mkdir(parents=True, exist_ok=True)
                assert widget.grab().save(str(Path(directory) / (name + '.png')))
        a = panel.pitch_analysis
        card = panel.war_card
        button = card.title_label
        settle()
        assert button.objectName() == 'playerWarToggle' and button.isVisible()
        assert (button.text(), card.value_label.text(), card.provider_label.text()) == ('fWAR', '0.000', 'FanGraphs')
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        assert (button.text(), card.value_label.text(), card.provider_label.text()) == ('bWAR', '-1.25', 'Baseball-Reference')
        assert card._fade is not None
        button.setFocus()
        QTest.keyClick(button, Qt.Key.Key_Return)
        QTest.keyClick(button, Qt.Key.Key_Space)
        assert button.hasFocus() and button.text() == 'bWAR'
        fixed_size = card.size()
        for _ in range(60):
            QTest.qWait(25)
            if card._cover is None:
                break
        assert card._cover is None and card.size() == fixed_size
        snap('01-pitcher-bwar', panel.hero)
        assert (fg, br) == (p.fangraphs, p.bref)
        app.motion_manager._reduced = True
        button.click()
        assert card._cover is None and button.text() == 'fWAR'
        button.click()
        panel.set_loading(2)
        assert not button.isEnabled() and card.value_label.text() == '\u2014'
        panel._show_pitcher(p)  # theme refresh while waiting must not rebind stale data
        assert not button.isEnabled() and card.value_label.text() == '\u2014'
        win.show_player(b)
        assert button.isEnabled() and button.text() == 'bWAR' and card.value_label.text() == '\u2014'
        assert 'wOBA  0.381' in card.subtext_label.text()
        button.click()
        assert card.value_label.text() == '-2.00'
        b.fangraphs['fWAR'] = float('inf')
        win.show_player(b)
        assert card.value_label.text() == '\u2014'
        win.show_player(p)
        heights = {}
        for state, action in [('idle', a.reset), ('loading', a.loading), ('failed', a.failed),
                              ('empty', lambda: a.set_result({'season': 2025, 'status':'empty'}))]:
            action()
            settle()
            heights[state] = panel.pitch_analysis_box.height()
            assert not a.canvas.isVisible() and not a.match_canvas.isVisible()
            assert heights[state] < 240 and panel.chart_tabs.height() < 140
        a.tabs.setCurrentWidget(a.change)
        settle()
        assert a.change.load.isVisible() and not a.change.canvas.isVisible()
        assert not a.change.table.isVisible()
        a.change.set_result(analyze_change(frame(), 669373, 2025, '2025-07-01'))
        settle()
        assert a.change.canvas.isVisible() and a.change.table.isVisible() and a.change.samples.isVisible()
        a.change.canvas.draw()  # Test real rendering, not only deferred widget state.
        snap('01b-pitcher-change', a.change.canvas)
        for w in (a.change.canvas, a.change.samples, a.change.help):
            assert 0 <= w.geometry().top() < w.geometry().bottom() < a.change.height()
        a.change.failed()
        settle()
        assert not a.change.canvas.isVisible()
        a.tabs.setCurrentIndex(0)
        a.set_result(analyze_pitches(actual(), 669373, 2025))
        settle()
        heights['profile'] = panel.pitch_analysis_box.height()
        assert a.canvas.isVisible() and 182 <= a.canvas.height() <= 260 and a.profile.rowCount() > 0
        a.canvas.draw()
        page = a.tabs.currentWidget()
        assert a.details_toggle.geometry().bottom() < page.height()
        a.details_toggle.click()
        settle()
        assert a.details.isVisible() and a.details.geometry().bottom() < page.height()
        a.details_toggle.click()
        settle()
        snap('02-pitcher-profile', panel.pitch_analysis_box)
        a.tabs.setCurrentIndex(1)
        settle()
        assert a.match_canvas.isVisible() and a.match_help.geometry().bottom() < a.tabs.currentWidget().height()
        snap('03-pitcher-matchup', panel.pitch_analysis_box)
        win.resize(900, 680)
        settle()
        assert a.match_help.geometry().bottom() < a.tabs.currentWidget().height()
        p.pitch_table = [{'pitch_type':'FF', 'Usage %':70., 'Run Value':0., 'Whiff %':22.},
                         {'pitch_type':'SL', 'Usage %':30., 'Run Value':2., 'Whiff %':30.}]
        win.show_player(p)
        settle()
        assert 156 <= panel.chart_tabs.currentWidget().findChild(
            type(a.canvas), 'playerOverviewChart').height() <= 198
        panel.chart_tabs.setCurrentIndex(2)  # Empty velocity must not reserve space for other tabs
        settle()
        assert panel.chart_tabs.height() < 140
        print('Actual installed-window pitch analysis heights:', heights)
    monkeypatch.setattr(AppController, 'start', offline_start)
    assert main.main() == 0
    assert outcomes
    if outcomes[0] is not None:
        raise outcomes[0]
