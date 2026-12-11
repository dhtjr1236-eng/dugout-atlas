from __future__ import annotations

from config.i18n import tr

from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QProgressBar, QPushButton, QScrollArea, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget)

from models.player import PlayerBundle
from services.stat_rules import finite, pitcher_rate
from services.player_name_localization import localized_player_name
from services.team_localization import localized_team_name
from ui.components.player_search_box import PlayerSearchBox


def _display(profile):
    return localized_player_name(profile.id, profile.full_name)


class CompareView(QWidget):
    search_requested = pyqtSignal(int, str)
    player_selected = pyqtSignal(int, int)
    advanced_compare_requested = pyqtSignal()
    MAX_PLAYERS = 4

    def __init__(self) -> None:
        super().__init__()
        self._active_slots = {0, 1}
        self._slot_epochs = [0] * self.MAX_PLAYERS
        self._bundles = {i: None for i in range(4)}
        self._league_positions: dict[int, dict[str, Any]] = {}
        self._searches, self._name_labels, self._profile_labels, self._panes = {}, {}, {}, {}
        root = QVBoxLayout(self)
        title = QLabel(tr("Compare Players")); title.setObjectName("title"); root.addWidget(title)
        sub = QLabel(tr("2~4명의 선수를 비교합니다. 원시 지표, 리그 내 위치, 선택 선수 간 강점을 함께 표시합니다."))
        sub.setObjectName("subtitle"); sub.setWordWrap(True); root.addWidget(sub)
        tools = QHBoxLayout(); tools.addStretch()
        self.add_button = QPushButton(tr("+ 선수 추가"))
        self.add_button.clicked.connect(self._add_slot)
        self.advanced_compare_button = QPushButton(tr("Advanced Compare ↗"))
        self.advanced_compare_button.clicked.connect(self.advanced_compare_requested)
        tools.addWidget(self.add_button)
        tools.addWidget(self.advanced_compare_button)
        root.addLayout(tools)
        grid = QGridLayout(); root.addLayout(grid)
        for slot in range(4):
            pane = self._build_pane(slot); self._panes[slot] = pane; grid.addWidget(pane, slot // 2, slot % 2)
            pane.setVisible(slot < 2)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.table = QTableWidget(0, 3); self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True); self.table.verticalHeader().setVisible(False); split.addWidget(self.table)
        box = QGroupBox(tr("Comparison Insights")); box.setMinimumWidth(430); outer = QVBoxLayout(box)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QScrollArea.Shape.NoFrame); outer.addWidget(scroll)
        content = QWidget(); self.insights = QVBoxLayout(content); self.insights.setSpacing(10); scroll.setWidget(content)
        split.addWidget(box); split.setSizes([650, 650]); root.addWidget(split, 1)
        self._render()

    def _build_pane(self, slot: int) -> QWidget:
        pane = QWidget(); lay = QVBoxLayout(pane); lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout(); row.addWidget(QLabel(tr(f"Player {chr(65+slot)}"))); row.addStretch()
        if slot >= 2:
            b = QPushButton(tr("제거")); b.clicked.connect(lambda _=False, s=slot: self._remove_slot(s)); row.addWidget(b)
        lay.addLayout(row)
        search = PlayerSearchBox(); lay.addWidget(search)
        name = QLabel(tr("No player selected")); name.setObjectName("title"); profile = QLabel(tr("—")); profile.setObjectName("subtitle")
        lay.addWidget(name); lay.addWidget(profile)
        search.search_requested.connect(lambda q, s=slot: self.search_requested.emit(s, q) if s in self._active_slots else None)
        search.player_selected.connect(lambda pid, s=slot: self.player_selected.emit(s, pid) if s in self._active_slots else None)
        self._searches[slot] = search
        self._name_labels[slot], self._profile_labels[slot] = name, profile
        return pane

    def _visible(self):
        # Logical selection is independent of which tab or window is visible.
        return sorted(self._active_slots)

    def slot_epoch(self, slot):
        return self._slot_epochs[slot] if slot in self._active_slots else None

    def _selected(self):
        return [i for i in self._visible() if self._bundles[i] is not None]

    def _add_slot(self):
        for slot in range(2, self.MAX_PLAYERS):
            if slot not in self._active_slots:
                self._active_slots.add(slot)
                self._slot_epochs[slot] += 1
                self._panes[slot].show()
                break
        self.add_button.setEnabled(len(self._active_slots) < self.MAX_PLAYERS)
        self._render()

    def _remove_slot(self, slot):
        if slot < 2 or slot not in self._active_slots:
            return
        self._active_slots.remove(slot)
        self._slot_epochs[slot] += 1
        self._bundles[slot] = None
        self._league_positions.pop(slot, None)
        self._searches[slot].reset_candidates()
        self._name_labels[slot].setText(tr("No player selected"))
        self._profile_labels[slot].setText(tr("—"))
        self._panes[slot].hide()
        self.add_button.setEnabled(True)
        self._render()

    def current_query(self, slot):
        return self._searches[slot].query() if slot in self._searches else ""

    def query_version(self, slot):
        return self._searches[slot].query_version

    def update_search_results(self, slot, rows):
        if slot in self._active_slots:
            self._searches[slot].set_results(rows)

    def set_loading(self, slot, player_id):
        if slot in self._active_slots:
            self._bundles[slot] = None
            self._league_positions.pop(slot, None)
            self._profile_labels[slot].setText(tr("—"))
            self._name_labels[slot].setText(tr(f"Loading player {player_id}…"))
            self._render()

    def set_load_failed(self, slot):
        if slot in self._active_slots:
            self._name_labels[slot].setText(tr("No data"))
    def set_player(self, slot, bundle):
        if slot not in self._active_slots:
            return
        self._bundles[slot] = bundle
        self._set_player_heading(slot, bundle.profile)
        self._render()

    def _set_player_heading(self, slot, profile):
        team = localized_team_name(None, profile.team)
        self._name_labels[slot].setText(_display(profile))
        self._profile_labels[slot].setText(tr(f"{team or '—'} | {profile.position or '—'} | {'Pitcher' if profile.is_pitcher else 'Hitter'} | Age {profile.age or '—'}"))
        self._searches[slot].update_selected_name(profile.id, profile.full_name)

    def set_league_context(self, slot, payload):
        if slot in self._active_slots:
            self._league_positions[slot] = payload or {}
            self._render_insights()
    @staticmethod
    def _labels_for(*bundles):
        actual = [b for b in bundles if b]
        if not actual: return ["Select two players to compare"]
        flags = [b.profile.is_pitcher for b in actual]
        if all(flags): return ["ERA","WHIP","FIP","xFIP","K%","BB%","fWAR","bWAR","ERA+","xERA","xBA","xSLG","xwOBA","Whiff %","Chase %","Avg EV Allowed"]
        if not any(flags): return ["AVG","OBP","SLG","OPS","HR","RBI","SB","PA","fWAR","bWAR","wRC+","OPS+","ISO","BABIP","BB%","K%","wOBA","Avg EV","Max EV","Hard Hit %","Barrel %","xBA","xSLG","xwOBA","OAA","Runs Prevented","Sprint Speed"]
        return ["fWAR","bWAR","BB%","K%","xBA","xSLG","xwOBA"]

    @classmethod
    def _metric_value(cls, b, label):
        if b is None: return None
        basic, fg, br, sc, d = b.basic, b.fangraphs, b.bref, b.statcast, b.defense
        if b.profile.is_pitcher:
            if label in {"K%", "BB%"}:
                return pitcher_rate(b, label)[0]
            return {"ERA":basic.get("era",fg.get("ERA")),"WHIP":basic.get("whip",fg.get("WHIP")),"FIP":fg.get("FIP"),"xFIP":fg.get("xFIP"),"fWAR":fg.get("fWAR"),"bWAR":br.get("bWAR"),"ERA+":br.get("ERA+"),"xERA":sc.get("xERA"),"xBA":sc.get("xBA"),"xSLG":sc.get("xSLG"),"xwOBA":sc.get("xwOBA"),"Whiff %":sc.get("Whiff %"),"Chase %":sc.get("Chase %"),"Avg EV Allowed":sc.get("Average Exit Velocity Allowed")}.get(label)
        return {"AVG":basic.get("avg",fg.get("AVG")),"OBP":basic.get("obp",fg.get("OBP")),"SLG":basic.get("slg",fg.get("SLG")),"OPS":basic.get("ops",fg.get("OPS")),"HR":basic.get("homeRuns",fg.get("HR")),"RBI":basic.get("rbi",fg.get("RBI")),"SB":basic.get("stolenBases",fg.get("SB")),"PA":basic.get("plateAppearances",fg.get("PA")),"fWAR":fg.get("fWAR"),"bWAR":br.get("bWAR"),"wRC+":fg.get("wRC+"),"OPS+":br.get("OPS+"),"ISO":fg.get("ISO"),"BABIP":fg.get("BABIP"),"BB%":fg.get("BB%"),"K%":fg.get("K%"),"wOBA":fg.get("wOBA"),"Avg EV":sc.get("Average Exit Velocity"),"Max EV":sc.get("Max Exit Velocity"),"Hard Hit %":sc.get("Hard Hit %"),"Barrel %":sc.get("Barrel %"),"xBA":sc.get("xBA"),"xSLG":sc.get("xSLG"),"xwOBA":sc.get("xwOBA"),"OAA":d.get("OAA"),"Runs Prevented":d.get("Runs Prevented"),"Sprint Speed":sc.get("Sprint Speed Value",sc.get("Sprint Speed"))}.get(label)
    @staticmethod
    def _num(v):
        return finite(str(v).strip().removesuffix(" ft/s").removesuffix("%"))

    @classmethod
    def _format_metric(cls, label, v):
        if v is None: return "—"
        n=cls._num(v)
        if n is None: return "—"
        if label=="OAA": return str(int(round(n)))
        if label=="Sprint Speed": return f"{n:.1f} ft/s"
        if isinstance(v,float): return f"{v:.3f}" if abs(v)<1 else f"{v:.2f}"
        return str(v)
    @classmethod
    def _format(cls,v): return cls._format_metric("",v)

    def _render(self):
        slots=self._visible(); bundles=[self._bundles[i] for i in slots]; labels=self._labels_for(*bundles)
        self.table.setColumnCount(1+len(slots)); self.table.setHorizontalHeaderLabels([tr("Metric")] + [_display(bundle.profile) if bundle else tr(f"Player {chr(65+i)}") for i, bundle in zip(slots, bundles)]); self.table.setRowCount(len(labels))
        for r,label in enumerate(labels):
            self.table.setItem(r,0,QTableWidgetItem(tr(label))); self.table.item(r,0).setData(Qt.ItemDataRole.UserRole, label)
            for c, b in enumerate(bundles, 1):
                item = QTableWidgetItem(tr(self._format_metric(label, self._metric_value(b, label))))
                if b and b.profile.is_pitcher and label in {"K%", "BB%"}:
                    item.setToolTip(pitcher_rate(b, label)[1])
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents(); self._render_insights()

    @staticmethod
    def _clear(layout):
        while layout.count():
            item=layout.takeAt(0); w=item.widget()
            if w: w.deleteLater()
    def refresh_presentation(self):
        for slot in self._selected():
            self._set_player_heading(slot, self._bundles[slot].profile)
        self._render()

    def _render_insights(self, selected=None):
        selected = self._selected() if selected is None else selected
        self._clear(self.insights)
        h=QLabel(tr("League Position")); h.setObjectName("sectionTitle"); self.insights.addWidget(h)
        note=QLabel(tr("선택 시즌 실제 리그 분포 기준 · AVG/wRC+: FanGraphs qualified hitters · Sprint Speed/OAA: Baseball Savant")); note.setObjectName("subtitle"); note.setWordWrap(True); self.insights.addWidget(note)
        hitters=[i for i in selected if not self._bundles[i].profile.is_pitcher]
        for metric in ("AVG","wRC+","Sprint Speed","OAA"):
            card=QGroupBox(tr(metric)); lay=QVBoxLayout(card)
            for i in hitters:
                b=self._bundles[i]; data=self._league_positions.get(i,{}).get(metric,{}) or {}; pct=data.get("percentile"); value=data.get("value",self._metric_value(b,metric))
                row=QHBoxLayout(); name=QLabel(_display(b.profile)); name.setMinimumWidth(120); row.addWidget(name)
                bar = QProgressBar()
                bar.setRange(0, 100)
                bar.setValue(int(round(pct)) if pct is not None else 0)
                if pct is None:
                    bar.setFormat(tr("No data") if i in self._league_positions else tr("Loading…"))
                else:
                    top_share = 100.0 - pct
                    label = (tr("Top <1%") if top_share < 1.0 else
                             tr("Top ~{percent}%").format(percent=round(top_share)))
                    bar.setFormat(label)
                    bar.setToolTip(tr("Share of the comparison group with a strictly higher value; ties count together."))
                if data.get("status") == "failed":
                    bar.setFormat(tr("조회 실패 · 다시 시도"))
                elif data.get("status") == "stale":
                    bar.setFormat(f"{bar.format()} · {tr('이전 값')}")
                if "population" in data:
                    bar.setToolTip(f"{bar.toolTip()}\n{data.get('source', '')} · N = {data['population']} · {data.get('as_of') or '—'}")
                row.addWidget(bar, 1)
                val=QLabel(tr(self._format_metric(metric,value))); val.setMinimumWidth(72); val.setAlignment(Qt.AlignmentFlag.AlignRight); row.addWidget(val); lay.addLayout(row)
            self.insights.addWidget(card)
        h=QLabel(tr("Head-to-Head")); h.setObjectName("sectionTitle"); self.insights.addWidget(h)
        actual=[self._bundles[i] for i in selected]
        if len(actual)<2: self.insights.addWidget(QLabel(tr("두 명 이상의 선수를 불러오면 비교 요약이 표시됩니다."))); return
        if len({b.profile.is_pitcher for b in actual})>1: self.insights.addWidget(QLabel(tr("타자와 투수의 역할별 카테고리 우열은 계산하지 않습니다."))); return
        cats=(('Contact',(('AVG',True),('xBA',True),('K%',False))),('Power',(('SLG',True),('ISO',True),('Barrel %',True),('Hard Hit %',True))),('Discipline',(('BB%',True),('K%',False))),('Speed',(('Sprint Speed',True),('SB',True))),('Defense',(('OAA',True),('Runs Prevented',True))),('Overall',(('wRC+',True),('OPS',True),('fWAR',True),('bWAR',True)))) if not actual[0].profile.is_pitcher else (('Run Prevention',(('ERA',False),('FIP',False),('xERA',False),('ERA+',True))),('Dominance',(('K%',True),('Whiff %',True))),('Command',(('BB%',False),('WHIP',False),('Chase %',True))),('Overall',(('fWAR',True),('bWAR',True))))
        for cat,metrics in cats:
            card = QGroupBox(tr(cat))
            lay = QVBoxLayout(card)
            scores, sample, uneven = self._category_scores(actual, metrics)
            lay.addWidget(QLabel(f"N = {sample}/{len(metrics)}" + (" · N/A" if uneven else "")))
            if scores:
                best = max(scores)
                if not uneven and scores.count(best) == 1:
                    win = QLabel(tr(f"우세: {_display(actual[scores.index(best)].profile)}"))
                    win.setObjectName("insightWinner")
                    lay.addWidget(win)
                for i in sorted(range(len(actual)), key=scores.__getitem__, reverse=True):
                    rank = 1 + sum(value > scores[i] for value in scores)
                    lay.addWidget(QLabel(tr(f"{_display(actual[i].profile)}   #{rank} · {scores[i]:.1f} points")))
            self.insights.addWidget(card)
        self.insights.addStretch()

    @classmethod
    def _category_scores(cls, bundles, metrics):
        """Average tied ranks. Compare only metrics shared by every player."""
        scores = [0.0] * len(bundles)
        sample = 0
        uneven = False
        for label, higher in metrics:
            values = [cls._num(cls._metric_value(b, label)) for b in bundles]
            if None in values:
                uneven |= any(v is not None for v in values)
                continue
            sample += 1
            for i, value in enumerate(values):
                worse = sum(v < value if higher else v > value for v in values)
                scores[i] += 1 + worse + (values.count(value) - 1) / 2
        return ([v / sample for v in scores] if sample else []), sample, uneven
