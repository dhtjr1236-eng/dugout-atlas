from __future__ import annotations

from services.player_name_localization import localized_player_name, localized_player_team
from config.i18n import tr, tr_list

import html
import math
from typing import Any

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PyQt6.QtCore import QEvent, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from charts.batter_charts import (
    barrel_percentage,
    exit_velocity_distribution,
    hard_hit_percentage,
)
from charts.pitcher_charts import pitch_usage, run_value, velocity_history, whiff_by_pitch
from charts.smooth_spline_chart import ModernSplineChart
from models.player import PlayerBundle
from services.stat_rules import pitcher_rate
from ui.components import StatCard, HudPanel
from ui.components.profile_portrait import ProfilePortrait
from ui.widgets.metric_grid import MetricGrid, format_value
from ui.pitch_analysis_view import PitchAnalysisView
from ui.widgets.player_presentation import ActivePageTabs, WarCard, fit_table


class PlayerView(QWidget):
    progress = pyqtSignal(object)
    pitch_analysis_requested = pyqtSignal()
    trend_period_changed = pyqtSignal(str)
    trend_season_changed = pyqtSignal(int)
    pitcher_statcast_period_changed = pyqtSignal(str)

    PERIOD_LABELS = {
        "yearly": "Yearly · last 6 seasons",
        "monthly": "Monthly · selected season",
        "daily": "Daily · recent 14 games",
    }
    PITCHER_STATCAST_LABELS = {
        "yearly": "Yearly · selected season",
        "monthly": "Monthly · latest active month",
        "daily": "Daily · latest appearance",
    }

    def __init__(self) -> None:
        super().__init__()
        self._bundle: PlayerBundle | None = None
        self._war_pending = False
        self._trend_rows: list[dict[str, Any]] = []
        self._pitcher_period_payload: dict[str, Any] = {}

        self.setObjectName("playerPage")
        self.setStyleSheet("QWidget#playerPage QGroupBox QLabel { background: transparent; }")
        root = QVBoxLayout(self)
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        self.preview.setMargin(20)
        self.preview.hide()
        root.addWidget(self.preview)
        scroll = QScrollArea()
        self.scroll = scroll
        scroll.viewport().installEventFilter(self)
        scroll.setWidgetResizable(True)
        self.content = QWidget()
        self.layout = QVBoxLayout(self.content)
        self.layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        self.name_label = QLabel(tr("Select a player"))
        self.name_label.setObjectName("title")
        self.profile_label = QLabel(tr("Search by name or click a lineup player."))
        self.profile_label.setObjectName("subtitle")
        self.name_label.setWordWrap(True)
        self.name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.profile_label.setWordWrap(True)
        self.hero = HudPanel()
        self.hero_grid = QGridLayout(self.hero)
        self.hero_grid.setContentsMargins(22, 22, 22, 22)
        self.hero_grid.setSpacing(20)
        self.identity = QWidget()
        self.identity.setObjectName('hudContent')
        identity_row = QHBoxLayout(self.identity)
        identity_row.setContentsMargins(0, 0, 0, 0)
        self.portrait = ProfilePortrait()
        identity_row.addWidget(self.portrait)
        self.identity_layout = QVBoxLayout()
        self.profile_heading = QLabel(tr('01 / PLAYER PROFILE'))
        self.profile_heading.setObjectName('hudEyebrow')
        self.identity_layout.addWidget(self.profile_heading)
        self.identity_layout.addWidget(self.name_label)
        self.identity_layout.addWidget(self.profile_label)
        identity_row.addLayout(self.identity_layout, 1)
        self.hero_grid.addWidget(self.identity, 0, 0)
        self.layout.addWidget(self.hero)

        self.summary_grid = QGridLayout()
        self.summary_container = QWidget()
        self.summary_container.setObjectName('hudContent')
        self.summary_container.setLayout(self.summary_grid)
        self.summary_grid.setContentsMargins(0, 0, 0, 0)
        self.summary_grid.setSpacing(12)
        self.war_card = WarCard()
        self.summary_cards = [
            StatCard(tr("OPS"), "—", "", ""),
            self.war_card,
            StatCard(tr("Exit Velocity"), "—", "", ""),
            StatCard(tr("Hard Hit %"), "—", "", ""),
        ]
        for column, card in enumerate(self.summary_cards):
            self.summary_grid.addWidget(card, column // 2, column % 2)
        self.hero_grid.addWidget(self.summary_container, 0, 1)
        self.hero_grid.setColumnStretch(0, 1)
        self.hero_grid.setColumnStretch(1, 1)
        self._summary_columns = 2
        self._hero_stacked = False

        self.basic_box, self.basic_grid = self._metric_box("Basic Stats")
        self.basic_box.hide()
        self.advanced_box, self.advanced_grid = self._metric_box(
            "FanGraphs / Baseball Reference"
        )
        self.statcast_box, self.statcast_grid = self._metric_box("Statcast")

        self.pitcher_statcast_controls = QWidget()
        pitcher_statcast_layout = QHBoxLayout(self.pitcher_statcast_controls)
        pitcher_statcast_layout.setContentsMargins(0, 0, 0, 0)
        pitcher_statcast_layout.addWidget(QLabel(tr("Pitcher Statcast period:")))
        self.pitcher_statcast_period = QComboBox()
        self.pitcher_statcast_period.addItem(tr("Yearly"), "yearly")
        self.pitcher_statcast_period.addItem(tr("Monthly"), "monthly")
        self.pitcher_statcast_period.addItem(tr("Daily"), "daily")
        self.pitcher_statcast_period.setToolTip(
            tr("Yearly: selected season · Monthly: latest month with a Statcast appearance · "
            "Daily: latest Statcast appearance date")
        )
        pitcher_statcast_layout.addWidget(self.pitcher_statcast_period)
        self.pitcher_statcast_status = QLabel(tr(self.PITCHER_STATCAST_LABELS["yearly"]))
        self.pitcher_statcast_status.setObjectName("subtitle")
        pitcher_statcast_layout.addWidget(self.pitcher_statcast_status)
        pitcher_statcast_layout.addStretch()
        self.layout.addWidget(self.pitcher_statcast_controls)

        self.defense_box, self.defense_grid = self._metric_box("Defense")

        self.pitch_box = QGroupBox(tr("Pitch Arsenal"))
        pitch_layout = QVBoxLayout(self.pitch_box)
        self.pitch_table = QTableWidget(0, 10)
        self.pitch_table.setHorizontalHeaderLabels(
            tr_list([
                "Pitch",
                "Usage %",
                "Avg Velo",
                "Max Velo",
                "Spin",
                "Run Value",
                "Whiff %", "Pitches", "Swings", "Velocity N",
            ])
        )
        self.pitch_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        pitch_layout.addWidget(self.pitch_table)
        self.layout.addWidget(self.pitch_box)

        self.trend_controls = QWidget()
        trend_layout = QHBoxLayout(self.trend_controls)
        trend_layout.setContentsMargins(0, 0, 0, 0)
        trend_layout.addWidget(QLabel(tr("WAR / wRC+ trend:")))
        self.trend_period = QComboBox()
        self.trend_period.addItem(tr("Yearly"), "yearly")
        self.trend_period.addItem(tr("Monthly"), "monthly")
        self.trend_period.addItem(tr("Daily"), "daily")
        self.trend_period.setToolTip(
            tr("Yearly: six seasons · Monthly: current season · "
            "Daily: exact FanGraphs date-range values for the recent 14 games")
        )
        self.trend_season = QComboBox()
        self.trend_season.setObjectName("trendSeason")
        self.trend_season.setToolTip(tr("Select season for WAR / wRC+ trend"))
        trend_layout.addWidget(self.trend_period)
        trend_layout.addWidget(QLabel(tr("Season:")))
        trend_layout.addWidget(self.trend_season)
        self.trend_status = QLabel(tr(self.PERIOD_LABELS["yearly"]))
        self.trend_status.setObjectName("subtitle")
        trend_layout.addWidget(self.trend_status)
        trend_layout.addStretch()
        self.layout.addWidget(self.trend_controls)

        self.chart_tabs = ActivePageTabs()
        self.analysis_panel = HudPanel()
        analysis_panel_layout = QVBoxLayout(self.analysis_panel)
        analysis_panel_layout.setContentsMargins(22, 22, 22, 22)
        self.analysis_heading = QLabel(tr('02 / PLAYER ANALYSIS'))
        self.analysis_heading.setObjectName('hudEyebrow')
        analysis_panel_layout.addWidget(self.analysis_heading)
        self.layout.removeWidget(self.trend_controls)
        self.layout.removeWidget(self.pitcher_statcast_controls)
        analysis_panel_layout.addWidget(self.trend_controls)
        analysis_panel_layout.addWidget(self.pitcher_statcast_controls)
        analysis_panel_layout.addWidget(self.chart_tabs)
        self.layout.insertWidget(1, self.analysis_panel)
        self.analysis_panel.hide()

        self.pitch_analysis_box = QGroupBox(tr("Pitch analysis"))
        analysis_layout = QVBoxLayout(self.pitch_analysis_box)
        self.pitch_analysis = PitchAnalysisView()
        self.pitch_analysis.requested.connect(self.pitch_analysis_requested.emit)
        analysis_layout.addWidget(self.pitch_analysis)
        self.layout.addWidget(self.pitch_analysis_box)
        self.pitch_analysis_box.hide()

        self.source_box = QGroupBox(tr("Data Sources"))
        source_layout = QVBoxLayout(self.source_box)
        self.source_label = QLabel(tr(""))
        self.source_label.setWordWrap(True)
        self.source_label.setOpenExternalLinks(True)
        self.source_label.setTextFormat(self.source_label.textFormat())
        source_layout.addWidget(self.source_label)
        self.layout.addWidget(self.source_box)

        self.error_label = QLabel(tr(""))
        self.error_label.setWordWrap(True)
        self.error_label.setObjectName("subtitle")
        self.layout.addWidget(self.error_label)
        self.layout.addStretch()
        scroll.setWidget(self.content)
        root.addWidget(scroll)
        self.pitch_box.hide()
        self.defense_box.hide()
        self.trend_controls.hide()
        self.pitcher_statcast_controls.hide()

        self.trend_period.currentIndexChanged.connect(self._on_trend_period_changed)
        self.trend_season.currentIndexChanged.connect(self._on_trend_season_changed)
        self.pitcher_statcast_period.currentIndexChanged.connect(
            self._on_pitcher_statcast_period_changed
        )

    def _metric_box(self, title: str) -> tuple[QGroupBox, MetricGrid]:
        box = QGroupBox(tr(title))
        layout = QVBoxLayout(box)
        grid = MetricGrid(columns=4)
        layout.addWidget(grid)
        self.layout.addWidget(box)
        return box, grid

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, 'summary_container'):
            self._reflow_profile(self.scroll.viewport().width())

    def eventFilter(self, watched, event):
        if (hasattr(self, 'summary_container') and watched is self.scroll.viewport()
                and event.type() == QEvent.Type.Resize):
            self._reflow_profile(event.size().width())
        return super().eventFilter(watched, event)

    def _reflow_profile(self, available) -> None:
        if not hasattr(self, 'summary_container'):
            return
        required = max(250, max(card.value_label.fontMetrics().horizontalAdvance('000.0') +
                               card.unit_label.fontMetrics().horizontalAdvance('mph') + 60
                               for card in self.summary_cards))
        for canvas in self.chart_tabs.findChildren(QWidget, 'playerOverviewChart'):
            canvas.setFixedHeight(self._chart_height(available))
        self.chart_tabs.fit_page()
        stacked = available < required * 2 + 540
        if stacked != self._hero_stacked:
            self._hero_stacked = stacked
            self.hero_grid.addWidget(self.summary_container, 1 if stacked else 0, 0 if stacked else 1)
            self.hero_grid.setColumnStretch(1, 0 if stacked else 1)
        columns = 1 if stacked and available < required * 2 + 90 else 2
        if columns != self._summary_columns:
            self._summary_columns = columns
            for index, card in enumerate(self.summary_cards):
                self.summary_grid.addWidget(card, index // columns, index % columns)
            for column in range(2):
                self.summary_grid.setColumnStretch(column, 1 if column < columns else 0)

    def set_loading(self, player_id: int) -> None:
        self._war_pending = True
        self.war_card.loading()
        self.portrait.clear_photo()
        self.name_label.setText(tr(f"Loading player {player_id}…"))
        self.profile_label.setText(
            tr("Collecting MLB, FanGraphs, Baseball Reference and Statcast data.")
        )

    def show_preview(self, season, bundle, states):
        """Show only the new request's data while providers are still loading."""
        self._war_pending = True
        self.war_card.loading()
        p = bundle.profile
        fields = (("ERA", "era"), ("WHIP", "whip"), ("SO", "strikeOuts")) if p.is_pitcher else (
            ("AVG", "avg"), ("OBP", "obp"), ("SLG", "slg"), ("OPS", "ops"), ("HR", "homeRuns"))
        basic = " · ".join(f"{label} {format_value(bundle.basic.get(key))}" for label, key in fields)
        descriptions = {"loading": tr("Loading…"), "failed": tr("Failed"), "ok": "✓",
                        "partial": tr("Partial"), "empty": tr("No data")}
        labels = {"MLB": "MLB", "fangraphs": "FanGraphs", "bref": "Baseball-Reference",
                  "statcast": "Statcast", "history": tr("fWAR"), "pitch_table": tr("Pitch Arsenal"),
                  "velocity_history": tr("Velocity"), "defense": tr("Defense")}
        status = " · ".join(f"{labels.get(k, k)} {descriptions[v]}" for k, v in states.items())
        stats = " · ".join(f"{key} {format_value(data[key])}" for data, key in (
            (bundle.fangraphs, "fWAR"), (bundle.bref, "bWAR"), (bundle.statcast, "xBA"),
            (bundle.defense, "OAA")) if data.get(key) is not None)
        display_name = localized_player_name(p.id, p.full_name)
        team = localized_player_team(p.full_name, p.team, season)
        title = html.escape(f"{display_name} · {season} · {team} · {p.position}")
        self.preview.setText(f"<h2>{title}</h2><p>{html.escape(basic)}</p><p>{html.escape(stats)}</p>"
                             f"<p>{html.escape(status)}</p>")
        self.scroll.hide()
        self.preview.show()

    def end_preview(self):
        self.preview.hide()
        self.scroll.show()

    def _set_player_heading(self, profile) -> None:
        self.name_label.setText(localized_player_name(profile.id, profile.full_name))
        team = localized_player_team(profile.full_name, profile.team)
        hand = f"Bats: {profile.bats or '—'}  |  Throws: {profile.throws or '—'}"
        self.profile_label.setText(tr(f"{team or '—'}  |  {profile.position or '—'}  |  Age {profile.age or '—'}  |  {hand}"))

    def refresh_presentation(self) -> None:
        if self._bundle is not None and not self._war_pending:
            self._set_player_heading(self._bundle.profile)

    def set_bundle(self, bundle: PlayerBundle) -> None:
        self.end_preview()
        previous_id = self._bundle.profile.id if self._bundle is not None else None
        keep_period = previous_id == bundle.profile.id
        selected_period = self.current_trend_period if keep_period else "yearly"
        selected_pitcher_period = (
            self.current_pitcher_statcast_period if keep_period else "yearly"
        )
        existing_trend = list(self._trend_rows) if keep_period else []
        existing_pitcher_payload = dict(self._pitcher_period_payload) if keep_period else {}

        self._bundle = bundle
        self._war_pending = False
        self.analysis_panel.show()
        profile = bundle.profile
        self.portrait.set_profile(profile)
        self.pitch_analysis.reset()
        self.pitch_analysis_box.setVisible(profile.is_pitcher)
        self._set_player_heading(profile)

        if profile.is_pitcher:
            self.trend_controls.hide()
            self.pitcher_statcast_controls.show()
            self.pitcher_statcast_period.blockSignals(True)
            index = self.pitcher_statcast_period.findData(selected_pitcher_period)
            self.pitcher_statcast_period.setCurrentIndex(max(index, 0))
            self.pitcher_statcast_period.blockSignals(False)
            if selected_pitcher_period == "yearly" or not existing_pitcher_payload:
                self._pitcher_period_payload = {}
                self.pitcher_statcast_status.setText(
                    tr(self.PITCHER_STATCAST_LABELS["yearly"])
                )
                self._show_pitcher(bundle)
            else:
                self._pitcher_period_payload = existing_pitcher_payload
                label = str(
                    existing_pitcher_payload.get("label")
                    or self.PITCHER_STATCAST_LABELS[selected_pitcher_period]
                )
                self.pitcher_statcast_status.setText(
                    tr(f"{selected_pitcher_period.title()} · {label}")
                )
                self._show_pitcher(bundle, existing_pitcher_payload)
        else:
            self.pitcher_statcast_controls.hide()
            self._pitcher_period_payload = {}
            self.trend_controls.show()
            self.trend_period.blockSignals(True)
            index = self.trend_period.findData(selected_period)
            self.trend_period.setCurrentIndex(max(index, 0))
            self.trend_period.blockSignals(False)
            years = sorted({int(row["Season"]) for row in bundle.history if row.get("Season") is not None})
            if not years:
                years = [int(row["Season"]) for row in bundle.history if str(row.get("Season", "")).isdigit()]
            self.trend_season.blockSignals(True)
            prior_season = self.trend_season.currentData()
            self.trend_season.clear()
            for year in years:
                self.trend_season.addItem(str(year), year)
            target_season = prior_season if prior_season in years else (years[0] if years else None)
            self.trend_season.setCurrentIndex(self.trend_season.findData(target_season))
            self.trend_season.blockSignals(False)
            self.trend_season.setVisible(True)
            if not existing_trend:
                self._trend_rows = [
                    {"Period": str(row.get("Season")), **row}
                    for row in bundle.history
                    if row.get("Season") is not None
                ]
            else:
                self._trend_rows = existing_trend
            self.trend_status.setText(tr(self.PERIOD_LABELS[selected_period]))
            self._show_batter(bundle)

        self._show_sources(bundle)
        self.error_label.setText(
            tr("Some sources were unavailable: " + " | ".join(bundle.errors)
            if bundle.errors
            else "")
        )

    @property
    def current_bundle(self) -> PlayerBundle | None:
        return self._bundle

    @property
    def current_trend_period(self) -> str:
        return str(self.trend_period.currentData() or "yearly")

    @property
    def current_trend_season(self) -> int | None:
        value = self.trend_season.currentData()
        return int(value) if value is not None else None

    @property
    def current_pitcher_statcast_period(self) -> str:
        return str(self.pitcher_statcast_period.currentData() or "yearly")

    def set_trend_loading(self, period: str) -> None:
        if self.current_trend_period != period:
            return
        label = self.PERIOD_LABELS.get(period, period)
        self.trend_status.setText(tr(f"Loading FanGraphs {label.lower()}…"))

    def set_trend(self, period: str, rows: list[dict[str, Any]]) -> None:
        if self.current_trend_period != period or self._bundle is None:
            return
        self._trend_rows = rows
        if period == "monthly":
            season = next((row.get("Season") for row in rows if row.get("Season") is not None), None)
            if season is not None:
                self.trend_status.setText(tr(f"Monthly · {season}"))
            else:
                self.trend_status.setText(tr("No monthly data for selected season"))
        self.trend_status.setText(tr(self.PERIOD_LABELS.get(period, period)))
        if not self._bundle.profile.is_pitcher:
            self._render_batter_charts(self._bundle)

    def set_pitcher_statcast_loading(self, period: str) -> None:
        if self.current_pitcher_statcast_period != period:
            return
        label = self.PITCHER_STATCAST_LABELS.get(period, period)
        self.pitcher_statcast_status.setText(tr(f"Loading Statcast {label.lower()}…"))

    def set_pitcher_statcast_period(
        self, period: str, payload: dict[str, Any]
    ) -> None:
        if (
            self._bundle is None
            or not self._bundle.profile.is_pitcher
            or self.current_pitcher_statcast_period != period
        ):
            return
        self._pitcher_period_payload = payload
        label = str(payload.get("label") or self.PITCHER_STATCAST_LABELS.get(period, period))
        self.pitcher_statcast_status.setText(tr(f"{period.title()} · {label}"))
        self._show_pitcher(self._bundle, payload)

    def _on_trend_period_changed(self) -> None:
        if self._bundle is None or self._bundle.profile.is_pitcher:
            return
        period = self.current_trend_period
        self.trend_season.setVisible(True)
        if period == "yearly":
            self.set_trend_loading(period)
            self.trend_period_changed.emit(period)
            return
        self.set_trend_loading(period)
        self.trend_period_changed.emit(period)

    def _on_trend_season_changed(self) -> None:
        if self.current_trend_season is not None:
            self.trend_season_changed.emit(self.current_trend_season)

    def _on_pitcher_statcast_period_changed(self) -> None:
        if self._bundle is None or not self._bundle.profile.is_pitcher:
            return
        period = self.current_pitcher_statcast_period
        if period == "yearly":
            self._pitcher_period_payload = {}
            self.pitcher_statcast_status.setText(tr(self.PITCHER_STATCAST_LABELS[period]))
            self._show_pitcher(self._bundle)
            return
        self.set_pitcher_statcast_loading(period)
        self.pitcher_statcast_period_changed.emit(period)

    def _show_batter(self, bundle: PlayerBundle) -> None:
        basic = bundle.basic
        fg = bundle.fangraphs
        bref = bundle.bref
        sc = bundle.statcast
        defense = bundle.defense
        self.pitch_box.hide()
        self.defense_box.show()
        self._update_summary_cards(bundle)

        self.basic_grid.set_metrics(
            [
                ("AVG", basic.get("avg", fg.get("AVG")), False),
                ("OBP", basic.get("obp", fg.get("OBP")), False),
                ("SLG", basic.get("slg", fg.get("SLG")), False),
                ("OPS", basic.get("ops", fg.get("OPS")), False),
                ("HR", basic.get("homeRuns", fg.get("HR")), False),
                ("RBI", basic.get("rbi", fg.get("RBI")), False),
                ("SB", basic.get("stolenBases", fg.get("SB")), False),
                ("PA", basic.get("plateAppearances", fg.get("PA")), False),
            ]
        )
        self.advanced_grid.set_metrics(
            [
                ("fWAR", fg.get("fWAR"), False),
                ("bWAR", bref.get("bWAR"), False),
                ("wRC+", fg.get("wRC+"), False),
                ("OPS+", bref.get("OPS+"), False),
                ("ISO", fg.get("ISO"), False),
                ("BABIP", fg.get("BABIP"), False),
                ("BB%", fg.get("BB%"), True),
                ("K%", fg.get("K%"), True),
                ("wOBA", fg.get("wOBA"), False),
            ]
        )
        self.statcast_grid.set_metrics(
            [
                ("Avg EV", sc.get("Average Exit Velocity"), False),
                ("Max EV", sc.get("Max Exit Velocity"), False),
                ("Hard Hit %", sc.get("Hard Hit %"), True),
                ("Barrel %", sc.get("Barrel %"), True),
                ("Sweet Spot %", sc.get("Sweet Spot %"), True),
                ("xBA", sc.get("xBA"), False),
                ("xSLG", sc.get("xSLG"), False),
                ("xwOBA", sc.get("xwOBA"), False),
                ("Chase %", sc.get("Chase %"), True),
                ("Whiff %", sc.get("Whiff %"), True),
            ]
        )
        self.defense_grid.set_metrics(
            [
                ("OAA", defense.get("OAA"), False),
                ("Runs Prevented", defense.get("Runs Prevented"), False),
                ("Fielding Run Value", defense.get("Fielding Run Value"), False),
                ("Arm Value", defense.get("Arm Value"), False),
            ]
        )
        self._render_batter_charts(bundle)

    def _render_batter_charts(self, bundle: PlayerBundle) -> None:
        sc = bundle.statcast
        war_chart = self._trend_chart("WAR")
        wrc_chart = self._trend_chart("wRC+")
        self._set_charts(
            [
                ("Exit Velocity", exit_velocity_distribution(sc)),
                ("Barrel %", barrel_percentage(sc)),
                ("Hard Hit %", hard_hit_percentage(sc)),
                ("WAR", war_chart),
                ("wRC+", wrc_chart),
            ]
        )

    def _trend_chart(self, metric: str) -> ModernSplineChart:
        chart = ModernSplineChart()

        rows: list[tuple[str, float]] = []
        for row in self._trend_rows:
            value = row.get(metric)
            if value is None:
                continue
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(number):
                rows.append((str(row.get("Period") or len(rows) + 1), number))

        chart.setProperty("hasSeries", bool(rows))
        chart.plot_trend(range(len(rows)), [value for _, value in rows], label=metric)
        chart.ax.set_title(tr(f"{metric} Trend"))
        chart.ax.set_ylabel(tr(metric))
        chart.ax.set_xlabel(tr("Period"))
        if metric == "wRC+":
            chart.ax.axhline(100, linestyle="--", linewidth=1, color="#64748B")
        if rows:
            chart.ax.set_xticks(range(len(rows)), [label for label, _ in rows])
            chart.ax.tick_params(axis="x", rotation=45 if len(rows) > 8 else 0)
        chart.fig.tight_layout(pad=1.8)
        chart.draw_idle()
        return chart

    def _update_summary_cards(self, bundle: PlayerBundle) -> None:
        basic, fg, sc = bundle.basic, bundle.fangraphs, bundle.statcast
        is_pitcher = bundle.profile.is_pitcher
        if is_pitcher:
            era = basic.get("era") if basic.get("era") is not None else fg.get("ERA")
            values = (
                (tr("ERA"), era, "", ""),
                None,
                (tr("Avg EV Allowed"), sc.get("Average Exit Velocity Allowed"), tr("mph"), ""),
                (tr("Whiff %"), sc.get("Whiff %"), "", ""),
            )
            percent_indexes = {3}
        else:
            ops = basic.get("ops") if basic.get("ops") is not None else fg.get("OPS")
            values = (
                (tr("OPS"), ops, "", ""),
                None,
                (tr("Exit Velocity"), sc.get("Average Exit Velocity"), tr("mph"), ""),
                (tr("Hard Hit %"), sc.get("Hard Hit %"), "", ""),
            )
            percent_indexes = {3}

        if not self._war_pending:
            self.war_card.bind(bundle)
        for index, item in enumerate(values):
            if item is None:
                continue
            title, value, unit, subtext = item
            display_value = format_value(value, percent=index in percent_indexes)
            display_unit = unit if value is not None else ""
            if index == 2 and value is not None:
                try:
                    display_value = f"{float(value):.1f}"
                except (TypeError, ValueError):
                    pass
            if index == 0 and is_pitcher and value is not None:
                try:
                    display_value = f"{float(value):.2f}"
                except (TypeError, ValueError):
                    pass
            self.summary_cards[index].set_values(title, display_value, display_unit, subtext)

    def _show_pitcher(
        self, bundle: PlayerBundle, period_payload: dict[str, Any] | None = None
    ) -> None:
        basic = bundle.basic
        fg = bundle.fangraphs
        bref = bundle.bref
        sc = (
            period_payload.get("statcast", {})
            if period_payload is not None
            else bundle.statcast
        )
        pitch_rows = (
            period_payload.get("pitch_table", [])
            if period_payload is not None
            else bundle.pitch_table
        )
        velocity_rows = (
            period_payload.get("velocity_history", [])
            if period_payload is not None
            else bundle.velocity_history
        )
        self.defense_box.hide()
        self.pitch_box.show()
        self._update_summary_cards(bundle)
        k_pct, k_source = pitcher_rate(bundle, "K%")
        bb_pct, bb_source = pitcher_rate(bundle, "BB%")
        self.basic_grid.setToolTip(f"K% · {k_source or '—'}\nBB% · {bb_source or '—'}")
        self.basic_grid.set_metrics(
            [
                ("ERA", basic.get("era", fg.get("ERA")), False),
                ("FIP", fg.get("FIP"), False),
                ("xFIP", fg.get("xFIP"), False),
                ("WHIP", basic.get("whip", fg.get("WHIP")), False),
                ("K%", k_pct, True),
                ("BB%", bb_pct, True),
            ]
        )
        self.advanced_grid.set_metrics(
            [
                ("fWAR", fg.get("fWAR"), False),
                ("bWAR", bref.get("bWAR"), False),
                ("ERA+", bref.get("ERA+"), False),
            ]
        )
        self.statcast_grid.set_metrics(
            [
                ("xERA", sc.get("xERA"), False),
                ("xBA", sc.get("xBA"), False),
                ("xSLG", sc.get("xSLG"), False),
                ("xwOBA", sc.get("xwOBA"), False),
                ("Whiff %", sc.get("Whiff %"), True),
                ("Chase %", sc.get("Chase %"), True),
                ("Avg EV Allowed", sc.get("Average Exit Velocity Allowed"), False),
            ]
        )
        self._fill_pitch_table(pitch_rows)
        self._set_charts(
            [
                ("Pitch Usage", pitch_usage(pitch_rows)),
                ("Run Value", run_value(pitch_rows)),
                ("Velocity", velocity_history(velocity_rows)),
                ("Whiff %", whiff_by_pitch(pitch_rows)),
            ]
        )

    def _fill_pitch_table(self, rows: list[dict[str, Any]]) -> None:
        self.pitch_table.setRowCount(len(rows))
        keys = [
            "pitch_type",
            "Usage %",
            "Avg Velocity",
            "Max Velocity",
            "Spin Rate",
            "Run Value",
            "Whiff %", "Pitches", "Swings", "Velocity N",
        ]
        for row_index, row in enumerate(rows):
            for col, key in enumerate(keys):
                value = row.get(key)
                if value is None:
                    text = "—"
                elif isinstance(value, float):
                    text = (
                        f"{value:.1f}"
                        if key in {"Usage %", "Avg Velocity", "Max Velocity", "Whiff %"}
                        else f"{value:.2f}"
                    )
                else:
                    text = str(value)
                self.pitch_table.setItem(row_index, col, QTableWidgetItem(tr(text)))
        self.pitch_table.resizeColumnsToContents()
        fit_table(self.pitch_table, 290)

    def _set_charts(self, charts: list[tuple[str, Figure | QWidget]]) -> None:
        from matplotlib import pyplot as plt
        selected = self.chart_tabs.currentIndex()
        while self.chart_tabs.count():
            widget = self.chart_tabs.widget(0)
            self.chart_tabs.removeTab(0)
            widget.deleteLater()
        for title, figure in charts:
            holder = QWidget()
            layout = QVBoxLayout(holder)
            layout.setContentsMargins(4, 4, 4, 4)
            if isinstance(figure, Figure):
                # These chart builders create pyplot figures. The tab takes ownership;
                # do not retain unused managers or render plot chrome for a missing series.
                has_data = any(axis.has_data() for axis in figure.axes)
                plt.close(figure)
                canvas = FigureCanvasQTAgg(figure) if has_data else None
            else:
                canvas = figure if figure.property("hasSeries") is not False else None
                if canvas is None:
                    figure.deleteLater()
            if canvas is None:
                empty = QLabel(tr("No data"))
                empty.setObjectName("subtitle")
                empty.setMargin(8)
                layout.addWidget(empty)
            else:
                canvas.setObjectName("playerOverviewChart")
                canvas.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                canvas.setFixedHeight(self._chart_height(self.scroll.viewport().width()))
                layout.addWidget(canvas)
            self.chart_tabs.addTab(holder, tr(title))
        if 0 <= selected < self.chart_tabs.count():
            self.chart_tabs.setCurrentIndex(selected)
        self.chart_tabs.fit_page()

    @staticmethod
    def _chart_height(width):
        return min(320, max(240, int(width * .33)))

    def _show_sources(self, bundle: PlayerBundle) -> None:
        entries: list[dict[str, Any]] = []
        rows: list[str] = []
        providers = (
            ("FanGraphs", bundle.fangraphs),
            ("Baseball-Reference", bundle.bref),
            ("Baseball Savant / Statcast", bundle.statcast),
            ("Baseball Savant Defense", bundle.defense),
        )
        for provider_name, container in providers:
            if not isinstance(container, dict):
                continue
            status = str(container.get("_status") or "").strip().lower()
            label = {
                "ok": "● Available",
                "partial": "◐ Partial",
                "unavailable": "⚠ Unavailable",
            }.get(status, "● Available" if container else "⚠ No data")
            rows.append(f"<b>{html.escape(provider_name)}</b>: {html.escape(label)}")
            one = container.get("_source")
            if isinstance(one, dict):
                entries.append(one)
            many = container.get("_sources")
            if isinstance(many, list):
                entries.extend(item for item in many if isinstance(item, dict))

        seen: set[tuple[str, str]] = set()
        for entry in entries:
            name = str(entry.get("name") or "Source")
            url = str(entry.get("url") or "")
            key = (name, url)
            if key in seen:
                continue
            seen.add(key)
            safe_name = html.escape(name)
            safe_url = html.escape(url, quote=True)
            as_of = html.escape(str(entry.get("as_of") or ""))
            if url:
                text = f'<a href="{safe_url}">{safe_name}</a>'
            else:
                text = safe_name
            if as_of:
                text += f" — fetched {as_of}"
            rows.append(text)

        if not rows:
            self.source_label.setText(
                tr("No external sabermetric source returned data for this player.")
            )
        else:
            self.source_label.setText(tr("<br>".join(rows)))


# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
