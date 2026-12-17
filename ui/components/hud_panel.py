"""Theme-styled scorebook surface. Layout and borders come from the shared QSS."""
from PyQt6.QtWidgets import QFrame


class HudPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("hudPanel", True)

    def refresh_theme_style(self):
        self.update()
