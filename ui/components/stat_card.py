from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPaintEvent
from PyQt6.QtWidgets import QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QVBoxLayout

from config.theme_tokens import active_theme, tokens_for, glow_enabled
from .hud_panel import HudPanel


class StatCard(HudPanel):
    """A compact statistic with a title, value, unit and optional supporting text."""

    def __init__(
        self,
        title: str,
        main_val: str,
        unit: str,
        subtext: str,
        indicator_color: str | None = None,
        watermark_text: str = "",
        parent=None,
    ):
        super().__init__(parent)

        self.indicator_color = QColor(indicator_color) if indicator_color else None
        self.watermark_text = watermark_text

        self.setObjectName("StatCard")
        self.setMinimumWidth(130)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(2)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("statCardTitle")
        layout.addWidget(self.title_label)

        val_row = QHBoxLayout()
        val_row.setSpacing(6)

        self.value_label = QLabel(main_val)
        self.value_label.setObjectName("statCardValue")

        self.unit_label = QLabel(unit)
        self.unit_label.setObjectName("statCardUnit")

        val_row.addWidget(self.value_label)
        val_row.addWidget(self.unit_label)
        val_row.addStretch()

        layout.addLayout(val_row)

        self.subtext_label = QLabel(subtext)
        self.subtext_label.setObjectName("statCardSubtext")
        layout.addWidget(self.subtext_label)
        self._value_glow = QGraphicsDropShadowEffect(self.value_label)
        self._value_glow.setOffset(0, 0)
        self._value_glow.setBlurRadius(14)
        self.value_label.setGraphicsEffect(self._value_glow)
        self.refresh_theme_style()

    def refresh_theme_style(self):
        if hasattr(self, "_value_glow"):
            color = QColor(tokens_for(active_theme())["--color-hud-line"])
            color.setAlpha(110)
            self._value_glow.setColor(color)
            self._value_glow.setEnabled(glow_enabled())
        super().refresh_theme_style()

    def set_values(
        self,
        title: str,
        main_val: str,
        unit: str = "",
        subtext: str = "",
    ) -> None:
        self.title_label.setText(title)
        self.value_label.setText(main_val)
        self.unit_label.setText(unit)
        self.unit_label.setVisible(bool(unit))
        self.subtext_label.setText(subtext)
        self.subtext_label.setVisible(bool(subtext))

    def paintEvent(self, a0: QPaintEvent):
        super().paintEvent(a0)

        if not self.watermark_text and not self.indicator_color:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        tokens = tokens_for(active_theme())

        # 1. 배경 워터마크
        if self.watermark_text:
            watermark_color = QColor(tokens["--color-text"])
            watermark_color.setAlpha(16)

            painter.setFont(
                QFont(
                    "Arial",
                    46,
                    QFont.Weight.Bold,
                )
            )

            painter.setPen(watermark_color)

            painter.drawText(
                self.rect().adjusted(0, 0, -15, -10),
                Qt.AlignmentFlag.AlignRight
                | Qt.AlignmentFlag.AlignVCenter,
                self.watermark_text,
            )

        if self.indicator_color:
            painter.fillRect(0, 0, 2, self.height(), self.indicator_color)
