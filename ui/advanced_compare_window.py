from __future__ import annotations

from services.provider_cache import snapshot

import csv
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Any
from PyQt6.QtCore import QIODevice, QSaveFile, Qt
from PyQt6.QtWidgets import (
    QGroupBox,QGridLayout,QHBoxLayout,QHeaderView,QLabel,QMainWindow,
    QPushButton,QScrollArea,QSpinBox,QTableWidget,QTableWidgetItem,QVBoxLayout,QWidget,QTabWidget,QFileDialog,QMessageBox
)

from config.i18n import tr
from config.paths import exports_dir
from services.advanced_compare_service import AdvancedCompareService
from services.player_name_localization import localized_player_name
from workers.qt_worker import TaskThread
from ui.season_race_view import SeasonRaceView
from ui.components.player_search_box import PlayerSearchBox
from ui.components.comparison_visuals import (
    ComparisonBarDelegate, PercentileRadar, finite_number, VALUE_ROLE, RANGE_ROLE, COLOR_ROLE,
)

@dataclass
class Slot:
    box:QGroupBox
    edit:PlayerSearchBox
    status:QLabel
    season:QSpinBox
    player_id:int | None = None
    bundle:Any=None
    clear_button:QPushButton | None = None
    search_version: int = 0

class AdvancedCompareWindow(QMainWindow):
    def __init__(self,player_service,season:int,parent=None)->None:
        super().__init__(parent)
        self.service=AdvancedCompareService(player_service)
        self.default_season=season
        self._closing = False
        self._threads:set[TaskThread]=set()
        self.slots:list[Slot]=[]
        self._load_versions = [0, 0, 0, 0]
        self.setWindowTitle(tr("Advanced Compare"))
        self.resize(1350,810)
        central=QWidget(); self.setCentralWidget(central)
        root=QVBoxLayout(central)

        top=QHBoxLayout()
        self.title=QLabel(tr("Advanced Compare")); self.title.setObjectName("title")
        self.subtitle=QLabel(tr("Compare 2–4 players in a separate window. The existing Compare tab and main window remain unchanged."))
        self.subtitle.setObjectName("subtitle")
        self.subtitle.setWordWrap(True)
        titlecol=QVBoxLayout(); titlecol.addWidget(self.title); titlecol.addWidget(self.subtitle)
        top.addLayout(titlecol); top.addStretch()
        self.add_button=QPushButton(tr("+ Add Player")); self.add_button.clicked.connect(self._add_slot); top.addWidget(self.add_button)
        root.addLayout(top)

        self.slot_row=QGridLayout(); root.addLayout(self.slot_row)
        self.message=QLabel(tr("Select 2 players to display the advanced comparison report.")); self.message.setObjectName("subtitle")
        root.addWidget(self.message)

        scroll=QScrollArea(); scroll.setWidgetResizable(True)
        content=QWidget(); self.report=QVBoxLayout(content)
        self.core_group=QGroupBox(tr("A. Basic Comparison")); core_layout=QVBoxLayout(self.core_group)
        self.core_table=QTableWidget(0,1); core_layout.addWidget(self.core_table); self.report.addWidget(self.core_group)
        self.stat_group=QGroupBox(tr("B. Statcast Percentile Comparison")); stat_layout=QVBoxLayout(self.stat_group)
        self.stat_table=QTableWidget(0,1); stat_layout.addWidget(self.stat_table); self.report.addWidget(self.stat_group)
        for table in (self.core_table, self.stat_table):
            table.setItemDelegate(ComparisonBarDelegate(table))
            table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            table.verticalHeader().setVisible(False)
        self.bar_notice = QLabel(tr('Bars show league percentiles for each player’s selected season.'))
        self.bar_notice.setWordWrap(True)
        core_layout.insertWidget(0, self.bar_notice)
        self.percentile_notice = QLabel(tr('Percentiles use each player’s selected season.'))
        self.percentile_notice.setWordWrap(True)
        stat_layout.insertWidget(0, self.percentile_notice)
        self.radar_group = QGroupBox(tr('Season-specific percentile radar'))
        radar_layout = QVBoxLayout(self.radar_group)
        self.radar = PercentileRadar()
        radar_layout.addWidget(self.radar)
        self.report.removeWidget(self.core_group)
        self.report.removeWidget(self.stat_group)
        self.comparison_grid = QGridLayout()
        self.comparison_grid.addWidget(self.core_group, 0, 0, 2, 1)
        self.comparison_grid.addWidget(self.radar_group, 0, 1)
        self.comparison_grid.addWidget(self.stat_group, 1, 1)
        self.comparison_grid.setColumnStretch(0, 1)
        self.comparison_grid.setColumnStretch(1, 1)
        self.report.addLayout(self.comparison_grid)
        self.footer_group=QGroupBox(tr("Data Range / Sources / Status")); foot=QVBoxLayout(self.footer_group)
        self.footer=QLabel(""); self.footer.setWordWrap(True); foot.addWidget(self.footer); self.report.addWidget(self.footer_group)
        self.report.addStretch(); scroll.setWidget(content)
        self.tabs = QTabWidget()
        self.tabs.addTab(scroll, tr("Advanced Compare"))
        self.race = SeasonRaceView(player_service, self)
        self.race.season = season
        self.tabs.addTab(self.race, tr("Season Race"))
        self.race_notice=QLabel(); self.race_notice.setWordWrap(True); root.addWidget(self.race_notice)
        root.addWidget(self.tabs, 1)
        self.tabs.currentChanged.connect(lambda index: self.race.cancel() if index != 1 else None)
        self.export_button = QPushButton(tr("Save current still"))
        self.export_button.clicked.connect(self._export_current)
        self.csv_button = QPushButton(tr('Save comparison CSV'))
        self.csv_button.clicked.connect(self._export_csv)
        self.tabs.currentChanged.connect(self._update_csv_button)
        export_row = QHBoxLayout()
        export_row.addWidget(self.export_button, 1)
        export_row.addWidget(self.csv_button)
        root.addLayout(export_row)
        manager = getattr(parent, "theme_manager", None)
        if manager is not None:
            manager.add_listener(self.race._draw)

        self._add_slot(); self._add_slot()
        self._render()
        from ui.window_sizing import compact_main_window
        compact_main_window(self, 1500, 900)

    def _run(self,task,on_success,on_error=None):
        if self._closing:
            return
        thread=TaskThread(task,self); self._threads.add(thread)
        def cleanup():
            self._threads.discard(thread); thread.deleteLater()
        thread.succeeded.connect(lambda result: None if self._closing else on_success(result))
        if on_error is not None:
            thread.failed.connect(lambda exc: None if self._closing else on_error(exc))
        thread.finished.connect(cleanup)
        thread.start()

    def _add_slot(self)->None:
        if len(self.slots)>=4: return
        index=len(self.slots)
        box=QGroupBox(tr(f"Player {chr(65+index)}")); layout=QVBoxLayout(box)
        edit=PlayerSearchBox(debounce_ms=300)
        season=QSpinBox(); season.setRange(2002,2100); season.setValue(self.default_season); season.setAccessibleName(tr("Season"))
        status=QLabel(tr("No player selected")); status.setObjectName("subtitle")
        layout.addWidget(edit); layout.addWidget(season); layout.addWidget(status); self.slot_row.addWidget(box,0,index)
        slot=Slot(box,edit,status,season)
        slot.clear_button = QPushButton(tr('Clear player'))
        slot.clear_button.clicked.connect(lambda _checked=False, idx=index: self._clear_slot(idx))
        layout.addWidget(slot.clear_button)
        self.slots.append(slot)
        season.valueChanged.connect(lambda _value,idx=index:self._season_changed(idx))
        edit.search_requested.connect(lambda query, idx=index: self._search(idx, query))
        edit.player_selected.connect(lambda pid, idx=index: self._load_slot(idx, pid))
        self.add_button.setEnabled(len(self.slots)<4)
        self._reflow()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'comparison_grid'):
            self._reflow()

    def _reflow(self):
        columns = 1 if self.width() < 700 else 2 if self.width() < 1150 else 4
        key = columns, len(self.slots), self.width() < 1000
        if getattr(self, '_reflow_key', None) == key:
            return
        self._reflow_key = key
        for i, slot in enumerate(self.slots):
            self.slot_row.addWidget(slot.box, i // columns, i % columns)
        if self.width() < 1000:
            self.comparison_grid.addWidget(self.core_group, 0, 0)
            self.comparison_grid.addWidget(self.radar_group, 1, 0)
            self.comparison_grid.addWidget(self.stat_group, 2, 0)
            self.comparison_grid.setColumnStretch(1, 0)
        else:
            self.comparison_grid.addWidget(self.core_group, 0, 0, 2, 1)
            self.comparison_grid.addWidget(self.radar_group, 0, 1)
            self.comparison_grid.addWidget(self.stat_group, 1, 1)
            self.comparison_grid.setColumnStretch(1, 1)

    def _search(self, index: int, query: str | None = None) -> None:
        slot = self.slots[index]
        edit = slot.edit
        query = edit.query() if query is None else query
        if not 2 <= len(query) <= 128:
            return
        slot.search_version += 1
        version, revision = slot.search_version, edit.query_version

        def done(rows: list[dict[str, Any]]) -> None:
            if slot.search_version == version and edit.query_version == revision and edit.query() == query:
                edit.set_results(rows)

        self._run(lambda: self.service.search(query), done, lambda _message: done([]))

    def _load_slot(self, index: int, player_id: int, *, retry: bool = True) -> None:
        if index < 3:
            self.race.cancel()
        slot = self.slots[index]
        slot.player_id = player_id
        slot.bundle = None
        slot.status.setText(tr("Loading…"))
        slot.status.setToolTip('')
        self._load_versions[index] += 1
        version = self._load_versions[index]
        versions = snapshot()
        season = slot.season.value()
        if index < 3:
            self._sync_race()
        self._render()
        def completed(bundle):
            if (self._closing or version != self._load_versions[index]
                    or slot.player_id != player_id or slot.season.value() != season):
                return
            if versions != snapshot():
                if retry:
                    self._load_slot(index, player_id, retry=False)
                else:
                    self._load_failed(index, version, tr("조회 실패 · 다시 시도"))
                return
            if bundle.profile.id != player_id:
                self._load_failed(index, version, tr("조회 실패 · 다시 시도"))
                return
            self._loaded(index, bundle, version, season)

        self._run(lambda: self.service.load(player_id, season), completed,
                  lambda message: self._load_failed(index, version, message))

    def _load_failed(self,index,version,message):
        if version == self._load_versions[index]:
            self.slots[index].status.setText(tr("Failed"))
            self.slots[index].status.setToolTip(message)

    def _clear_slot(self, index:int)->None:
        slot = self.slots[index]
        self._load_versions[index] += 1
        slot.player_id = None
        slot.bundle = None
        slot.edit.reset_candidates()
        slot.status.setText(tr('No player selected'))
        slot.status.setToolTip('')
        if index < 3:
            self._sync_race()
        self._render()

    def _loaded(self,index:int,bundle:Any,version=None,season=None)->None:
        if version is not None and (version != self._load_versions[index] or season != self.slots[index].season.value()):
            return
        slot=self.slots[index]; slot.bundle=bundle
        slot.status.setText(localized_player_name(bundle.profile.id,bundle.profile.full_name))
        slot.edit.update_selected_name(bundle.profile.id, bundle.profile.full_name)
        if index < 3:
            self._sync_race()
        self._render()

    def _sync_race(self):
        race_slots = self.slots[:3]
        selected = [s.bundle for s in race_slots if s.player_id is not None]
        active = [s for s in race_slots if s.player_id is not None]
        same = (self.slots[0].player_id is not None and self.slots[1].player_id is not None
                and all(s.season.value() == active[0].season.value() for s in active))
        if not same:
            self.race.cancel()
            if self.tabs.currentIndex() == 1: self.tabs.setCurrentIndex(0)
        self.tabs.setTabEnabled(1, same)
        self.race_notice.setText('' if same else tr('Season Race requires the same season for selected players A, B and C.'))
        self.race.set_players(selected if same and all(selected) else [], self.slots[0].season.value())

    def _season_changed(self, index:int)->None:
        slot=self.slots[index]
        if slot.player_id is not None:
            self._load_slot(index, slot.player_id)
        else:
            self._load_versions[index] += 1
            if index < 3:
                self._sync_race()
            self._render()

    def _reload_selected(self)->None:
        selected = [(i,s.player_id) for i,s in enumerate(self.slots) if s.player_id is not None]
        # Invalidate all old requests, including requests with no loaded bundle yet.
        self._load_versions = [v+1 for v in self._load_versions]
        for slot in self.slots: slot.bundle = None
        self._sync_race()
        for i,pid in selected: self._load_slot(i,pid)
        self._render()

    def _export_current(self):
        if self.tabs.currentIndex() == 1:
            self.race.save_image(); return
        path, _ = QFileDialog.getSaveFileName(self,tr("Save current still"),str(exports_dir() / "advanced-compare.png"),"PNG (*.png);;JPEG (*.jpg *.jpeg)")
        if path and not self.centralWidget().grab().save(path):
            QMessageBox.warning(self,tr("Save"),tr("Image save failed."))

    def _update_csv_button(self) -> None:
        comparison_tab = self.tabs.currentIndex() == 0
        self.csv_button.setVisible(comparison_tab)
        self.csv_button.setEnabled(comparison_tab and sum(slot.bundle is not None for slot in self.slots) >= 2)

    def _export_csv(self) -> None:
        if not self.csv_button.isEnabled():
            return

        contents = self._comparison_csv_contents()
        default_path = 'advanced-compare.csv'
        try:
            default_path = str(exports_dir() / default_path)
        except OSError:
            pass  # Let the user choose a writable location.
        dialog = QFileDialog(self, tr('Save comparison CSV'), default_path, 'CSV (*.csv)')
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix('csv')
        if dialog.exec():
            path = Path(dialog.selectedFiles()[0])
            self._run(lambda: self._write_csv(path, contents), lambda _result: None, self._csv_save_failed)

    def _comparison_csv_contents(self) -> bytes:
        players = []
        for slot in self.slots:
            if slot.bundle is None:
                continue
            profile = slot.bundle.profile
            name = localized_player_name(profile.id, profile.full_name)
            if name.lstrip().startswith(('=', '+', '-', '@')) or name.startswith(('\t', '\r', '\n')):
                name = "'" + name  # Keep spreadsheet software from interpreting a name as a formula.
            players.append((name, profile.id, slot.season.value()))

        with StringIO(newline='') as buffer:
            writer = csv.writer(buffer)
            writer.writerow(('player', 'mlbam_id', 'season', 'section', 'metric', 'value'))
            for section, table in (('basic', self.core_table), ('statcast_percentile', self.stat_table)):
                for row in range(table.rowCount()):
                    metric = table.item(row, 0).text()
                    for column, player in enumerate(players, 1):
                        cell = table.item(row, column)
                        if section == 'statcast_percentile':
                            percentile = cell.data(VALUE_ROLE)
                            value = '' if percentile is None else round(percentile)
                        else:
                            value = '' if cell.text() == '—' else cell.text()
                        writer.writerow((*player, section, metric, value))
            return buffer.getvalue().encode('utf-8-sig')

    @staticmethod
    def _write_csv(path: Path, contents: bytes) -> None:
        file = QSaveFile(str(path))
        if not file.open(QIODevice.OpenModeFlag.WriteOnly) or file.write(contents) != len(contents) or not file.commit():
            raise OSError(file.errorString())

    def _csv_save_failed(self, _message: str) -> None:
        QMessageBox.warning(self, tr('Save comparison CSV'), tr('Could not save the comparison CSV.'))

    def closeEvent(self,event):
        self.race.cancel()
        self.race.close()
        # Keep the parented threads alive until bounded in-flight HTTP calls return.
        # QMainWindow close hides this reusable window; it is not delete-on-close.
        super().closeEvent(event)

    @staticmethod
    def _format(value:Any)->str:
        if value is None or value=="":return "—"
        if isinstance(value,float): return f"{value:.3f}" if abs(value)<1 else f"{value:.2f}"
        return str(value)

    def _setup_table(self,table:QTableWidget,players:list[Any],first_header:str)->None:
        table.clear()
        table.setColumnCount(1+len(players))
        table.setHorizontalHeaderLabels([first_header]+[f'{localized_player_name(s.bundle.profile.id,s.bundle.profile.full_name)} ({s.season.value()})' for s in self.slots if s.bundle is not None])
        h=table.horizontalHeader(); h.setSectionResizeMode(0,QHeaderView.ResizeMode.ResizeToContents)
        for c in range(1,table.columnCount()):h.setSectionResizeMode(c,QHeaderView.ResizeMode.Stretch)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table.verticalHeader().setDefaultSectionSize(max(40, table.fontMetrics().height() + 18))
        table.setMinimumHeight(205)

    @staticmethod
    def _decorate_bars(table, maps, metrics):
        for row, metric in enumerate(metrics):
            values = [finite_number(mapping.get(metric)) for mapping in maps]
            for column, value in enumerate(values, 1):
                item = table.item(row, column)
                item.setData(VALUE_ROLE, value)
                item.setData(RANGE_ROLE, (0., 100.))
                item.setData(COLOR_ROLE, column - 1)

    def _render(self)->None:
        players=[s.bundle for s in self.slots if s.bundle is not None]
        self._update_csv_button()
        if len(players)<2:
            self.core_group.setVisible(False); self.stat_group.setVisible(False); self.radar_group.hide(); self.footer_group.setVisible(True)
            self.radar.set_data([], [])
            self.footer.setText(tr("Select 2 players to generate the report.")); return
        self.core_group.setVisible(True)
        metrics=[]
        metric_maps=[self.service.core_metrics(p) for p in players]
        for mapping in metric_maps:
            for key in mapping:
                if key not in metrics:metrics.append(key)
        self._setup_table(self.core_table,players,tr("Metric")); self.core_table.setRowCount(len(metrics))
        for r,metric in enumerate(metrics):
            self.core_table.setItem(r,0,QTableWidgetItem(metric))
            for c,mapping in enumerate(metric_maps,1):self.core_table.setItem(r,c,QTableWidgetItem(self._format(mapping.get(metric))))
        core_percentiles = [
            self.service.core_percentiles(slot.bundle, slot.season.value())
            for slot in self.slots if slot.bundle is not None
        ]
        self._decorate_bars(self.core_table, core_percentiles, metrics)
        notices = []
        for c, slot in enumerate((s for s in self.slots if s.bundle is not None), 1):
            status = self.service.status(slot.season.value(), slot.bundle.profile.is_pitcher)
            for r, metric in enumerate(metrics):
                info = status.get(metric)
                if not info:
                    continue
                text = f"{info['source']} · N = {info['population']} · {info['as_of'] or '—'}"
                if info["status"] in {"failed", "stale"}:
                    state = tr("이전 값") if info["status"] == "stale" else tr("조회 실패 · 다시 시도")
                    notices.append(f"{slot.season.value()} {metric} · {state} · {text}")
                self.core_table.item(r, c).setToolTip(text)

        percentiles=[self.service.statcast_percentiles(s.bundle,s.season.value()) for s in self.slots if s.bundle is not None]
        pmetrics=[]
        for mapping in percentiles:
            for key in mapping:
                if key not in pmetrics:pmetrics.append(key)
        self.stat_group.setVisible(bool(pmetrics))
        self._setup_table(self.stat_table,players,tr("Savant Percentile"))
        self.stat_table.setRowCount(len(pmetrics))
        if pmetrics:
            for r,metric in enumerate(pmetrics):
                self.stat_table.setItem(r,0,QTableWidgetItem(metric))
                for c,mapping in enumerate(percentiles,1):
                    value=finite_number(mapping.get(metric)); text="—" if value is None else f"{round(value):.0f}th"
                    self.stat_table.setItem(r,c,QTableWidgetItem(text))
            self._decorate_bars(self.stat_table, percentiles, pmetrics)
        labels = [f'{localized_player_name(s.bundle.profile.id,s.bundle.profile.full_name)} ({s.season.value()})'
                  for s in self.slots if s.bundle is not None]
        self.radar.set_data(labels, percentiles)
        self.radar_group.show()

        sources=[]
        for p in players:sources.extend(self.service.sources(p))
        sources=list(dict.fromkeys(sources))
        self.footer_group.setVisible(True)
        self.footer.setText(
            f"{tr('Season')}: " + ', '.join(f'{chr(65+i)}: {s.season.value()}' for i,s in enumerate(self.slots) if s.bundle is not None) + f" · {tr('Players')}: {len(players)}\n"
            + f"{tr('Sources')}: {', '.join(sources) if sources else 'MLB / FanGraphs / Baseball-Reference / Baseball Savant'}\n"
            + tr("Status: only provider-returned values are shown; unavailable metrics remain blank.")
            + "".join("\n" + message for message in dict.fromkeys(notices))
        )

    def retranslate(self)->None:
        self.bar_notice.setText(tr('Bars show league percentiles for each player’s selected season.'))
        self.percentile_notice.setText(tr('Percentiles use each player’s selected season.'))
        self.radar_group.setTitle(tr('Season-specific percentile radar'))
        self.tabs.setTabText(0,tr("Advanced Compare")); self.tabs.setTabText(1,tr("Season Race"))
        self.export_button.setText(tr("Save current still")); self.race.retranslate()
        self.csv_button.setText(tr('Save comparison CSV'))
        self.setWindowTitle(tr("Advanced Compare")); self.title.setText(tr("Advanced Compare"))
        self.subtitle.setText(tr("Compare 2–4 players in a separate window. The existing Compare tab and main window remain unchanged."))
        self.add_button.setText(tr("+ Add Player"))
        self.core_group.setTitle(tr("A. Basic Comparison")); self.stat_group.setTitle(tr("B. Statcast Percentile Comparison"))
        self.footer_group.setTitle(tr("Data Range / Sources / Status"))
        for i,slot in enumerate(self.slots):
            slot.clear_button.setText(tr('Clear player'))
            slot.box.setTitle(tr(f"Player {chr(65+i)}")); slot.edit.setPlaceholderText(tr("Search player (e.g. Judge)"))
            slot.season.setAccessibleName(tr('Season'))
            if slot.bundle is None:
                if slot.player_id is None:
                    slot.status.setText(tr("No player selected"))
            else:
                profile = slot.bundle.profile
                slot.status.setText(localized_player_name(profile.id, profile.full_name))
            slot.edit.refresh_presentation()
        self._render()
        self._sync_race()
