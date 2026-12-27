from __future__ import annotations

from services.player_name_localization import localized_player_name, localized_player_team
from config.i18n import bind_translation, tr, tr_list
from config.theme_tokens import active_theme, tokens_for

import html
from datetime import UTC, datetime
import math
from typing import Any

from charts.scorecard import ScorecardCanvas, apply_axes, fit_period_ticks, format_labels, set_period_ticks
from config.theme_tokens import chart_colors
from matplotlib.figure import Figure
from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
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
from charts.pitcher_charts import run_value, velocity_history, whiff_by_pitch
from charts.smooth_spline_chart import ModernSplineChart
from models.player import PlayerBundle
from services.stat_rules import finite, points
from ui.source_guide import safe_source_url
from ui.widgets.player_record import (
    SeasonBook, available_bundle, display_metric, pitch_distribution, savant_readings,
)
from ui.components import StatCard, HudPanel
from ui.components.profile_portrait import ProfilePortrait
from ui.components.bat_tracking import BatTrackingPanel
from ui.widgets.metric_grid import MetricGrid, format_value
from ui.pitch_analysis_view import PitchAnalysisView
from ui.widgets.player_presentation import ActivePageTabs, WarCard, fit_table


class PlayerView(QWidget):
    progress = pyqtSignal(object)
    role_requested = pyqtSignal(bool)
    strategy_requested = pyqtSignal()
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
        self._profile_season: int | None = None
        self._trend_rows: list[dict[str, Any]] = []
        self._pitcher_period_payload: dict[str, Any] = {}
        self._chart_statcast: dict[str, Any] = {}
        self._chart_statcast_season: int | None = None

        self.setObjectName("playerPage")
        self.setStyleSheet("QWidget#playerPage QGroupBox QLabel { background: transparent; }")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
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
        self.layout.setContentsMargins(14, 12, 14, 12)
        self.layout.setSpacing(10)
        self.layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        self.name_label = QLabel(tr("Select a player"))
        self.name_label.setObjectName("title")
        self.profile_label = QLabel(tr("Search by name or click a lineup player."))
        self.profile_label.setObjectName("subtitle")
        self.name_label.setWordWrap(True)
        self.name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.profile_label.setWordWrap(True)
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.profile_label.setTextFormat(Qt.TextFormat.PlainText)
        self.hero = HudPanel()
        self.hero_grid = QGridLayout(self.hero)
        self.hero_grid.setContentsMargins(16, 12, 16, 12)
        self.hero_grid.setSpacing(12)
        self.identity = QWidget()
        self.identity.setObjectName('hudContent')
        identity_row = QHBoxLayout(self.identity)
        identity_row.setContentsMargins(0, 0, 0, 0)
        self.portrait = ProfilePortrait()
        identity_row.addWidget(self.portrait)
        self.identity_layout = QVBoxLayout()
        self.identity_layout.setSpacing(4)
        self.profile_heading = QLabel(tr('Player profile'))
        self.profile_heading.setObjectName('hudEyebrow')
        self.identity_layout.addWidget(self.profile_heading)
        self.identity_layout.addWidget(self.name_label)
        self.identity_layout.addWidget(self.profile_label)
        self.role_selector = QComboBox()
        self.role_selector.addItem(tr("Batting"), False)
        self.role_selector.addItem(tr("Pitching"), True)
        self.role_selector.activated.connect(
            lambda index: self.role_requested.emit(bool(self.role_selector.itemData(index))))
        self.identity_layout.addWidget(self.role_selector)
        self.role_selector.hide()
        self.two_way_note = QLabel()
        self.two_way_note.setObjectName("subtitle")
        self.two_way_note.setWordWrap(True)
        self.identity_layout.addWidget(self.two_way_note)
        self.two_way_note.hide()
        self.strategy_button = QPushButton(tr("Bat in Strategy Lab"))
        self.strategy_button.setToolTip(tr("Use this season's batting line for the hitter at the plate."))
        self.strategy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.strategy_button.clicked.connect(self.strategy_requested)
        self.identity_layout.addWidget(self.strategy_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.strategy_button.hide()
        identity_row.addLayout(self.identity_layout, 1)
        self.hero_grid.addWidget(self.identity, 0, 0)
        self.layout.addWidget(self.hero)

        self.summary_grid = QGridLayout()
        self.summary_container = QWidget()
        self.summary_container.setObjectName('hudContent')
        self.summary_container.setLayout(self.summary_grid)
        self.summary_grid.setContentsMargins(0, 0, 0, 0)
        self.summary_grid.setSpacing(6)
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
        self._summary_columns = 2
        self._hero_stacked = False
        self.hero_grid.setColumnStretch(1, 2)
        self.analysis_panel = SeasonBook()
        self.layout.addWidget(self.analysis_panel)
        self.bat_tracking = BatTrackingPanel()
        self._bat_request: tuple[int, int] | None = None
        self.layout.addWidget(self.bat_tracking)

        # The report above is always seasonal. Split-period pitcher results
        # belong beside their own charts rather than replacing seasonal values.
        self.statcast_box, self.statcast_grid = self._metric_box("Statcast")

        self.pitcher_statcast_controls = QWidget()
        self.pitcher_statcast_controls.setObjectName("hudContent")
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
        headers = ["Pitch", "Usage %", "Avg Velo", "Max Velo", "Spin", "Run Value",
                   "Whiff %", "Pitches", "Swings", "Velocity N"]
        self.pitch_table.setHorizontalHeaderLabels(tr_list(headers))
        for i, heading in enumerate(headers):
            bind_translation(self.pitch_table.horizontalHeaderItem(i), heading)
        self.pitch_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.pitch_table.verticalHeader().hide()
        self.pitch_table.setAlternatingRowColors(True)
        self.pitch_table.setShowGrid(False)
        pitch_layout.addWidget(self.pitch_table)
        self.pitch_empty = QLabel(tr("No data"))
        self.pitch_empty.setObjectName("subtitle")
        pitch_layout.addWidget(self.pitch_empty)
        self.layout.addWidget(self.pitch_box)

        self.trend_controls = QWidget()
        self.trend_controls.setObjectName("hudContent")
        trend_layout = QHBoxLayout(self.trend_controls)
        trend_layout.setContentsMargins(0, 0, 0, 0)
        self.trend_heading = QLabel(tr("WAR / wRC+ trend:"))
        trend_layout.addWidget(self.trend_heading)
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
        self.trend_season.setToolTip(
            tr("Select season for WAR / wRC+ and Statcast charts")
        )
        trend_layout.addWidget(self.trend_period)
        self.trend_season_label = QLabel(tr("Chart season"))
        trend_layout.addWidget(self.trend_season_label)
        trend_layout.addWidget(self.trend_season)
        self.trend_status = QLabel(tr(self.PERIOD_LABELS["yearly"]))
        self.trend_status.setObjectName("subtitle")
        self.trend_status.setWordWrap(True)
        self.pitcher_statcast_status.setWordWrap(True)
        trend_layout.addWidget(self.trend_status)
        trend_layout.addStretch()
        self.layout.addWidget(self.trend_controls)

        self.chart_tabs = ActivePageTabs()
        self.advanced_box = HudPanel()
        analysis_panel_layout = QVBoxLayout(self.advanced_box)
        analysis_panel_layout.setContentsMargins(16, 12, 16, 12)
        self.analysis_heading = QLabel(tr('Player analysis'))
        self.analysis_heading.setObjectName('hudEyebrow')
        analysis_panel_layout.addWidget(self.analysis_heading)
        self.layout.removeWidget(self.trend_controls)
        self.layout.removeWidget(self.pitcher_statcast_controls)
        analysis_panel_layout.addWidget(self.trend_controls)
        analysis_panel_layout.addWidget(self.pitcher_statcast_controls)
        analysis_panel_layout.addWidget(self.chart_tabs)
        self.layout.insertWidget(3, self.advanced_box)
        self.chart_tabs.currentChanged.connect(self._show_trend_controls)
        self.advanced_box.hide()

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
        self.source_label.setTextFormat(Qt.TextFormat.RichText)
        source_layout.addWidget(self.source_label)
        self.layout.addWidget(self.source_box)

        self.error_label = QLabel(tr(""))
        self.error_label.setWordWrap(True)
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setObjectName("subtitle")
        self.layout.addWidget(self.error_label)
        self.layout.addStretch()
        scroll.setWidget(self.content)
        root.addWidget(scroll)
        self.summary_container.hide()
        self.source_box.hide()
        self.statcast_box.hide()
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
        # A four-column strip keeps the player, current values and Bat Tracking
        # together on laptop screens. Account for the wider alternate WAR source.
        required = max(146, self.summary_cards[2].value_label.fontMetrics().horizontalAdvance("000.0")
                       + self.summary_cards[2].unit_label.fontMetrics().horizontalAdvance("mph") + 36)
        war_width = max(required, self.war_card.provider_label.fontMetrics().horizontalAdvance(
            "Baseball-Reference") + self.war_card.title_label.sizeHint().width() + 38)
        for card in self.summary_cards:
            if card is not self.war_card:
                card.title_label.setMinimumHeight(self.war_card.title_label.sizeHint().height())
        for canvas in self.chart_tabs.findChildren(QWidget, 'playerOverviewChart'):
            figure=getattr(canvas,"figure",None)
            if figure is not None:
                canvas.setFixedHeight(self._chart_height(available,figure))
        self.chart_tabs.fit_page()
        stacked = available < 1440
        if stacked != self._hero_stacked:
            self._hero_stacked = stacked
            self.hero_grid.addWidget(self.summary_container, 1 if stacked else 0, 0 if stacked else 1)
            self.hero_grid.setColumnStretch(1, 0 if stacked else 2)
        summary_width = available if stacked else int(available * 2 / 3)
        columns = 4 if summary_width >= required * 3 + war_width + 88 else (
            2 if summary_width >= required + war_width + 76 else 1
        )
        if columns != self._summary_columns:
            self._summary_columns = columns
            for index, card in enumerate(self.summary_cards):
                self.summary_grid.addWidget(card, index // columns, index % columns)
            for column in range(4):
                self.summary_grid.setColumnStretch(column, 1 if column < columns else 0)

    def _show_trend_controls(self, index: int) -> None:
        is_batter = self._bundle is not None and not self._bundle.profile.is_pitcher
        self.trend_controls.setVisible(is_batter)
        self.trend_heading.setVisible(index >= 3)
        self.trend_period.setVisible(index >= 3)
        self.trend_status.setVisible(index >= 3)
        self.trend_season_label.setVisible(is_batter)
        self.trend_season.setVisible(is_batter)

    def _accepts_bat_tracking(self, player_id: int, season: int) -> bool:
        if self._war_pending or self._bundle is None:
            return False
        player = self._bundle.profile
        if player.id != player_id or (player.is_pitcher and player.position.upper() != "TWP"):
            return False
        selector = getattr(self, "player_season_combo", None)
        return (self._profile_season in (None, season)
                and (selector is None or selector.currentData() in (None, season)))

    def set_bat_tracking_loading(self, player_id: int, season: int) -> None:
        if self._accepts_bat_tracking(player_id, season):
            self._bat_request = player_id, season
            self.bat_tracking.bind(season, {}, loading=True)

    def set_bat_tracking(self, player_id: int, season: int, data: dict, *, failed: bool = False) -> None:
        if self._bat_request == (player_id, season) and self._accepts_bat_tracking(player_id, season):
            self.bat_tracking.bind(season, data if not failed else {}, failed=failed)

    def set_loading(self, player_id: int) -> None:
        self.end_preview()
        self._bat_request = None
        self.bat_tracking.hide()
        self._war_pending = True
        self.war_card.loading()
        self.two_way_note.hide()
        self.role_selector.hide()
        self.strategy_button.hide()
        self.portrait.clear_photo()
        # Never let a new request's heading sit above a previous player's numbers.
        self.summary_container.hide()
        for i in range(1, self.layout.count()):
            widget = self.layout.itemAt(i).widget()
            if widget is not None:
                widget.hide()
        self.scroll.verticalScrollBar().setValue(0)
        self.name_label.setText(tr(f"Loading player {player_id}…"))
        self.profile_label.setText(
            tr("Collecting MLB, FanGraphs, Baseball Reference and Statcast data.")
        )

    def load_failed(self) -> None:
        """Leave the hidden stats hidden; never redisplay the previous profile."""
        self.end_preview()
        self._bundle = None
        self._war_pending = False
        self.name_label.setText(tr("조회 실패 · 다시 시도"))
        self.profile_label.clear()

    def show_preview(self, season, bundle, states):
        """Show only the new request's data while providers are still loading."""
        self._war_pending = True
        self.war_card.loading()
        p = bundle.profile
        fields = (("ERA", "era"), ("WHIP", "whip"), ("SO", "strikeOuts")) if p.is_pitcher else (
            ("AVG", "avg"), ("OBP", "obp"), ("SLG", "slg"), ("OPS", "ops"), ("HR", "homeRuns"))
        basic = " · ".join(f"{label} {format_value(bundle.basic.get(key))}" for label, key in fields)
        descriptions = {"loading": tr("Loading…"), "failed": tr("Failed"), "ok": tr("Present"),
                        "partial": tr("Partial data"), "empty": tr("No data")}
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
        team = (localized_player_team(profile.full_name, profile.team, self._profile_season)
                if self._profile_season else localized_player_team(profile.full_name, profile.team))
        items = [team, profile.position]
        if profile.age:
            items.append(f"{tr('Age ')}{profile.age}")
        if profile.bats:
            items.append(f"{tr('Bats: ')}{profile.bats}")
        if profile.throws:
            items.append(f"{tr('Throws: ')}{profile.throws}")
        self.profile_label.setText("   ·   ".join(item for item in items if item))
        alternate = self._bundle.alternate_role
        selectable = bool(profile.is_two_way and alternate is not None
                          and alternate.profile.id == profile.id
                          and alternate.season == self._bundle.season
                          and alternate.profile.is_pitcher != profile.is_pitcher)
        self.role_selector.setVisible(selectable)
        self.role_selector.setCurrentIndex(int(profile.is_pitcher))
        self.two_way_note.setVisible(profile.is_two_way)
        if profile.is_two_way:
            self.two_way_note.setText(tr("Batting and pitching records are separate. WAR is not combined."
                                          if selectable else "No alternate role was loaded for this season."))
        selector = getattr(self, "player_season_combo", None)
        if selector is not None:
            selector.setAccessibleName(tr("Profile season"))

    def refresh_presentation(self) -> None:
        if self._bundle is not None and not self._war_pending:
            self._set_player_heading(self._bundle.profile)
            self._show_sources(self._bundle)
            self._reflow_profile(self.scroll.viewport().width())

    def set_bundle(self, bundle: PlayerBundle) -> None:
        self.end_preview()
        previous_id = self._bundle.profile.id if self._bundle is not None else None
        selector = getattr(self, "player_season_combo", None)
        season = bundle.season or (selector.currentData() if selector is not None else None)
        keep_period = (previous_id == bundle.profile.id and season == self._profile_season
                       and self._bundle.profile.is_pitcher == bundle.profile.is_pitcher)
        self._profile_season = season
        selected_period = self.current_trend_period if keep_period else "yearly"
        selected_pitcher_period = (
            self.current_pitcher_statcast_period if keep_period else "yearly"
        )
        existing_trend = list(self._trend_rows) if keep_period and selected_period != "yearly" else []
        existing_pitcher_payload = dict(self._pitcher_period_payload) if keep_period else {}
        existing_chart_statcast = dict(self._chart_statcast) if keep_period else {}
        existing_chart_statcast_season = (
            self._chart_statcast_season if keep_period else None
        )

        bundle = available_bundle(bundle)
        self._bundle = bundle
        self._war_pending = False
        self._bat_request = None
        self.bat_tracking.hide()
        self.summary_container.show()
        self.source_box.show()
        self.advanced_box.show()
        self.statcast_box.hide()
        if not keep_period:
            self.scroll.verticalScrollBar().setValue(0)
        self.analysis_panel.bind(bundle, season)
        profile = bundle.profile
        self.portrait.set_profile(profile)
        self.pitch_analysis.reset()
        self.pitch_analysis_box.setVisible(profile.is_pitcher)
        self._set_player_heading(profile)
        self.strategy_button.setVisible(not profile.is_pitcher)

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
            self.trend_period.blockSignals(True)
            index = self.trend_period.findData(selected_period)
            self.trend_period.setCurrentIndex(max(index, 0))
            self.trend_period.blockSignals(False)
            years = {int(row["Season"]) for row in bundle.history
                     if str(row.get("Season", "")).isascii() and str(row.get("Season", "")).isdigit()
                     and len(str(row["Season"])) == 4}
            if season:
                years.add(season)
            years = sorted(years)
            self.trend_season.blockSignals(True)
            prior_season = self.trend_season.currentData()
            self.trend_season.clear()
            for year in years:
                self.trend_season.addItem(str(year), year)
            # A missing history year must not mislabel the active Statcast season.
            default_season = season or (years[-1] if years else None)
            target_season = (prior_season if keep_period and prior_season in years
                             and existing_chart_statcast_season == prior_season else default_season)
            self.trend_season.setCurrentIndex(self.trend_season.findData(target_season))
            self.trend_season.blockSignals(False)
            self.trend_season.setVisible(True)
            if (
                target_season is not None and target_season != default_season
                and existing_chart_statcast_season == target_season
            ):
                self._chart_statcast = existing_chart_statcast
                self._chart_statcast_season = target_season
            else:
                self._chart_statcast = dict(bundle.statcast)
                self._chart_statcast_season = target_season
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

        self._show_trend_controls(self.chart_tabs.currentIndex())
        self._reflow_profile(self.scroll.viewport().width())
        self._show_sources(bundle)
        self.error_label.setVisible(bool(bundle.errors))
        self.error_label.setText(
            tr("Some sources were unavailable: ") + "\n".join(bundle.errors) if bundle.errors else ""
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
    def current_chart_statcast_season(self) -> int | None:
        return self._chart_statcast_season

    def set_chart_statcast(self, season: int, data: dict[str, Any]) -> None:
        if (
            self._bundle is None
            or self._bundle.profile.is_pitcher
            or self.current_trend_season != season
        ):
            return
        self._chart_statcast = data
        self._chart_statcast_season = season
        self._render_batter_charts(self._bundle)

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
        status = tr(self.PERIOD_LABELS.get(period, period))
        if period == "monthly":
            season = next((row["Season"] for row in rows if row.get("Season") is not None), None)
            status = (f"{tr('Monthly')} · {season}" if season is not None
                      else tr("No monthly data for selected season"))
        self.trend_status.setText(status)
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
            if self._bundle is not None and not self._bundle.profile.is_pitcher:
                self._trend_rows = []
                if self.current_trend_season == self._profile_season:
                    self._chart_statcast = dict(self._bundle.statcast)
                    self._chart_statcast_season = self._profile_season
                self._render_batter_charts(self._bundle)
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
        if self._war_pending:
            return
        defense = bundle.defense
        self.pitch_box.hide()
        self.statcast_box.hide()
        self.defense_box.show()
        self._update_summary_cards(bundle)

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
        sc = (
            self._chart_statcast
            if self.current_trend_season is None
            or self._chart_statcast_season == self.current_trend_season
            else {}
        )
        sc = {**sc, "Barrel %": points(sc.get("Barrel %")), "Hard Hit %": points(sc.get("Hard Hit %"))}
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
        chart = ModernSplineChart(editorial=True)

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
        labels=[label for label,_ in rows]
        xs=set_period_ticks(chart.ax,labels)
        if rows:
            metric_name="fWAR" if metric=="WAR" else metric
            chart.plot_trend(xs,[value for _,value in rows],label=metric_name,
                             end_label=f"{rows[-1][1]:.2f}" if metric=="WAR" else f"{rows[-1][1]:.0f}")
            apply_axes(chart.ax,f"{metric_name} Trend")
            chart.ax.set_ylabel(tr(metric_name))
            chart.ax.set_xlabel(tr("Period"))
            if metric == "wRC+":
                chart.ax.axhline(100,linestyle="--",linewidth=.85,color=chart_colors()["border"])
            elif any(v<0 for _,v in rows):
                chart.ax.axhline(0,linewidth=.85,color=chart_colors()["border"])
            fit_period_ticks(chart.ax,self.scroll.viewport().width())
            format_labels(chart.ax)
        chart.draw_idle()
        return chart

    def _update_summary_cards(self, bundle: PlayerBundle) -> None:
        basic, fg, sc = bundle.basic, bundle.fangraphs, bundle.statcast
        pitching = bundle.profile.is_pitcher
        key = "ERA" if pitching else "OPS"
        first_source = "MLB.com"
        first = basic.get(key.lower())
        if finite(first) is None:
            first = fg.get(key)
            first_source = "FanGraphs"
        pace = "Average Exit Velocity Allowed" if pitching else "Average Exit Velocity"
        speed = finite(sc.get(pace))
        if speed is not None and speed <= 0:
            speed = None
        quality = "Whiff %" if pitching else "Hard Hit %"
        rate = points(sc.get(quality))
        sample = ("BF", "battersFaced") if pitching else ("PA", "plateAppearances")
        count = display_metric(sample[0], basic.get(sample[1]))
        if count == "N/A" and not pitching:
            count = display_metric("PA", fg.get("PA"))
            count_source = "FanGraphs"
        else:
            count_source = "MLB.com"
        if not self._war_pending:
            self.war_card.bind(bundle)
        companion_key = "xBA" if pitching else "Max EV"
        companion = display_metric(companion_key, sc.get("xBA" if pitching else "Max Exit Velocity"))
        quality_key = "Chase %" if pitching else "Barrel %"
        companion_rate = display_metric(quality_key, sc.get(quality_key))
        cards = {
            0: (key, display_metric(key, first), "", f"{count} {sample[0]}" if count != "N/A" else "",
                first_source, count_source),
            2: ("Avg EV Allowed" if pitching else "Exit Velocity",
                f"{speed:.1f}" if speed is not None else "N/A", "mph" if speed is not None else "",
                f"{companion_key}  {companion}" if companion != "N/A" else "Statcast", "Baseball Savant", ""),
            3: (quality, f"{rate:.1f}%" if rate is not None else "N/A", "",
                f"{quality_key[:-2]}  {companion_rate}" if companion_rate != "N/A" else "Statcast",
                "Baseball Savant", ""),
        }
        for index, (title, value, unit, note, source, extra) in cards.items():
            card = self.summary_cards[index]
            origin = source if value != "N/A" else tr("No data")
            card.set_values(tr(title), value, unit, note)
            tooltip = f"{tr(title)} · {origin}"
            if extra and note:
                tooltip += f"\n{note} · {extra}"
            card.setToolTip(tooltip)
            card.value_label.setAccessibleName(f"{tooltip} · {value} {unit}".strip())

    def _show_pitcher(
        self, bundle: PlayerBundle, period_payload: dict[str, Any] | None = None
    ) -> None:
        if self._war_pending:
            return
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
        split = period_payload is not None and self.current_pitcher_statcast_period != "yearly"
        self.statcast_box.setVisible(split)
        if split:
            self.statcast_box.setTitle(f"Statcast · {self.pitcher_statcast_status.text()}")
            self.statcast_grid.set_metrics(
                [(item.label, item.text, False) for item in savant_readings(sc, True)]
            )
        self._fill_pitch_table(pitch_rows)
        self._set_charts(
            [
                ("Pitch Usage", pitch_distribution(pitch_rows)),
                ("Run Value", run_value(pitch_rows)),
                ("Velocity", velocity_history(velocity_rows)),
                ("Whiff %", whiff_by_pitch(pitch_rows)),
            ]
        )

    def _fill_pitch_table(self, rows: list[dict[str, Any]]) -> None:
        self.pitch_empty.setVisible(not rows)
        self.pitch_table.setVisible(bool(rows))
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
                item = QTableWidgetItem(tr(text))
                if col:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.pitch_table.setItem(row_index, col, item)
        self.pitch_table.resizeColumnsToContents()
        self.pitch_table.horizontalHeader().setStretchLastSection(True)
        fit_table(self.pitch_table, 290)

    def _set_charts(self, charts: list[tuple[str, Figure | QWidget]]) -> None:
        selected = self.chart_tabs.currentIndex()
        if not hasattr(self,"_revealed_charts"):
            self._revealed_charts=set()
        profile=self._bundle.profile.id if self._bundle is not None else None
        context=(profile,self._profile_season,self.current_trend_period,
                 self.current_chart_statcast_season,self.current_pitcher_statcast_period)
        if getattr(self,"_reveal_context",None)!=context:
            self._reveal_context=context
            self._revealed_charts.clear()
        reveals=[]
        while self.chart_tabs.count():
            widget = self.chart_tabs.widget(0)
            self.chart_tabs.removeTab(0)
            widget.deleteLater()
        for title, figure in charts:
            holder = QWidget()
            layout = QVBoxLayout(holder)
            layout.setContentsMargins(4, 4, 4, 4)
            if isinstance(figure, Figure):
                has_data = any(axis.has_data() for axis in figure.axes)
                canvas = ScorecardCanvas(figure) if has_data else None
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
                canvas.setAccessibleName(f"{tr(title)} · {tr('Pitches')}" if title=="Pitch Usage" else tr(title))
                canvas.setFixedHeight(self._chart_height(self.scroll.viewport().width(),canvas.figure))
                if title not in self._revealed_charts:
                    context_at_build=self._reveal_context
                    def consumed(t=title,c=context_at_build):
                        if c==self._reveal_context: self._revealed_charts.add(t)
                    reveals.append((canvas,consumed))
                layout.addWidget(canvas)
            self.chart_tabs.addTab(holder, tr(title))
        if 0 <= selected < self.chart_tabs.count():
            self.chart_tabs.setCurrentIndex(selected)
        for canvas,consumed in reveals:
            canvas.arm_reveal(consumed=consumed)
        self.chart_tabs.fit_page()

    @staticmethod
    def _chart_height(width, figure):
        kind=getattr(figure,"_atlas_kind","trend")
        if kind=="bars":
            return min(482,max(156,66+33*getattr(figure,"_atlas_rows",3)))
        if kind=="metric":
            return min(226,max(168,round(width*.235)))
        return min(335,max(198,round(width*.34)))

    def _show_sources(self, bundle: PlayerBundle) -> None:
        # Show the actual metadata for this bundle, not a generic list of sites.
        # The source guide and the season book already expose provider-level status.
        entries = []
        if bundle.basic and type(bundle.profile.id) is int and bundle.profile.id > 0:
            entries.append({"name": "MLB.com · MLB Stats API",
                            "url": f"https://www.mlb.com/player/{bundle.profile.id}"})
        for container in (bundle.fangraphs, bundle.bref, bundle.statcast, bundle.defense):
            one = container.get("_source")
            if isinstance(one, dict):
                entries.append(one)
            many = container.get("_sources")
            if isinstance(many, list):
                entries.extend(item for item in many if isinstance(item, dict))

        seen: set[tuple[str, str]] = set()
        rows = []
        for entry in entries:
            name = str(entry.get("name") or tr("Data Sources"))
            url = safe_source_url(entry.get("url"))
            key = (name, url)
            if key in seen:
                continue
            seen.add(key)
            text = html.escape(name)
            if url:
                color = tokens_for(active_theme())["--color-primary"]
                text = f'<a style="color:{color}" href="{html.escape(url, quote=True)}">{text}</a>'
            if entry.get("local_file"):
                text += " · " + tr("File import")
            if entry.get("as_of"):
                try:
                    stamp = datetime.fromisoformat(str(entry["as_of"]))
                    if stamp.tzinfo is not None:
                        stamp = stamp.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
                    else:
                        stamp = stamp.date().isoformat()
                except (ValueError, OverflowError):
                    stamp = ""
                if stamp:
                    text += f" · {tr('Recorded')} {stamp}"
            rows.append(text)
        self.source_label.setText("<br>".join(rows) or tr("No data"))


# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
