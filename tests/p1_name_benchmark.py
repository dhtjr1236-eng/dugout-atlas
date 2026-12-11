"""Offline, disposable GameView benchmark: python tests/p1_name_benchmark.py [runs]."""
import hashlib
import json
import math
import os
import statistics
import sys
import tempfile
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def run(root, runs):
    for key in ('LOCALAPPDATA', 'HOME', 'USERPROFILE'):
        os.environ[key] = str(root)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    from PyQt6.QtCore import QSettings, QTimer, Qt
    from PyQt6.QtWidgets import (QAbstractButton, QApplication, QGroupBox, QLabel,
                                 QListWidget, QTableWidget, QWidget)
    from config import preferences
    preferences.store = lambda: QSettings(str(root / 'test.ini'), QSettings.Format.IniFormat)
    preferences.save_preferences({'data_root': str(root), 'language': 'ko'})
    from config.i18n import set_language
    from models.game import GameDetail, TeamRef
    from services.running_metrics import install_running_support
    from services.player_enhancements import install_player_enhancements
    from services.live_scoring import install_live_scoring_support
    from services.convenience_features import install_convenience_features
    from services.compare_league_context import install_compare_league_position
    from services import player_name_localization as names
    from ui.game_view import GameView

    set_language('ko')
    for install in (install_running_support, install_player_enhancements,
                    install_live_scoring_support, install_convenience_features,
                    install_compare_league_position, names.install_player_name_localization):
        install()
    app = QApplication.instance() or QApplication([])
    cache = root / 'fixture-names.json'
    people = [{'en': f'QA Player {n:02}', 'ko': f'검증선수{n:02}', 'ja': f'選手{n:02}'} for n in range(20)]
    cache.write_text(json.dumps({str(800000 + n): p for n, p in enumerate(people)}), encoding='utf-8')
    names.LOCALIZER = names.PlayerNameLocalizer(cache_path=cache, override_path=root / 'absent.json')
    counter = 0
    build_method = '_build_replacement_pairs' if hasattr(names.LOCALIZER, '_build_replacement_pairs') else 'replacement_pairs'
    build = getattr(names.LOCALIZER, build_method)

    def counted(*args, **kwargs):
        nonlocal counter
        counter += 1
        return build(*args, **kwargs)

    setattr(names.LOCALIZER, build_method, counted)
    rows = []
    for i in range(80):
        batter = {'id': 800000 + i % 20, 'fullName': people[i % 20]['en']}
        pitcher = {'id': 660271, 'fullName': 'Shohei Ohtani'}
        rows.append({'about': {'inning': i // 10 + 1}, 'matchup': {'batter': batter, 'pitcher': pitcher},
                     'result': {'description': batter['fullName'] + ' / Shohei Ohtani'}})
    game = GameDetail(77, TeamRef(1, 'Away'), TeamRef(2, 'Home'), 'Final',
                      raw={'liveData': {'plays': {'allPlays': rows}}})
    view = GameView()
    app.processEvents()
    latencies = []
    builds = []
    for _ in range(runs):
        before = counter
        start = perf_counter()
        QTimer.singleShot(0, lambda: latencies.append(1000 * (perf_counter() - start)))
        view.set_game(game)
        app.processEvents()
        builds.append(counter - before)
    assert len(latencies) == runs
    snapshot = []
    for widget in view.findChildren(QWidget):
        if isinstance(widget, (QAbstractButton, QLabel)):
            snapshot.append(widget.text())
        if isinstance(widget, QGroupBox):
            snapshot.append(widget.title())
        if isinstance(widget, QListWidget):
            snapshot.extend((widget.item(n).text(), widget.item(n).data(Qt.ItemDataRole.UserRole)) for n in range(widget.count()))
        if isinstance(widget, QTableWidget):
            for row in range(widget.rowCount()):
                for col in range(widget.columnCount()):
                    item = widget.item(row, col)
                    snapshot.append(None if item is None else (item.text(), item.data(Qt.ItemDataRole.UserRole)))
    digest = hashlib.sha256(json.dumps(snapshot, ensure_ascii=True).encode()).hexdigest()
    print(json.dumps({'runs': runs, 'pa': len(rows), 'extra_players': len(people),
                      'snapshot_entries': len(snapshot), 'snapshot_sha256': digest,
                      'builds_first': builds[0], 'builds_max': max(builds),
                      'p50_timer_ms': round(statistics.median(latencies), 3),
                      'p95_timer_ms_nearest_rank': round(sorted(latencies)[math.ceil(.95*runs)-1], 3)}))
    view.close()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='dugout-name-bench-') as tmp:
        run(Path(tmp), max(1, int(sys.argv[1]) if len(sys.argv) > 1 else 30))
