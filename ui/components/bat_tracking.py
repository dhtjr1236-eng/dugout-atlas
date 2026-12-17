"""Compact, season-scoped presentation of the official Savant batting aggregates."""
from __future__ import annotations

from datetime import UTC, datetime
import html
import math

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QGridLayout, QHBoxLayout, QLabel, QProgressBar, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from config.i18n import tr
from config.theme_tokens import active_theme, tokens_for
from services.bat_tracking_service import URL
from ui.components.hud_panel import HudPanel
from ui.source_guide import safe_source_url


class BatTrackingPanel(HudPanel):
    """Show source figures, not rankings. All rates arrive in percentage points."""

    HEADLINES = (
        ("avg_bat_speed", "Bat Speed", "mph"),
        ("swing_length", "Swing Length", "ft"),
        ("competitive_swings", "Competitive Swings", ""),
    )
    RATES = (
        ("fast_swing_rate", "Fast Swing Rate"),
        ("squared_up_per_swing", "Squared-up / Swing"),
        ("squared_up_per_contact", "Squared-up / Contact"),
        ("blast_rate_swing", "Blasts / Swing"),
    )

    def __init__(self):
        super().__init__()
        self.setObjectName("batTracking")
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)
        heading = QHBoxLayout()
        self.brand = QLabel("Swing DNA")
        self.brand.setObjectName("hudEyebrow")
        heading.addWidget(self.brand)
        self.title = QLabel(tr("Bat Tracking"))
        self.title.setObjectName("homeSection")
        heading.addWidget(self.title)
        self._source_data = None
        self.source = QLabel()
        self.source.setOpenExternalLinks(True)
        self.source.setObjectName("subtitle")
        self.source.setWordWrap(True)
        heading.addWidget(self.source, 1)
        self.toggle = QToolButton()
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.toggle.toggled.connect(self._toggle_details)
        heading.addWidget(self.toggle)
        root.addLayout(heading)

        self.status = QLabel()
        self.status.setObjectName("subtitle")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.values: dict[str, QLabel] = {}
        self.captions: dict[str, QLabel] = {}
        self.bars: dict[str, QProgressBar] = {}
        self.summary = QWidget()
        self.summary.setObjectName("hudContent")
        grid = QGridLayout(self.summary)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(1)
        for col, (key, name, _) in enumerate(self.HEADLINES):
            label = self.captions[key] = QLabel(tr(name))
            label.setObjectName("scoreKey")
            label.setWordWrap(True)
            value = self.values[key] = QLabel()
            value.setObjectName("metricValue")
            grid.addWidget(label, 0, col)
            grid.addWidget(value, 1, col)
            grid.setColumnStretch(col, 1)
        root.addWidget(self.summary)

        self.details = QWidget()
        self.details.setObjectName("hudContent")
        lines = self.lines = QGridLayout(self.details)
        lines.setContentsMargins(0, 4, 0, 0)
        lines.setHorizontalSpacing(16)
        self._rate_columns = 0
        self.hint = QLabel(tr("Rates use the indicated denominators, not league percentiles."))
        self.hint.setObjectName("subtitle")
        self.hint.setWordWrap(True)
        for key, name in self.RATES:
            label = self.captions[key] = QLabel(tr(name))
            label.setWordWrap(True)
            label.setObjectName("scoreKey")
            bar = self.bars[key] = QProgressBar()
            bar.setRange(0, 1000)
            bar.setTextVisible(False)
            bar.setObjectName("batTrackingRate")
            bar.setFixedHeight(7)
            bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            value = self.values[key] = QLabel()
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._reflow_rates()
        self.details.hide()
        root.addWidget(self.details)
        self.refresh_presentation()
        self.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow_rates()

    def _reflow_rates(self):
        # On a wide canvas compare two pairs at a glance; on a small canvas
        # allow long Japanese labels their own line. All bars use 0–100%.
        width = max(self.captions[key].fontMetrics().horizontalAdvance(self.captions[key].text())
                    for key, _ in self.RATES)
        columns = 2 if self.width() >= max(860, (width + 230) * 2 + 60) else 1
        for key, _ in self.RATES:
            self.captions[key].setWordWrap(self.width() < 510)
        if self._rate_columns == columns:
            return
        self._rate_columns = columns
        while self.lines.count():
            self.lines.takeAt(0)
        self.lines.setColumnStretch(1, 1)
        self.lines.setColumnStretch(4, int(columns == 2))
        for index, (key, _) in enumerate(self.RATES):
            row, pair = divmod(index, columns)
            self.lines.addWidget(self.captions[key], row, pair * 3)
            self.lines.addWidget(self.bars[key], row, pair * 3 + 1)
            self.lines.addWidget(self.values[key], row, pair * 3 + 2)
        self.lines.addWidget(self.hint, len(self.RATES) // columns, 0, 1, columns * 3)

    def refresh_presentation(self):
        self._reflow_rates()
        expanded = self.toggle.isChecked()
        self.toggle.setText(tr("Hide details" if expanded else "Show details"))
        self.toggle.setArrowType(Qt.ArrowType.UpArrow if expanded else Qt.ArrowType.DownArrow)
        self.toggle.setAccessibleName(f"{self.title.text()} · {self.toggle.text()}")
        for key, label in self.captions.items():
            self.values[key].setAccessibleName(f"{label.text()}: {self.values[key].text()}")
            if key in self.bars:
                self.bars[key].setAccessibleName(label.text())

    def _toggle_details(self, expanded: bool):
        from ui.motion import reveal_height
        self.refresh_presentation()
        reveal_height(self.details, expanded)

    def refresh_theme_style(self):
        super().refresh_theme_style()
        if self._source_data:
            self.source.setText(self._source(*self._source_data))

    @staticmethod
    def _source(season: int, data: dict) -> str:
        source = "Baseball Savant"
        url = safe_source_url(data.get("source_url"))
        # Never turn a cached or provider-supplied arbitrary URL into an external link.
        if url == URL or url.startswith(URL + "?"):
            color = tokens_for(active_theme())["--color-primary"]
            source = f'<a style="color:{color}" href="{html.escape(url, quote=True)}">{source}</a>'
        source += f" · {season}"
        try:
            fetched = datetime.fromisoformat(str(data.get("fetched_at")))
            if fetched.tzinfo is not None:
                source += fetched.astimezone(UTC).strftime(" · %Y-%m-%d %H:%M UTC")
        except (ValueError, OverflowError):
            pass
        return source

    def bind(self, season: int, data: dict, *, loading: bool = False, failed: bool = False):
        if loading or failed:
            data = {}
        self._source_data = season, {"source_url": data.get("source_url"), "fetched_at": data.get("fetched_at")}
        self.source.setText(self._source(*self._source_data))
        available = False
        for key, _, unit in self.HEADLINES:
            value = data.get(key)
            text = "N/A"
            if type(value) in (int, float) and math.isfinite(value):
                if unit and value > 0:
                    text = f"{value:.1f} {unit}"
                elif not unit and value >= 0 and int(value) == value:
                    text = f"{int(value):,}"
            self.values[key].setText(text)
            available |= text != "N/A"
        for key, bar in self.bars.items():
            rate = data.get(key)
            valid = type(rate) in (float, int) and 0 <= rate <= 100
            bar.setVisible(valid)
            if valid:
                bar.setValue(round(rate * 10))
            else:
                bar.reset()
            self.values[key].setText(f"{rate:.1f}%" if valid else "N/A")
            available |= valid
        self.status.setText(tr("Loading bat tracking…") if loading else
                            tr("Bat tracking unavailable") if failed else tr("No data") + " · N/A")
        self.status.setVisible(not available)
        self.summary.setVisible(available)
        self.toggle.setVisible(available)
        self.details.setVisible(available and self.toggle.isChecked())
        self.refresh_presentation()
        self.show()
