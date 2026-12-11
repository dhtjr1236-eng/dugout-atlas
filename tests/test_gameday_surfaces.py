"""Rendered Gameday cards must not paint the application's canvas through their labels."""
from __future__ import annotations

import pytest
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QAbstractButton, QApplication, QLabel

from config.settings import THEME_QSS_PATH
from config.theme_tokens import tokens_for
from ui.game_view import GameView
from ui.theme_manager import ThemeManager


@pytest.mark.parametrize(("theme", "accent"), [("light", "purple"), ("dark", "blue"), ("dark", "neon")])
def test_gameday_card_and_table_surfaces(theme, accent):
    app = QApplication.instance() or QApplication([])
    original = app.styleSheet()
    tokens = tokens_for(theme, accent)
    renderer = object.__new__(ThemeManager)
    renderer.template = THEME_QSS_PATH.read_text(encoding="utf-8")
    renderer.font_scale = 100
    app.setStyleSheet(renderer._render(tokens))

    view = GameView()
    external = QLabel("Outside Gameday")  # The shared canvas must not change.
    try:
        view.resize(960, 870)
        view.show()
        app.processEvents()
        shot = view.grab()
        image = shot.toImage()

        def pixel(widget, x=2, y=2):
            loc = widget.mapTo(view, QPoint(x, y)) * shot.devicePixelRatio()
            return image.pixelColor(loc).name().upper()

        card = tokens["--color-surface"].upper()
        control = tokens["--color-surface-muted"].upper()
        for label in (view.away_logo, view.home_logo, view.away_label, view.score_label,
                      view.status_label, view.count_label, view.bases_label, view.play_label):
            assert pixel(label) == card, label.text()
        # Empty header tail blends with the table, actual sections stay differentiated.
        head = view.linescore.horizontalHeader().viewport()
        assert head.width() > view.linescore.columnWidth(0) + 10
        assert pixel(head, head.width() - 8, head.height() // 2) == card
        assert pixel(head, 8, head.height() // 2) == control
        corner = next(button for button in view.linescore.findChildren(QAbstractButton)
                      if button.inherits("QTableCornerButton"))
        assert pixel(corner, corner.width() // 2, corner.height() // 2) == control
        assert pixel(view.batter_button, 12, view.batter_button.height() // 2) == control
        assert external.grab().toImage().pixelColor(1, 1).name().upper() == tokens["--color-bg"].upper()
    finally:
        view.close()
        external.close()
        app.setStyleSheet(original)
