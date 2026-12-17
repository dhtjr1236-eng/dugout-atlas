"""Official season batting aggregates from the Baseball Savant Bat Tracking CSV."""
from __future__ import annotations

import csv
import math
from io import StringIO
from urllib.parse import urlencode

from services import provider_cache
from services.base_http import sync_get_text
from services.freshness import source_ttl_days

URL = "https://baseballsavant.mlb.com/leaderboard/bat-tracking"
MIN_SEASON = 2023
FIELDS = {
    "avg_bat_speed": ("avg_bat_speed", "value"),
    "swing_length": ("swing_length", "value"),
    "fast_swing_rate": ("hard_swing_rate", "rate"),
    "squared_up_per_swing": ("squared_up_per_swing", "rate"),
    "squared_up_per_contact": ("squared_up_per_bat_contact", "rate"),
    "blast_rate_swing": ("blast_per_swing", "rate"),
    "competitive_swings": ("swings_competitive", "count"),
}


def _metric(raw: str | None, kind: str) -> float | int | None:
    try:
        value = float(raw)
    except (ValueError, TypeError):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    if kind == "rate":
        return value * 100 if value <= 1 else None
    if kind == "count":
        return int(value) if value.is_integer() else None
    return value if value > 0 else None


def _parse_csv(text: str) -> dict[int, dict[str, float | int | None]]:
    reader = csv.DictReader(StringIO(text.lstrip("\ufeff")))
    columns = reader.fieldnames or []
    if (len(columns) != len(set(columns)) or "id" not in columns
            or not {"avg_bat_speed", "swings_competitive"}.issubset(columns)):
        raise ValueError("Unexpected Baseball Savant Bat Tracking headers")
    rows = {}
    ambiguous = set()
    for row in reader:
        raw_id = (row.get("id") or "").strip()
        if not raw_id.isascii() or not raw_id.isdecimal() or len(raw_id) > 9:
            continue
        player_id = int(raw_id)
        if player_id <= 0:
            continue
        if player_id in rows or player_id in ambiguous:
            rows.pop(player_id, None)
            ambiguous.add(player_id)
            continue
        rows[player_id] = {
            key: _metric(row.get(column), kind) for key, (column, kind) in FIELDS.items()
        }
    return rows


class BatTrackingService:
    """One shared regular-season leaderboard request, not one request per player."""

    def fetch_player(self, season: int, player_id: int) -> dict:
        if season < MIN_SEASON or player_id <= 0:
            return {}
        filters = {"seasonStart": season, "seasonEnd": season,
                   "type": "batter", "minSwings": 1, "gameType": "R"}
        params = {**filters, "csv": "true"}

        def download():
            return _parse_csv(sync_get_text(URL, params=params, timeout=8, retries=1))

        entry = provider_cache.request(
            self, "Savant", provider_cache.key(URL, params),
            source_ttl_days(season, savant=True) * 86400, download, stale=True, limit=8,
        )
        if entry.error is not None:
            raise entry.error
        player = entry.value.get(player_id)
        if not player or not any(value is not None for value in player.values()):
            return {}
        return {**player, "source_url": f"{URL}?{urlencode(filters)}", "fetched_at": entry.as_of}
