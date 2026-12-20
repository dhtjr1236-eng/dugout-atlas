"""Capture actual player-analysis tabs with synthetic fixture data, not live stats."""
import argparse
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--output",type=Path,required=True)
    args=ap.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    os.environ["QT_QPA_PLATFORM"]="offscreen"
    with tempfile.TemporaryDirectory(prefix="dugout-chart-") as tmp:
        os.environ["LOCALAPPDATA"]=tmp
        os.environ["MPLCONFIGDIR"]=str(Path(tmp)/"mpl")
        from PyQt6.QtCore import QSettings
        from PyQt6.QtGui import QFontDatabase
        from PyQt6.QtWidgets import QApplication
        from config import preferences
        preferences.store = lambda: QSettings(str(Path(tmp)/"settings.ini"),QSettings.Format.IniFormat)
        from config.i18n import set_language
        from config.settings import THEME_QSS_PATH
        from models.player import PlayerBundle, PlayerProfile
        from services.pitch_analysis import analyze_pitches
        from tests.test_pitch_analysis import actual
        from ui.main_window import MainWindow
        import numpy as np
        app=QApplication([])
        for ff in ("segoeui.ttf","malgun.ttf","YuGothM.ttc"):
            f=Path(os.environ["WINDIR"])/"Fonts"/ff
            if f.exists(): QFontDatabase.addApplicationFont(str(f))
        preferences.save_preferences({"reduce_motion":True})
        from ui.theme_manager import ThemeManager
        win=MainWindow()
        win.theme_manager=ThemeManager(app,THEME_QSS_PATH.read_text(encoding="utf-8"))
        win.theme_manager.set_accent("blue")
        distribution=np.random.default_rng(55).normal(90,12,280).clip(42,120).tolist()
        hitter=PlayerBundle(PlayerProfile(1,"Chart Preview A","HOU","RF"),season=2025,
            statcast={"Exit Velocities":distribution,"Barrel %":13.6,"Hard Hit %":51.2},
            history=[{"Season":2020+i,"WAR":war,"wRC+":rc} for i,(war,rc) in
                      enumerate([(0.1,103),(3.4,140),(4.7,154),(2.8,119),(3.8,145),(5.2,168)])])
        pitcher=PlayerBundle(PlayerProfile(669373,"Chart Preview B","HOU","SP"),season=2025,
            pitch_table=[{"pitch_type":p,"Usage %":share,"Whiff %":whiff,"Pitches":round(share*18),"Run Value":v}
                         for p,share,whiff,v in [("FF",49,27,13.2),("SL",24.8,36.4,7.8),("CH",17.2,40.1,-2.7),("CU",7.1,19.4,-5.9),("SI",1.9,None,0)]],
            velocity_history=[{"Period":f"2025-{month:02d}","Avg Velocity":v,"Pitch":"FF"}
                              for month,v in enumerate([95.5,96.1,95.0,94.8,95.4,96.2],4)])
        for theme,language,width in [("light","en",1440),("dark","ko",1000),("light","ja",1000)]:
            set_language(language)
            win.theme_manager.apply(theme,animate=False)
            win.resize(width,840); win.show()
            for group,bundle in [("bat",hitter),("pit",pitcher)]:
                win.show_player(bundle)
                win.tabs.setCurrentWidget(win.player_view)
                view=win.player_view
                for i in range(view.chart_tabs.count()):
                    view.chart_tabs.setCurrentIndex(i)
                    for _ in range(4): app.processEvents()
                    view.chart_tabs.grab().save(str(args.output/f"{theme}-{language}-{group}-{i}.png"))
                if group=="pit":
                    fixture=actual()
                    analysis=view.pitch_analysis
                    analysis.set_result(analyze_pitches(fixture,669373,2025))
                    for i in range(2):
                        analysis.tabs.setCurrentIndex(i)
                        for _ in range(4): app.processEvents()
                        canvas=(analysis.canvas,analysis.match_canvas)[i]
                        canvas.grab().save(str(args.output/f"{theme}-{language}-analysis-{i}.png"))
        win.close()

if __name__=="__main__": main()
