# Dugout Atlas
# Copyright (c) 2026 dhtjr1236-eng
# Unauthorized redistribution or rebranding is prohibited.
"""Match player names independently of UI language; return MLBAM identities."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import logging
from threading import Lock
from time import monotonic
import unicodedata

from services import player_name_localization as names
from services.base_http import async_get_json
from services.provider_cache import shared_async, stamp

LOGGER = logging.getLogger(__name__)
_NO_MATCH = (4, 0)
_ROSTER_TTL = 3600
_ROSTER_CACHE: dict[int, tuple[int, float, tuple[dict, ...]]] = {}
_INDEX_LOCK = Lock()
_snapshot = None
_directory = None


def player_id(value) -> int:
    raw = str(value)
    return int(raw) if 1 <= len(raw) <= 10 and raw.isascii() and raw.isdecimal() else 0


@dataclass(frozen=True, slots=True)
class _Name:
    tokens: tuple[str, ...]
    compact: str

    @classmethod
    def parse(cls, text):
        decomposed = unicodedata.normalize("NFKD", str(text or ""))
        letters = []
        last_latin = False
        for ch in decomposed:
            if unicodedata.combining(ch):
                if not last_latin:
                    letters.append(ch)
            else:
                letters.append(ch)
                last_latin = ch.isascii() and ch.isalpha()
        # Latin diacritics are optional. Preserve Japanese dakuten and recompose Hangul.
        n = unicodedata.normalize("NFC", "".join(letters)).casefold()
        folded = "".join(ch if ch.isalnum() else " " for ch in n)
        tokens = tuple(folded.split())
        return cls(tokens, "".join(tokens))


def _match(term: _Name, query: _Name) -> int:
    if query.compact == term.compact:
        return 0
    if query.compact in term.tokens:
        return 1
    if term.compact.startswith(query.compact) or any(t.startswith(query.compact) for t in term.tokens):
        return 2
    return 3 if query.compact in term.compact else 4


def _score(terms, query: _Name) -> tuple[int, int]:
    best = min(((_match(term, query), quality) for quality, term in terms), default=_NO_MATCH)
    if best[0] == 4 and len(query.tokens) > 1:
        # Mixed-language and reversed names may match whole tokens, never
        # scattered letters (e.g. spacing "스 미 스" must still mean "스미스").
        tokens = {token for _, term in terms for token in term.tokens}
        if len(set(query.tokens)) == len(query.tokens) and tokens.issuperset(query.tokens):
            return (3, min(quality for quality, _ in terms))
    return best if best[0] < 4 else _NO_MATCH


def _terms(values, *, quality=0):
    return tuple((quality, item) for value in values if (item := _Name.parse(value)).compact)


def _aliases(row, field):
    values = row.get(field)
    return values if isinstance(values, (tuple, list)) else ()


def _locale_terms(pid, entry):
    for lang in ("ko", "ja"):
        value, source = entry.get(lang), entry.get(f"{lang}_source")
        if not isinstance(value, str) or not value.strip():
            continue
        if lang == "ko" and source == "derived-from-mlb-japan-katakana":
            if names.is_mlb_locale_profile(entry.get("ja_source"), pid, "ja"):
                yield from _terms((value,), quality=1)  # old pronunciation is a search hint only
        elif names.is_mlb_locale_profile(source, pid, lang):
            yield from _terms((value,))
            if lang == "ko" and names.is_mlb_locale_profile(entry.get("ja_source"), pid, "ja"):
                yield from _terms((entry.get("ko_legacy_alias"),), quality=1)


class _Directory:
    def __init__(self, seed, verified, cache):
        self.legacy = {}
        for row in seed:
            english = str(row.get("en") or "").strip()
            key = _Name.parse(english).compact
            if key:
                self.legacy[key] = english, _terms(
                    (english, row.get("ko"), row.get("ja"), *_aliases(row, "aliases"))
                )
        self.bound = {}
        for raw, entry in cache.items():
            pid = player_id(raw)
            if pid and isinstance(entry, dict) and (english := str(entry.get("en") or "").strip()):
                locale_terms = tuple(_locale_terms(pid, entry))
                if locale_terms:
                    self.bound[pid] = {"id": pid, "name": english}, _terms((english,)) + locale_terms
        for pid, entry in verified.items():
            english = entry["en"]
            row = {"id": pid, "name": english, "position": entry.get("position", "")}
            previous = self.bound.get(pid)
            terms = _terms((english, entry.get("ko"), entry.get("ja"), *_aliases(entry, "aliases")))
            terms += _terms(_aliases(entry, "legacy_aliases"), quality=1)
            self.bound[pid] = row, terms + (previous[1] if previous else ())

    def candidates(self, query):
        return [row for row, terms in self.bound.values() if _score(terms + self.seed_terms(row["name"]), query)[0] < 4]

    def seed_terms(self, english):
        entry = self.legacy.get(_Name.parse(english).compact)
        return entry[1] if entry else ()

    def row_score(self, row, query):
        bound = self.bound.get(row["id"])
        terms = _terms((row["name"], row.get("first_name"), row.get("last_name")))
        terms += self.seed_terms(row["name"])
        return _score(terms + (bound[1] if bound else ()), query)


def _name_directory():
    global _snapshot, _directory
    snapshot = names.LOCALIZER.search_snapshot()
    with _INDEX_LOCK:
        if _snapshot is None or any(old is not new for old, new in zip(_snapshot, snapshot)):
            _directory, _snapshot = _Directory(*snapshot), snapshot
        return _directory


def _cached_roster(season):
    row = _ROSTER_CACHE.get(season)
    return row[2] if row and row[0] == stamp("MLB") and row[1] > monotonic() else None


async def _load_roster(mlb_api, season):
    version = stamp("MLB")

    async def load():
        cached = _cached_roster(season)
        if cached is not None:
            return cached
        payload = await async_get_json(
            f"{mlb_api.base}/v1/sports/1/players",
            params={"season": season, "gameType": "R", "hydrate": "currentTeam"},
            timeout=5, retries=1,
        )
        rows = []
        for person in payload.get("people", []) or []:
            if not isinstance(person, dict):
                continue
            pid, name = player_id(person.get("id")), str(person.get("fullName") or "").strip()
            if not pid or not name:
                continue
            rows.append({
                "id": pid, "name": name,
                "first_name": str(person.get("firstName") or ""),
                "last_name": str(person.get("lastName") or ""),
                "position": str((person.get("primaryPosition") or {}).get("abbreviation") or ""),
                "team": str((person.get("currentTeam") or {}).get("name") or ""),
            })
        result = tuple(rows)
        if version == stamp("MLB") and result:
            _ROSTER_CACHE.clear()
            _ROSTER_CACHE[season] = (version, monotonic() + _ROSTER_TTL, result)
        return result

    return await shared_async(mlb_api, "MLB", ("player-search-roster", season), load)


async def search_players(mlb_api, text: str) -> list[dict]:
    raw = text.strip()
    query = _Name.parse(raw)
    if not 2 <= len(raw) <= 128 or not query.compact:
        return []

    directory = _name_directory()
    known = directory.candidates(query)
    known_names = {_Name.parse(row["name"]).compact for row in known}
    targets = {key: english for key, (english, terms) in directory.legacy.items()
               if key not in known_names and _score(terms, query)[0] < 4}
    season = date.today().year
    roster = _cached_roster(season)
    current = sorted(targets.values())
    roman = query.compact.isascii() and any(c.isalpha() for c in query.compact)
    lookup = raw if roman else current[0] if len(current) == 1 and roster is None else None
    direct = []
    net_failed = False
    # Only one people/search request and one shared roster request per input.
    # In particular, don't look up each of the matching seed names over the network.
    if lookup:
        async def fetch():
            return await mlb_api.search_people(lookup)

        try:
            direct = await shared_async(mlb_api, "MLB", ("player-search", lookup.casefold()), fetch)
        except Exception as exc:
            net_failed = True
            LOGGER.debug("MLB player search unavailable: %s", type(exc).__name__)

    def clean(row):
        if not isinstance(row, dict) or not (pid := player_id(row.get("id"))) or not row.get("name"):
            return None
        return {**row, "id": pid}

    direct = [row for value in direct if (row := clean(value)) is not None]
    if not roman:
        # A query translated via a legacy name is an exact identity hint, not a fuzzy
        # match on whatever similarly named players the remote search happened to return.
        direct = [r for r in direct if _Name.parse(r["name"]).compact in targets]
    matched_names = {_Name.parse(r["name"]).compact for r in direct}
    needs_roster = (roman and not any(directory.row_score(r, query)[0] < 4 for r in direct) or
                    bool(targets.keys() - matched_names))
    if roster is None and needs_roster and not net_failed:
        try:
            roster = await _load_roster(mlb_api, season)
        except Exception as exc:
            LOGGER.debug("MLB player roster unavailable: %s", type(exc).__name__)

    result = {}
    # Latest provider metadata enriches ID-matched local rows, never name-matched rows.
    for row in [*known, *(r for r in (roster or ()) if directory.row_score(r, query)[0] < 4), *direct]:
        pid = row["id"]
        item = result.setdefault(pid, {})
        item.update({k: v for k, v in row.items() if v is not None and v != ""})
    ordered = sorted(result.values(), key=lambda r: (
        directory.row_score(r, query), len(_Name.parse(r["name"]).compact), r["name"].casefold(), r["id"]
    ))
    return [{**row, "_search_rank": directory.row_score(row, query)[0]} for row in ordered[:10]]
