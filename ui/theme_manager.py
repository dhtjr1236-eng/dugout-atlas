from __future__ import annotations

from config.i18n import tr
from config.paths import resource_path

import re
from config.preferences import read_preferences

from PyQt6.QtCore import QEasingCurve, Qt, QVariantAnimation
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication, QPushButton

from config.theme_tokens import (
    DARK_TOKENS,
    LIGHT_TOKENS,
    ThemeName,
    set_active_theme,
    set_active_accent,
    tokens_for,
    ACCENT_OVERRIDES,
)

THEME_STORAGE_KEY = "dugout-atlas-theme"
ACCENT_STORAGE_KEY = "dugout-atlas-accent"
_ICONS = {
    f"--chevron-{direction}": resource_path("config", f"chevron_{direction}.svg").as_posix()
    for direction in ("up", "down")
}

class ThemeManager:
    """Dugout Atlas의 PyQt6 전역 Light/Dark 테마를 관리한다."""

    def __init__(self, app: QApplication, template: str) -> None:
        self.app = app
        self.template = template
        self.font_scale = read_preferences()["font_scale"]
        from config.preferences import store
        self.settings = store()
        self.current_theme: ThemeName = self._initial_theme()
        self.current_accent = self._stored_accent()
        self._animation: QVariantAnimation | None = None
        self._button: QPushButton | None = None
        self._listeners: list[object] = []

        self.apply(self.current_theme, animate=False)
        try:
            self.app.styleHints().colorSchemeChanged.connect(self._on_system_theme_changed)
        except Exception:
            pass

    def _stored_theme(self) -> ThemeName | None:
        raw = str(self.settings.value(THEME_STORAGE_KEY, "") or "").strip().lower()
        if raw in {"light", "dark"}:
            return raw  # type: ignore[return-value]
        if raw:
            self.settings.remove(THEME_STORAGE_KEY)
        return None

    def _stored_accent(self) -> str:
        raw = str(self.settings.value(ACCENT_STORAGE_KEY, "blue") or "blue").lower()
        return raw if raw in ACCENT_OVERRIDES else "blue"

    def _system_theme(self) -> ThemeName:
        try:
            scheme = self.app.styleHints().colorScheme()
            if scheme == Qt.ColorScheme.Light:
                return "light"
            if scheme == Qt.ColorScheme.Dark:
                return "dark"
        except Exception:
            pass

        return "dark"

    def _initial_theme(self) -> ThemeName:
        return self._stored_theme() or self._system_theme()

    def attach_button(self, button: QPushButton) -> None:
        self._button = button
        button.clicked.connect(self.toggle)
        self._update_button()

    def add_listener(self, callback: object) -> None:
        if callable(callback) and callback not in self._listeners:
            self._listeners.append(callback)

    def _notify_listeners(self) -> None:
        for callback in list(self._listeners):
            try:
                callback()
            except Exception:
                continue
        # Refresh live custom-painted widgets without retaining closed windows.
        for widget in self.app.allWidgets():
            refresh = getattr(widget, "refresh_theme_style", None)
            if callable(refresh):
                refresh()

    def toggle(self) -> None:
        target: ThemeName = "light" if self.current_theme == "dark" else "dark"
        self.settings.setValue(THEME_STORAGE_KEY, target)
        self.settings.sync()
        self.apply(target, animate=True)

    def apply(self, theme: ThemeName, *, animate: bool = True) -> None:
        if self._animation is not None:
            self._animation.stop()
            self._animation.deleteLater()
            self._animation = None
        from matplotlib import font_manager, rcParams
        available = {font.name for font in font_manager.fontManager.ttflist}
        candidates = ("Malgun Gothic", "Yu Gothic", "Meiryo", "Noto Sans CJK KR", "Noto Sans CJK JP", "DejaVu Sans")
        rcParams["font.family"] = [name for name in candidates if name in available]
        rcParams["font.size"] = 10 * self.font_scale / 100
        rcParams["axes.unicode_minus"] = False
        old_theme = self.current_theme
        self.current_theme = theme
        set_active_theme(theme)
        set_active_accent(self.current_accent)

        if animate and not self._reduced_motion() and old_theme != theme:
            self._animate_theme(old_theme, theme)
        else:
            self.app.setStyleSheet(self._render(self._tokens(theme)))
            self._notify_listeners()

        self._update_button()

    def _on_system_theme_changed(self, *_args: object) -> None:
        if self._stored_theme() is None:
            self.apply(self._system_theme(), animate=True)

    def _update_button(self) -> None:
        if self._button is None:
            return
        if self.current_theme == "dark":
            self._button.setText(tr("Light"))
            description = "Light Theme로 전환"
        else:
            self._button.setText(tr("Dark"))
            description = "Dark Theme로 전환"
        self._button.setToolTip(tr(description))
        self._button.setAccessibleName(tr(description))
        self._button.setAccessibleDescription(tr("Dugout Atlas 화면 테마 전환 버튼"))

    def set_accent(self, accent: str, *, animate: bool = False) -> None:
        self.current_accent = accent if accent in ACCENT_OVERRIDES else "blue"
        self.settings.setValue(ACCENT_STORAGE_KEY, self.current_accent)
        self.settings.sync()
        set_active_accent(self.current_accent)
        self.apply(self.current_theme, animate=animate)

    def set_appearance(self, theme: ThemeName, accent: str, *, save: bool = False) -> None:
        """Preview the dialog's complete palette without writing a transient choice."""
        self.current_accent = accent if accent in ACCENT_OVERRIDES else 'blue'
        if save:
            self.settings.setValue(THEME_STORAGE_KEY, theme)
            self.settings.setValue(ACCENT_STORAGE_KEY, self.current_accent)
            self.settings.sync()
        self.apply(theme, animate=False)

    def _tokens(self, theme: ThemeName) -> dict[str, str]:
        return tokens_for(theme, self.current_accent)

    def _render(self, tokens: dict[str, str]) -> str:
        rendered = self.template
        for key, value in (tokens | _ICONS).items():
            rendered = rendered.replace(f"{{{{{key}}}}}", value)
        rendered = re.sub(r"font-size:\s*([\d.]+)pt", lambda match:
                          f"font-size: {float(match[1]) * self.font_scale / 100:.2f}pt", rendered)
        return rendered

    def _reduced_motion(self) -> bool:
        if read_preferences().get('reduce_motion', False):
            return True
        hints = self.app.styleHints()
        for name in ("reduceMotion", "reducedMotion"):
            getter = getattr(hints, name, None)
            if callable(getter):
                try:
                    return bool(getter())
                except Exception:
                    pass
        return False

    def _animate_theme(self, source: ThemeName, target: ThemeName) -> None:
        start = self._tokens(source)
        end = self._tokens(target)

        animation = QVariantAnimation(self.app)
        animation.setDuration(220)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)

        def update(value: object) -> None:
            try:
                progress = float(value)
            except (TypeError, ValueError):
                progress = 1.0
            mixed: dict[str, str] = {}
            for key, target_value in end.items():
                source_value = start.get(key, target_value)
                if (
                    isinstance(source_value, str)
                    and isinstance(target_value, str)
                    and source_value.startswith("#")
                    and target_value.startswith("#")
                ):
                    mixed[key] = self._mix_color(source_value, target_value, progress)
                else:
                    mixed[key] = target_value if progress >= 0.5 else source_value
            self.app.setStyleSheet(self._render(mixed))

        animation.valueChanged.connect(update)
        def finish() -> None:
            self.app.setStyleSheet(self._render(self._tokens(target)))
            self._notify_listeners()

        animation.finished.connect(finish)
        self._animation = animation
        animation.start()

    @staticmethod
    def _mix_color(start: str, end: str, progress: float) -> str:
        a = QColor(start)
        b = QColor(end)
        t = max(0.0, min(1.0, progress))

        def channel(x: int, y: int) -> int:
            return round(x + (y - x) * t)

        color = QColor(
            channel(a.red(), b.red()),
            channel(a.green(), b.green()),
            channel(a.blue(), b.blue()),
        )
        return color.name().upper()
