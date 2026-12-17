from __future__ import annotations

from dataclasses import dataclass
from config.paths import bundle_dir, resource_path, ensure_directory, runtime_root

BASE_DIR = bundle_dir()
RUNTIME_ROOT = runtime_root()
CACHE_DIR = RUNTIME_ROOT / "cache"
DATA_DIR = RUNTIME_ROOT / "data"
DB_PATH = DATA_DIR / "mlb_advanced_gameday.sqlite3"
LOG_DIR = RUNTIME_ROOT / "logs"
SCHEMA_PATH = resource_path("database", "schema.sql")
QSS_PATH = resource_path("config", "dark.qss")
THEME_QSS_PATH = resource_path("config", "theme.qss")

@dataclass(frozen=True, slots=True)
class Settings:
    app_name: str = "Dugout Atlas"
    app_version: str = "2.0"
    refresh_seconds: int = 30
    cache_ttl_days: int = 30
    current_season_cache_ttl_hours: int = 1
    current_savant_ttl_hours: float = 0.25
    request_timeout_seconds: int = 20
    request_retries: int = 3
    user_agent: str = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/152 Safari/537.36 Dugout-Atlas/2.0")
    mlb_api_base: str = "https://statsapi.mlb.com/api"
    mlb_logo_base: str = "https://www.mlbstatic.com/team-logos"

SETTINGS = Settings()

def ensure_runtime_dirs() -> None:
    for path in (CACHE_DIR, DATA_DIR, LOG_DIR): ensure_directory(path)
