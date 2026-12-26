from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

LOGGER = logging.getLogger(__name__)


def is_frozen() -> bool:
    """Return whether a freezer is running the application."""
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Locate read-only resources without creating directories."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)).resolve()
    return Path(__file__).resolve().parent.parent


def safe_join(root: Path, *parts: str) -> Path:
    """Reject absolute, Windows special, traversal and symlink escape paths."""
    for part in parts:
        if not isinstance(part, str) or not part or "\\" in part or ":" in part or "\x00" in part:
            raise ValueError("Invalid path part")
        components = part.split("/")
        reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
        if any(any(ord(ch) < 32 or ch in '<>"|?*' for ch in component) or component.split(".")[0].upper() in reserved for component in components):
            raise ValueError("Invalid Windows filename")
        if Path(part).is_absolute() or any(p in {"", ".", ".."} or p.endswith((" ", ".")) for p in part.split("/")):
            raise ValueError("Path must be a relative child path")
    target = root.joinpath(*parts)
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("Path escapes its root")
    return target


def app_identity() -> str:
    """Return active runtime identity ('prod' or isolated 'dev')."""
    raw = os.environ.get("DUGOUT_ATLAS_IDENTITY", "").strip().lower()
    return "dev" if raw in {"dev", "clone"} else "prod"


def _user_root() -> Path:
    """Compute the default without import-time filesystem writes."""
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local and Path(local).expanduser().is_absolute():
        base = Path(local).expanduser()
    elif sys.platform == "win32":
        base = Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", "")).expanduser()
        if not base.is_absolute():
            base = Path.home() / ".local" / "share"
    folder = "Dugout Atlas Dev" if app_identity() == "dev" else "Dugout Atlas"
    return base / folder


def runtime_root() -> Path:
    """Resolve once at startup, keeping existing source and installed defaults."""
    from config.preferences import read_preferences

    custom = read_preferences().get("data_root", "")
    if custom:
        root = Path(custom).expanduser()
        if root.is_absolute():
            return root
    if is_frozen():
        return _user_root()
    if app_identity() == "dev":
        return bundle_dir() / ".dev_runtime"
    return bundle_dir()


def ensure_directory(path: Path) -> Path:
    """Create parents safely and report access failures without private paths."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        LOGGER.error("Cannot create application data directory")
        raise
    return path


def resource_path(*parts: str) -> Path:
    """Locate a packaged read-only resource."""
    return safe_join(bundle_dir(), *parts)


def user_data_dir() -> Path:
    """Create and return the per-user application root."""
    return ensure_directory(_user_root())


def data_path(*parts: str, create_parent: bool = True) -> Path:
    """Locate a user file; validate before performing filesystem writes."""
    from config.settings import RUNTIME_ROOT

    path = safe_join(RUNTIME_ROOT, *parts)
    if create_parent:
        ensure_directory(path.parent if parts else path)
    return path


def player_override_path(root: Path) -> Path:
    """Prefer the active root; keep a pre-2.0 override readable without moving it."""
    parts = ("config", "player_names_override.json")
    current = safe_join(root, *parts)
    if not current.exists() and not is_frozen():
        legacy = safe_join(_user_root(), *parts)
        if legacy.is_file():
            return legacy
    return current


def cache_dir() -> Path:
    return ensure_directory(data_path("cache"))


def database_dir() -> Path:
    return ensure_directory(data_path("data"))


def logs_dir() -> Path:
    return ensure_directory(data_path("logs"))


def exports_dir() -> Path:
    return ensure_directory(data_path("exports"))
