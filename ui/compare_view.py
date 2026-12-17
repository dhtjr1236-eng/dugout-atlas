from __future__ import annotations

from config.i18n import tr

from typing import Any

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget)

from models.player import PlayerBundle
from services.convenience_features import METRIC_TOOLTIPS
from services.stat_rules import finite, pitcher_rate
from services.player_name_localization import localized_player_name
from services.team_localization import localized_team_name
from ui.components.player_search_box import PlayerSearchBox


def _display(profile):
    return localized_player_name(profile.id, profile.full_name)


_SOURCE = int(Qt.ItemDataRole.UserRole) + 1
_BASIC = {
    "AVG": "avg", "OBP": "obp", "SLG": "slg", "OPS": "ops", "HR": "homeRuns",
    "RBI": "rbi", "SB": "stolenBases", "PA": "plateAppearances", "ERA": "era", "WHIP": "whip",
}
_SAVANT = {
    "Avg EV": "Average Exit Velocity", "Max EV": "Max Exit Velocity",
    "Avg EV Allowed": "Average Exit Velocity Allowed",
    **{key: key for key in ("Barrel %", "Hard Hit %", "xBA", "xSLG", "xwOBA", "Whiff %", "Chase %", "xERA")},
}


class _PlayerHeader(QHeaderView):
    """Keep the full name for export and tooltips; compact only the painted label."""

    def initStyleOptionForIndex(self, option, index):
        super().initStyleOptionForIndex(option, index)
        if index > 0 and option.fontMetrics.horizontalAdvance(option.text) + 24 > self.sectionSize(index):
            slot = self.model().headerData(index, self.orientation(), Qt.ItemDataRole.UserRole)
            if slot is not None:
                option.text = tr(f"Player {slot}")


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
        self._seasons = {}
        self._war_basis = "fWAR"
        self._league_positions: dict[int, dict[str, Any]] = {}
        self._searches, self._name_labels, self._profile_labels, self._panes = {}, {}, {}, {}
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)
        tools = QHBoxLayout()
        title = QLabel(tr("Compare Players"))
        title.setObjectName("title")
        tools.addWidget(title, 1)
        self.add_button = QPushButton(tr("+ 선수 추가"))
        self.add_button.clicked.connect(self._add_slot)
        self.advanced_compare_button = QPushButton(tr("Advanced Compare"))
        self.advanced_compare_button.setProperty("primary", True)
        self.advanced_compare_button.clicked.connect(self.advanced_compare_requested)
        tools.addWidget(self.add_button)
        tools.addWidget(self.advanced_compare_button)
        root.addLayout(tools)

        grid = QGridLayout()
        grid.setSpacing(10)
        root.addLayout(grid)
        for slot in range(self.MAX_PLAYERS):
            pane = self._build_pane(slot)
            self._panes[slot] = pane
            grid.addWidget(pane, slot // 2, slot % 2)
            pane.setVisible(slot < 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.empty = QLabel(tr("Compare 2–4 players by raw metrics, league position and relative strengths."))
        self.empty.setObjectName("subtitle")
        self.empty.setWordWrap(True)
        root.addWidget(self.empty, 1, Qt.AlignmentFlag.AlignTop)
        self.results = QSplitter(Qt.Orientation.Horizontal)
        self.results.setChildrenCollapsible(False)
        self.results.setHandleWidth(8)
        sheet = QWidget()
        left = QVBoxLayout(sheet)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(7)
        filters = QHBoxLayout()
        self.metric_search = QLineEdit()
        self.metric_search.setClearButtonEnabled(True)
        self.metric_search.setPlaceholderText(tr("Find a metric or source"))
        self.metric_search.setAccessibleName(self.metric_search.placeholderText())
        self.shared_only = QCheckBox(tr("Shared only"))
        self.shared_only.setToolTip(tr("Show metrics available for every selected player."))
        self.metric_count = QLabel()
        self.metric_count.setObjectName("scoreKey")
        filters.addWidget(self.metric_search, 1)
        filters.addWidget(self.shared_only)
        filters.addWidget(self.metric_count)
        left.addLayout(filters)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeader(_PlayerHeader(Qt.Orientation.Horizontal, self.table))
        self.table.setAccessibleName(tr("Compare Players"))
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        left.addWidget(self.table, 1)
        self.metric_detail = QLabel()
        self.metric_detail.setWordWrap(True)
        self.metric_detail.setTextFormat(Qt.TextFormat.PlainText)
        self.metric_detail.setObjectName("homeNotice")
        left.addWidget(self.metric_detail)
        self.results.addWidget(sheet)
        self.metric_search.textChanged.connect(self._filter_rows)
        self.shared_only.toggled.connect(self._filter_rows)
        self.table.currentCellChanged.connect(self._show_metric)
        scroll = QScrollArea()
        scroll.setAccessibleName(tr("Comparison Insights"))
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        self.insights = QVBoxLayout(content)
        self.insights.setContentsMargins(2, 0, 4, 0)
        self.insights.setSpacing(8)
        scroll.setWidget(content)
        self.results.addWidget(scroll)
        self.results.setSizes([600, 400])
        root.addWidget(self.results, 1)
        self._render()

    def _build_pane(self, slot: int) -> QWidget:
        pane = QFrame()
        pane.setObjectName("panel")
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(5)
        row = QHBoxLayout()
        caption = QLabel(tr(f"Player {chr(65 + slot)}"))
        caption.setObjectName("scoreKey")
        search = PlayerSearchBox()
        search.setClearButtonEnabled(True)
        search.setAccessibleName(caption.text())
        caption.setBuddy(search)
        row.addWidget(caption)
        row.addWidget(search, 1)
        if slot >= 2:
            remove = QPushButton(tr("제거"))
            remove.clicked.connect(lambda _=False, s=slot: self._remove_slot(s))
            row.addWidget(remove)
        layout.addLayout(row)
        identity = QHBoxLayout()
        name = QLabel()
        name.setObjectName("homeSection")
        profile = QLabel()
        profile.setObjectName("subtitle")
        for label in (name, profile):
            label.setWordWrap(True)
            label.hide()
            identity.addWidget(label)
        identity.setStretch(1, 1)
        layout.addLayout(identity)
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
        self._seasons.pop(slot, None)
        self._league_positions.pop(slot, None)
        self._searches[slot].reset_candidates()
        self._name_labels[slot].hide()
        self._profile_labels[slot].hide()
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

    def set_loading(self, slot, player_id, season=None):
        if slot in self._active_slots:
            self._bundles[slot] = None
            self._seasons[slot] = season
            self._league_positions.pop(slot, None)
            self._profile_labels[slot].hide()
            self._name_labels[slot].show()
            self._name_labels[slot].setText(tr(f"Loading player {player_id}…"))
            self._render()

    def set_load_failed(self, slot):
        if slot in self._active_slots:
            self._name_labels[slot].show()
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
        self._name_labels[slot].show()
        self._profile_labels[slot].show()
        role = tr("Pitcher" if profile.is_pitcher else "Hitter")
        b = self._bundles[slot]
        season = self._seasons.get(slot)
        sample = finite(b.basic.get("battersFaced") if profile.is_pitcher else self._metric_value(b, "PA"))
        parts = [team, profile.position, role, tr(f"Age {profile.age or '—'}")]
        if season:
            parts.append(str(season))
        if sample is not None and sample.is_integer() and sample >= 0:
            parts.append(f"{int(sample):,} {'BF' if profile.is_pitcher else 'PA'}")
        self._profile_labels[slot].setText(" ·  ".join(p for p in parts if p))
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

    @staticmethod
    def _measurement(b, label):
        """Keep a number and its provider together, including MLB/FanGraphs fallbacks."""
        if b is None:
            return None, ""
        if b.profile.is_pitcher and label in {"K%", "BB%"}:
            return pitcher_rate(b, label)
        if label in _BASIC and _BASIC[label] in b.basic:
            return b.basic[_BASIC[label]], "MLB"
        if label in {"bWAR", "ERA+", "OPS+"}:
            return b.bref.get(label), "Baseball-Reference"
        if label in {"OAA", "Runs Prevented"}:
            return b.defense.get(label), "Baseball Savant"
        if label == "Sprint Speed":
            return b.statcast.get("Sprint Speed Value", b.statcast.get(label)), "Baseball Savant"
        if label in _SAVANT:
            return b.statcast.get(_SAVANT[label]), "Baseball Savant"
        if label in _BASIC or label in {"FIP", "xFIP", "fWAR", "wRC+", "ISO", "BABIP", "BB%", "K%", "wOBA"}:
            return b.fangraphs.get(label), "FanGraphs"
        return None, ""

    @classmethod
    def _metric_value(cls, b, label):
        return cls._measurement(b, label)[0]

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
        selected = bool(self._selected())
        self.results.setVisible(selected)
        self.empty.setVisible(not selected)
        if not selected:
            self.table.setRowCount(0)
            self._clear(self.insights)
            return
        slots = self._visible()
        bundles = [self._bundles[i] for i in slots]
        labels = self._labels_for(*bundles)
        current = self.table.item(self.table.currentRow(), 0)
        previous = current.data(Qt.ItemDataRole.UserRole) if current else None
        headers = [tr("Metric")] + [
            _display(b.profile) if b else tr(f"Player {chr(65+i)}") for i, b in zip(slots, bundles)
        ]
        with QSignalBlocker(self.table):
            self.table.setColumnCount(len(headers))
            self.table.setHorizontalHeaderLabels(headers)
            self.table.setRowCount(len(labels))
            for r, label in enumerate(labels):
                metric = QTableWidgetItem(tr(label))
                metric.setData(Qt.ItemDataRole.UserRole, label)
                font = metric.font()
                font.setBold(True)
                metric.setFont(font)
                self.table.setItem(r, 0, metric)
                for c, b in enumerate(bundles, 1):
                    value, source = self._measurement(b, label)
                    text = self._format_metric(label, value)
                    item = QTableWidgetItem(text)
                    if text != "—":
                        item.setData(_SOURCE, source)
                        item.setToolTip(source)
                        item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, source)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    self.table.setItem(r, c, item)
            if previous in labels:
                self.table.setCurrentCell(labels.index(previous), 0)
        self.table.verticalHeader().setDefaultSectionSize(max(30, self.table.fontMetrics().height() + 12))
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setMinimumSectionSize(max(76, header.fontMetrics().horizontalAdvance("00.0 ft/s") + 10))
        for index in range(1, self.table.columnCount()):
            label = self.table.horizontalHeaderItem(index)
            label.setData(Qt.ItemDataRole.UserRole, chr(65 + slots[index - 1]))
            label.setToolTip(label.text())
        self._filter_rows()
        self._render_insights()

    def _filter_rows(self):
        """Filter locally, never re-request or re-rank a player's data."""
        query = self.metric_search.text().casefold().strip()
        active = [col for col, slot in enumerate(self._visible(), 1) if self._bundles[slot] is not None]
        self.shared_only.setEnabled(len(active) >= 2)
        shared = self.shared_only.isEnabled() and self.shared_only.isChecked()
        shown = []
        for row in range(self.table.rowCount()):
            metric = self.table.item(row, 0)
            key = metric.data(Qt.ItemDataRole.UserRole)
            sources = [self.table.item(row, col).data(_SOURCE) or "" for col in active]
            searchable = " ".join([key, metric.text(), *sources, tr(METRIC_TOOLTIPS.get(key, ""))])
            visible = query in searchable.casefold() and (not shared or all(sources))
            self.table.setRowHidden(row, not visible)
            if visible:
                shown.append(row)
        self.metric_count.setText(f"{len(shown)} / {self.table.rowCount()}")
        self.metric_count.setAccessibleName(f"{tr('Metric')} {self.metric_count.text()}")
        if shown and self.table.currentRow() not in shown:
            self.table.setCurrentCell(shown[0], 0)
        self._show_metric()

    def _show_metric(self):
        row = self.table.currentRow()
        if row < 0 or self.table.isRowHidden(row):
            self.metric_detail.setText(tr("No matching metrics. Try another filter."))
            return
        key = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        caption = tr(METRIC_TOOLTIPS.get(key, ""))
        by_provider = {}
        for column, slot in enumerate(self._visible(), 1):
            if self._bundles[slot] is not None:
                source = self.table.item(row, column).data(_SOURCE) or tr("No data")
                by_provider.setdefault(source, []).append(chr(65 + slot))
        sources = "  ·  ".join(
            f"{', '.join(names)}: {provider}" if len(by_provider) > 1 else provider
            for provider, names in by_provider.items()
        )
        # WAR definitions in the glossary already include the provider's name.
        if sources and sources in caption:
            sources = ""
        self.metric_detail.setText("  ·  ".join(filter(None, [tr(key), caption, sources])))

    @staticmethod
    def _clear(layout):
        while layout.count():
            item=layout.takeAt(0); w=item.widget()
            if w:
                w.hide()
                w.deleteLater()
    def refresh_presentation(self):
        for slot in self._selected():
            self._set_player_heading(slot, self._bundles[slot].profile)
        self._render()

    def _render_insights(self, selected=None):
        selected = self._selected() if selected is None else selected
        self._clear(self.insights)
        hitters = [i for i in selected if not self._bundles[i].profile.is_pitcher]
        if hitters:
            h = QLabel(tr("League Position"))
            h.setObjectName("homeSection")
            self.insights.addWidget(h)
            note = QLabel(tr("Selected-season league distribution · AVG/wRC+: FanGraphs qualified hitters · Sprint Speed/OAA: Baseball Savant"))
            note.setObjectName("subtitle")
            note.setWordWrap(True)
            self.insights.addWidget(note)
            self._league_cards(hitters)
        if len(selected) < 2:
            if not hitters:
                self.insights.addWidget(QLabel(tr("Select two players to compare")))
            self.insights.addStretch()
            return
        self._head_to_head(selected)

    def _league_cards(self, hitters):
        for metric in ("AVG","wRC+","Sprint Speed","OAA"):
            card = QGroupBox(tr(metric))
            lay = QVBoxLayout(card)
            lay.setSpacing(5)
            samples = []
            for i in hitters:
                b = self._bundles[i]
                data = self._league_positions.get(i, {}).get(metric, {}) or {}
                pct = finite(data.get("percentile"))
                value = data.get("value", self._metric_value(b, metric))
                if pct is not None and (not 0 <= pct <= 100 or self._num(value) is None or data.get("status") in {"failed", "empty"}):
                    pct = None
                population = finite(data.get("population"))
                if population is not None and population >= 0 and population.is_integer():
                    samples.append((chr(65 + i), f"N = {int(population):,}"))
                    if not population:
                        pct = None
                row = QHBoxLayout()
                name = QLabel(_display(b.profile))
                name.setWordWrap(True)
                name.setMinimumWidth(76)
                row.addWidget(name, 2)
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
                bar.setAccessibleName(f"{name.text()} · {tr(metric)}")
                bar.setObjectName("leaguePositionRate")
                bar.setTextVisible(False)
                bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                bar.setMinimumWidth(24)
                bar.setFixedHeight(7)
                bar.setVisible(pct is not None)
                rank = QLabel(bar.text())
                rank.setToolTip(bar.toolTip())
                rank.setObjectName("scoreKey")
                row.addWidget(bar, 1)
                row.addWidget(rank)
                val = QLabel(self._format_metric(metric, value))
                val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                val.setMinimumWidth(val.fontMetrics().horizontalAdvance("00.0 ft/s") + 4)
                row.addWidget(val)
                lay.addLayout(row)
            if samples:
                same = len(samples) == len(hitters) and len({n for _, n in samples}) == 1
                sample = samples[0][1] if same else "  ·  ".join(f"{slot}: {n}" for slot, n in samples)
                if same:
                    card.setTitle(f"{tr(metric)}   {sample}")
                else:
                    detail = QLabel(sample)
                    detail.setWordWrap(True)
                    detail.setObjectName("subtitle")
                    lay.addWidget(detail)
            self.insights.addWidget(card)

    def _head_to_head(self, selected):
        heading = QLabel(tr("Head-to-Head"))
        heading.setObjectName("homeSection")
        self.insights.addWidget(heading)
        actual = [self._bundles[i] for i in selected]
        if len({b.profile.is_pitcher for b in actual}) > 1:
            note = QLabel(tr("타자와 투수의 역할별 카테고리 우열은 계산하지 않습니다."))
            note.setWordWrap(True)
            self.insights.addWidget(note)
            self.insights.addStretch()
            return
        if actual[0].profile.is_pitcher:
            categories = (
                ("Run Prevention", (("ERA", False), ("FIP", False), ("xERA", False), ("ERA+", True))),
                ("Dominance", (("K%", True), ("Whiff %", True))),
                ("Command", (("BB%", False), ("WHIP", False), ("Chase %", True))),
            )
            overall = ()
        else:
            categories = (
                ("Contact", (("AVG", True), ("xBA", True), ("K%", False))),
                ("Power", (("SLG", True), ("ISO", True), ("Barrel %", True), ("Hard Hit %", True))),
                ("Discipline", (("BB%", True), ("K%", False))),
                ("Speed", (("Sprint Speed", True), ("SB", True))),
                ("Defense", (("OAA", True), ("Runs Prevented", True))),
            )
            overall = (("wRC+", True), ("OPS", True))
        for category, metrics in categories:
            card = QGroupBox(tr(category))
            QVBoxLayout(card).addWidget(self._score_rows(actual, metrics))
            self.insights.addWidget(card)

        # Alternative WAR definitions describe the same dimension. Never give
        # that dimension double weight or substitute a missing value silently.
        card = QGroupBox(tr("Overall"))
        layout = QVBoxLayout(card)
        basis = QComboBox()
        basis.setAccessibleName(tr("Overall") + " · WAR")
        basis.addItem("fWAR   ·   FanGraphs", "fWAR")
        basis.addItem("bWAR   ·   Baseball-Reference", "bWAR")
        basis.setCurrentIndex(basis.findData(self._war_basis))
        layout.addWidget(basis)

        def show_overall():
            self._war_basis = basis.currentData()
            if layout.count() > 1:
                old = layout.takeAt(1).widget()
                old.setParent(None)
                old.deleteLater()
            layout.addWidget(self._score_rows(actual, (*overall, (self._war_basis, True))))

        show_overall()
        basis.currentIndexChanged.connect(show_overall)
        self.insights.addWidget(card)
        self.insights.addStretch()

    def _score_rows(self, actual, metrics):
        body = QWidget()
        body.setObjectName("hudContent")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        scores, sample, uneven = self._category_scores(actual, metrics)
        available = [key for key, _ in metrics if all(self._num(self._metric_value(b, key)) is not None for b in actual)]
        coverage = QLabel(f"{tr('Shared metrics')}  {sample}/{len(metrics)}   ·   " +
                          (", ".join(available) if available else tr("No data")))
        coverage.setObjectName("subtitle")
        coverage.setWordWrap(True)
        lay.addWidget(coverage)
        if scores:
            best = max(scores)
            if not uneven and scores.count(best) == 1:
                win = QLabel(tr(f"우세: {_display(actual[scores.index(best)].profile)}"))
                win.setObjectName("insightWinner")
                win.setWordWrap(True)
                lay.addWidget(win)
            for i in sorted(range(len(actual)), key=scores.__getitem__, reverse=True):
                rank = 1 + sum(value > scores[i] for value in scores)
                line = QHBoxLayout()
                name = QLabel(_display(actual[i].profile))
                name.setWordWrap(True)
                line.addWidget(name, 1)
                line.addWidget(QLabel(f"#{rank}   ·   {scores[i]:.1f}" + tr(" points")))
                lay.addLayout(line)
        return body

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
