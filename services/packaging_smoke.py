"""Opt-in, offline frozen-app check with isolated settings and user data."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import sys
import traceback


class PackagingSmoke:
    def __init__(self, argv):
        from PyQt6.QtCore import QSettings
        index = argv.index('--self-test')
        if index + 1 >= len(argv):
            raise ValueError('--self-test requires an absolute report.json path')
        self.report = Path(argv[index + 1])
        if not self.report.is_absolute():
            raise ValueError('Use an absolute report path')
        self.report.parent.mkdir(parents=True, exist_ok=True)
        self.runtime = self.report.parent / 'isolated-runtime'
        self.runtime.mkdir(exist_ok=True)
        os.environ['LOCALAPPDATA'] = str(self.runtime)
        os.environ['MPLCONFIGDIR'] = str(self.runtime / 'matplotlib')
        from config import preferences
        preferences.store = lambda: QSettings(str(self.runtime / 'preferences.ini'), QSettings.Format.IniFormat)
        settings = preferences.store()
        settings.setValue('preferences/data_root', str(self.runtime / 'Dugout Atlas'))
        settings.setValue('preferences/reduce_motion', True)
        settings.sync()

    def check(self, app, window, controller, db):
        result = {'ok': False, 'frozen': bool(getattr(sys, 'frozen', False)), 'checks': []}
        advanced = None
        try:
            from PyQt6.QtCore import Qt
            from PyQt6.QtGui import QContextMenuEvent
            from config.paths import resource_path
            from config.settings import SETTINGS, DB_PATH
            from models.player import PlayerBundle, PlayerProfile
            from services.home_service import HomeSnapshot
            from services.season_race import SeasonAxis, Point
            from charts import ModernSplineChart
            from ui.components import StatCard, BaseballDiamondWidget
            result['version'] = SETTINGS.app_version
            assert result['version'] == app.applicationVersion()
            assert window.windowTitle().endswith(f"v{result['version']}")
            for name in ('config/translations.json', 'config/theme.qss', 'config/brand_logo.png', 'config/player_names_verified.json',
                         'config/chevron_up.svg', 'config/chevron_down.svg', 'database/schema.sql'):
                assert resource_path(name).is_file(), name
            assert DB_PATH.resolve().is_relative_to(self.runtime.resolve()), str(DB_PATH)
            with db.connection() as connection:
                assert connection.execute('SELECT 1').fetchone()[0] == 1
            result['checks'].append('resources and isolated SQLite')
            from services.bref_service import BaseballReferenceService
            tables = BaseballReferenceService._tables_from_html(
                '<html><body><!--<table><tr><th>WAR</th></tr>'
                '<tr><td>2.5</td></tr></table>--></body></html>')
            assert len(tables) == 1 and float(tables[0].iloc[0]['WAR']) == 2.5
            result['checks'].append('Baseball-Reference comment table via lxml')
            if app.platformName() == 'offscreen' and sys.platform == 'win32':
                # Qt's offscreen plugin can start without the Windows font database.
                from PyQt6.QtGui import QFontDatabase
                for filename in ('segoeui.ttf', 'segoeuib.ttf', 'seguisb.ttf', 'malgun.ttf',
                                 'malgunbd.ttf', 'meiryo.ttc', 'YuGothM.ttc'):
                    font = Path(os.environ['SystemRoot']) / 'Fonts' / filename
                    if font.exists():
                        QFontDatabase.addApplicationFont(str(font))
            window.theme_manager.set_accent('neon')
            for theme in ('light', 'dark'):
                window.theme_manager.apply(theme, animate=False)
                app.processEvents()
            result['checks'].append('light/dark neon theme')
            window.tabs.setCurrentWidget(window.game_view)
            assert window.game_view.objectName() == 'gamedayPage'
            assert 'QWidget#gamedayPage QLabel' in app.styleSheet()
            app.processEvents()
            if not window.grab().save(str(self.report.with_name('gameday.png'))):
                raise RuntimeError('Could not capture Gameday')
            result['checks'].append('scoped Gameday card surfaces')

            player = window.player_view
            window.show_player_loading(100001)
            window.show_player(PlayerBundle(PlayerProfile(100001, 'Packaging Test Pitcher', position='SP'),
                                            fangraphs={'fWAR': 0.0}, bref={'bWAR': -0.75}))
            app.processEvents()
            assert player.pitch_analysis.isVisible() and player.pitch_analysis.canvas.isHidden()
            card = player.war_card
            toggle = card.title_label
            assert toggle.isVisible() and toggle.isEnabled()
            assert toggle.text() == 'fWAR' and float(card.value_label.text()) == 0
            toggle.click()
            assert toggle.text() == 'bWAR' and float(card.value_label.text()) == -0.75
            assert card.provider_label.text() == 'Baseball-Reference'
            app.processEvents()
            if not window.grab().save(str(self.report.with_name('player-bwar.png'))):
                raise RuntimeError('Could not capture the bWAR view')
            toggle.click()
            assert toggle.text() == 'fWAR' and float(card.value_label.text()) == 0
            assert card.provider_label.text() == 'FanGraphs'
            result['checks'].append('compact pitcher analysis and bidirectional WAR display')

            window.bref_button.click()
            app.processEvents()
            guide = window.bref_drawer
            assert guide.isVisible() and window.bref_import_button.isVisible()
            assert [line.name for line in guide.lines] == [
                'MLB.com', 'Baseball Savant', 'FanGraphs', 'Baseball-Reference']
            assert 'fWAR 0.00' in guide.lines[2].metrics and 'bWAR -0.75' in guide.lines[3].metrics
            if not window.grab().save(str(self.report.with_name('sources.png'))):
                raise RuntimeError('Could not capture the data sources drawer')
            window.bref_button.click()
            app.processEvents()
            result['checks'].append('four independent sources and B-Ref import controls')

            league = window.league_view
            league.team_players_requested.disconnect(controller.load_team_players)
            league.rank_history_requested.disconnect(controller.load_team_rank_history)
            league.ranked_game_requested.disconnect(controller.open_ranked_game)
            league.set_standings([{"team_id":117,"team":"Houston Astros","wins":88}],2024)
            controller.season = 2024
            window.tabs.setCurrentWidget(league)
            app.processEvents()
            table = league.standings_table
            pos = table.visualItemRect(table.item(0,0)).center()
            app.sendEvent(table.viewport(),QContextMenuEvent(QContextMenuEvent.Reason.Mouse,pos,
                                                              table.viewport().mapToGlobal(pos)))
            board = league._rank_dialog
            assert board is not None and league.rank_key == (117,2024)
            team = {"rows":[{"id":670541,"name":"Yordan Alvarez","bWAR":5.3,"PA":600}],
                    "mlb_ok":True,"has_war":True,"as_of":"2024-09-30"}
            league.set_team_players((117,2024),{"hitting":team,"pitching":team})
            league.set_team_fangraphs((117,2024),{
                "hitting":{"status":"ok","rows":{670541:5.23},"as_of":"2024-09-30"}})
            assert board.tables["hitting"].item(0,1).text() == "5.30"
            assert board.tables["hitting"].item(0,2).text() == "5.23"
            history_requests, games = [], []
            league.rank_history_requested.connect(lambda *data: history_requests.append(data))
            league.ranked_game_requested.connect(lambda *data: games.append(data))
            board.history_button.click()
            assert history_requests == [(117,2024,"hitting")]
            from services.team_rank_history import _replay
            rows = _replay([
                {"pk":1,"day":"2024-04-26","number":1,"double":False,"opponent":"Colorado"},
                {"pk":746560,"day":"2024-04-27","number":1,"double":False,"opponent":"Colorado"},
            ], {670541:{},514888:{}}, {1:{670541:5,514888:6},746560:{670541:2}})
            assert len(rows) == 1
            league.set_rank_history((117,2024),"hitting",{
                "status":"ok","games":2,"rows":rows,"names":{670541:"Yordan Alvarez",514888:"Jose Altuve"}})
            board.open_game_button.click()
            assert games == [(746560,"2024-04-27")] and league._rank_dialog is None
            result['checks'].append('team player WAR columns and rank reversal GameDay navigation')

            player.set_bundle(PlayerBundle(PlayerProfile(100002, "Packaging Test Batter", position="RF"),
                statcast={"Hard Hit %":51.2},
                history=[{"Season":2024,"WAR":2.2,"wRC+":122},{"Season":2025,"WAR":3.3,"wRC+":135}]))
            from charts.scorecard import ScorecardCanvas
            player.chart_tabs.setCurrentIndex(2)
            bar_canvas=player.chart_tabs.currentWidget().findChild(ScorecardCanvas)
            assert bar_canvas.figure.axes[0].patches[0].get_height()==51.2
            player.chart_tabs.setCurrentIndex(3)
            line_canvas=player.chart_tabs.currentWidget().findChild(ScorecardCanvas)
            assert list(line_canvas.figure.axes[0].lines[0].get_ydata())==[2.2,3.3]
            assert line_canvas._score_motion is None  # smoke enables reduced motion
            from pandas import DataFrame
            from services.pitch_change import analyze_change
            change=player.pitch_analysis.change
            raw=DataFrame(dict(pitcher=[100001]*3,pitch_type=["FF"]*3,game_type=["R"]*3,
                               game_date=["2025-06-30","2025-07-01","2025-07-03"],
                               release_speed=[91,94,95],release_spin_rate=[2000,2100,2200]))
            change.set_result(analyze_change(raw,100001,2025,"2025-07-01"))
            change.canvas.draw()
            assert change.figure.axes[0].texts[0].get_text()=="2025-07-01"
            result['checks'].append('player scorecard bars, observed-period trend and cutoff rendering')

            chart = ModernSplineChart()
            chart.plot_trend([1, 2, 3, 4], [.7, .8, .75, .9], 'OPS')
            chart.fig.savefig(self.report.with_name('spline.png'))
            chart.close()
            result['checks'].append('NumPy SciPy Matplotlib spline')
            window._open_advanced_compare()
            advanced = window._advanced_compare_window
            advanced._add_slot()
            for i, slot in enumerate(advanced.slots):
                slot.player_id = i + 1
                slot.bundle = PlayerBundle(PlayerProfile(i + 1, f'Packaging Test {i + 1}'), basic={'ops': .7 + i / 10})
            advanced._sync_race(); advanced._render()
            race = advanced.race
            assert len(race.players) == 3
            race.axis = SeasonAxis(2026, '2026-04-01', '2026-04-02', ('2026-04-01', '2026-04-02'))
            race.points = [{day: Point(day, i + n / 10, 'SELF-TEST') for n, day in enumerate(race.axis.dates)} for i in range(3)]
            race.slider.setRange(0, 1); race.slider.setValue(1); race._draw()
            assert len(race.animation_snapshot().values) == 3
            advanced.slots[2].season.blockSignals(True)
            advanced.slots[2].season.setValue(advanced.slots[0].season.value() - 1)
            advanced.slots[2].season.blockSignals(False)
            advanced._sync_race()
            assert not advanced.tabs.isTabEnabled(1)
            result['checks'].append('three-player comparison and race rendering')

            csv_path = self.report.with_name('comparison.csv')
            assert advanced.csv_button.isEnabled()
            advanced._write_csv(csv_path, advanced._comparison_csv_contents())
            with csv_path.open(encoding='utf-8-sig', newline='') as stream:
                assert {row['mlbam_id'] for row in csv.DictReader(stream)} == {'1', '2', '3'}
            home = window.home_view
            favorites = (
                {'id': 1, 'name': 'Packaging Test 1', 'team': 'LAD'},
                {'id': 2, 'name': 'Packaging Test 2', 'team': 'NYY'},
            )
            home.set_snapshot(HomeSnapshot(home.season.value(), favorites, 0, 0, 0, ''))
            home.favorite_search.setText('nyy')
            assert home.favorites.count() == 1
            assert home.favorites.item(0).data(Qt.ItemDataRole.UserRole) == 2
            result['checks'].append('comparison CSV and favorite-player search')

            if not window.grab().save(str(self.report.with_name('app.png'))):
                raise RuntimeError('Could not capture main window')
            result['ok'] = True
        except Exception:
            result['error'] = traceback.format_exc()
        finally:
            if advanced is not None:
                advanced.close()
            self.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            window.close()
            app.exit(0 if result['ok'] else 1)
