from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import tempfile
import threading
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from services.base_http import HttpError, sync_get_page

from config.preferences import read_preferences
from config.settings import DATA_DIR, RUNTIME_ROOT, SETTINGS
from services.team_localization import apply_team_ref, localized_team_name

LOGGER = logging.getLogger(__name__)
from config.paths import resource_path, player_override_path
SEED_PATH = resource_path("config", "player_names_seed.json")
VERIFIED_PATH = resource_path("config", "player_names_verified.json")
CACHE_PATH = DATA_DIR / "player_name_locales.json"
MLB_PLAYER_PAGE = "https://www.mlb.com/{locale}/player/{slug}-{player_id}"


def _norm(value: str) -> str:
    value = unicodedata.normalize("NFKD", str(value or "")).casefold()
    return "".join(ch for ch in value if ch.isalnum())


def is_mlb_locale_profile(source, player_id: int | str, locale: str) -> bool:
    try:
        url = urlsplit(str(source))
    except ValueError:
        return False
    return (url.scheme == "https" and url.netloc in {"mlb.com", "www.mlb.com"} and
            url.path.startswith(f"/{locale}/player/") and url.path.rstrip("/").endswith(f"-{player_id}"))


def _contains_hangul(value) -> bool:
    return isinstance(value, str) and any("가" <= ch <= "힣" for ch in value)


def _slug(value: str) -> str:
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", ascii_value).strip("-").lower() or "player"


def extract_mlb_locale_player_name(page_html: str, language: str) -> str | None:
    """Return only the localized player name from MLB locale page metadata."""
    patterns = (
        r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title["\']',
        r'<meta[^>]+name=["\']twitter:title["\'][^>]+content=["\']([^"\']+)["\']',
        r"<title[^>]*>(.*?)</title>",
    )
    suffixes = (
        " Stats,", " Stats |", " Statistics,", " Player Profile", " Fantasy News",
        " 통계", " 기록", " 統計", " 成績", " | MLB", " - MLB",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, page_html, re.I | re.S):
            text = html.unescape(re.sub(r"\s+", " ", match.group(1))).strip()
            for marker in suffixes:
                pos = text.find(marker)
                if pos > 0:
                    text = text[:pos].strip()
            text = re.sub(r"\s+#\d+\s*$", "", text).strip()
            if text and len(text) <= 80 and "MLB.com" not in text:
                return text
    return None


_KANA = {
    "ア":"아","イ":"이","ウ":"우","エ":"에","オ":"오","カ":"카","キ":"키","ク":"쿠","ケ":"케","コ":"코",
    "ガ":"가","ギ":"기","グ":"구","ゲ":"게","ゴ":"고","サ":"사","シ":"시","ス":"스","セ":"세","ソ":"소",
    "ザ":"자","ジ":"지","ズ":"즈","ゼ":"제","ゾ":"조","タ":"타","チ":"치","ツ":"츠","テ":"테","ト":"토",
    "ダ":"다","デ":"데","ド":"도","ナ":"나","ニ":"니","ヌ":"누","ネ":"네","ノ":"노","ハ":"하","ヒ":"히",
    "フ":"프","ヘ":"헤","ホ":"호","バ":"바","ビ":"비","ブ":"부","ベ":"베","ボ":"보","パ":"파","ピ":"피",
    "プ":"푸","ペ":"페","ポ":"포","マ":"마","ミ":"미","ム":"무","メ":"메","モ":"모","ヤ":"야","ユ":"유",
    "ヨ":"요","ラ":"라","リ":"리","ル":"루","レ":"레","ロ":"로","ワ":"와","ン":"ㄴ",
}
_DIGRAPHS = {
    "キャ":"캬","キュ":"큐","キョ":"쿄","シャ":"샤","シュ":"슈","ショ":"쇼","ジャ":"자","ジュ":"주","ジョ":"조",
    "チャ":"차","チュ":"추","チョ":"초","ニャ":"냐","ニュ":"뉴","ニョ":"뇨","リャ":"랴","リュ":"류","リョ":"료",
    "ファ":"파","フィ":"피","フェ":"페","フォ":"포","ティ":"티","ディ":"디","ウィ":"위","ウェ":"웨","ウォ":"워",
}

def katakana_to_hangul(value: str) -> str:
    text=str(value or "").strip()
    out=""; i=0
    while i < len(text):
        two=text[i:i+2]
        if two in _DIGRAPHS:
            out += _DIGRAPHS[two]; i += 2; continue
        ch=text[i]
        if ch in {"・","･"}:
            out += " "
        elif ch.isspace():
            if out and not out.endswith(" "): out += " "
        elif ch in {"ッ","ー"}:
            pass
        else:
            out += _KANA.get(ch,ch)
        i += 1
    return re.sub(r"\s+"," ",out).strip()


class PlayerNameLocalizer:
    def __init__(self, seed_path: Path = SEED_PATH, cache_path: Path = CACHE_PATH,
                 override_path: Path | None = None, verified_path: Path = VERIFIED_PATH) -> None:
        self.seed_path = Path(seed_path)
        self.cache_path = Path(cache_path)
        self.seed = self._read(self.seed_path)
        self.cache = self._read(self.cache_path)
        verified = self._read(verified_path).get("players", [])
        self._verified_players = {
            row["id"]: row for row in verified if isinstance(row, dict)
            and type(row.get("id")) is int and row["id"] > 0
            and isinstance(row.get("en"), str) and row["en"].strip()
        } if isinstance(verified, list) else {}
        self._state_lock = threading.Lock()
        self._writer_lock = threading.Lock()
        self._override_lock = threading.Lock()
        self._cache_version = self._saved_version = 0
        self._pairs_by_language = {}
        # Pages MLB answered without a localized name: do not ask again this session.
        self._no_page: set[tuple[int, str]] = set()
        self._override_path = (Path(override_path) if override_path is not None else
                               player_override_path(RUNTIME_ROOT))
        self._override_signature = object()
        self._refresh_override()

    def _refresh_override(self) -> None:
        # Publish a complete seed/override index. Workers never edit published rows.
        with self._override_lock:
            try:
                st = self._override_path.stat()
                signature = (st.st_mtime_ns, st.st_size, st.st_ctime_ns)
            except OSError:
                signature = None
            if signature == self._override_signature:
                return
            players = self._load_override(self._override_path)
            by_name = {}
            for row in players:
                for value in (row.get("en"), row.get("ko"), row.get("ja"), *(row.get("aliases") or ())):
                    if value:
                        # Preserve the legacy first matching row for ambiguous aliases.
                        by_name.setdefault(_norm(str(value)), row)
            with self._state_lock:
                self.players, self._seed_by_name = players, by_name
                self._pairs_by_language.clear()
            self._override_signature = signature

    def _load_override(self, path: Path) -> list[dict[str, Any]]:
        """Merge validated display names; never change provider ID matching."""
        players = [row for row in self.seed.get("players", []) if isinstance(row, dict)]
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            rows = payload.get("players") if isinstance(payload, dict) else None
            if not isinstance(rows, list):
                raise ValueError("Expected players list")
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("en"), str) or not row["en"].strip():
                    raise ValueError("Expected English name")
                if any(k in row and (not isinstance(row[k], str) or not row[k].strip()) for k in ("ko", "ja")):
                    raise ValueError("Expected display name string")
                if any(k not in {"en", "ko", "ja"} for k in row):
                    raise ValueError("Unsupported override field")
            merged = {_norm(row.get("en", "")): dict(row) for row in players}
            for row in rows:
                key = _norm(row["en"])
                entry = merged.setdefault(key, {})
                entry.update(row)
                entry["locked_locales"] = sorted(set(entry.get("locked_locales", [])) | set(row))
            return list(merged.values())
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            LOGGER.warning("Invalid or unreadable player name override; using seed names")
        return players

    @staticmethod
    def _read(path: Path) -> dict[str, Any]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def search_snapshot(self):
        # Search workers can safely keep these snapshots while a new cache is published.
        self._refresh_override()
        with self._state_lock:
            return self.players, self._verified_players, self.cache

    @staticmethod
    def language() -> str:
        language = str(read_preferences().get("language", "en"))
        return language if language in {"en", "ko", "ja"} else "en"

    def seed_entry(self, english_name: str) -> dict[str, Any]:
        return self._seed_by_name.get(_norm(english_name), {})

    @staticmethod
    def _sanitize_cached_display_name(value: Any) -> str:
        text=str(value or "").strip()
        for marker in (" Stats,"," Stats |"," Statistics,"," Player Profile"," Fantasy News"," | MLB"," - MLB"):
            pos=text.find(marker)
            if pos > 0: text=text[:pos].strip()
        return text

    def display_name(self, player_id: int, english_name: str, language: str | None = None) -> str:
        language = language or str(read_preferences().get("language", "en"))
        self._refresh_override()
        seed = self.seed_entry(english_name)
        if language == "en":
            return str(seed.get("en") or english_name) if "en" in (seed.get("locked_locales") or []) else english_name
        if language in (seed.get("locked_locales") or []):
            return str(seed.get(language) or english_name)
        curated = str(self._verified_players.get(int(player_id), {}).get(language) or "").strip()
        if curated:
            return curated
        cached = self.cache.get(str(int(player_id)), {})
        if isinstance(cached, dict) and (language != "ko" or (
                is_mlb_locale_profile(cached.get("ko_source"), int(player_id), "ko") and _contains_hangul(cached.get("ko")))):
            cached_name = self._sanitize_cached_display_name(cached.get(language))
            if cached_name:
                return cached_name
        # An old kana-derived spelling remains a search alias, not a canonical Korean name.
        return str(seed.get(language) or "").strip() or english_name

    def display_team(self, english_name: str, team: str, season: int = 2026) -> str:
        self._refresh_override()
        explicit = str(self.seed_entry(english_name).get(f"team_{season}") or team or "")
        return localized_team_name(None, explicit, self.language(), short=False)

    def alias_english_names(self, query: str) -> list[str]:
        self._refresh_override()
        needle = _norm(query)
        if len(needle) < 2:
            return []
        found: list[str] = []
        for row in self.players:
            values = [row.get("en", ""), row.get("ko", ""), row.get("ja", ""), *(row.get("aliases", []) or [])]
            if any(needle in _norm(str(value)) for value in values if value):
                name = str(row.get("en") or "")
                if name and name not in found:
                    found.append(name)
        return found

    def replacement_pairs(self) -> tuple[tuple[str, str], ...]:
        """Immutable per-language table for a single consistent seed/cache generation."""
        self._refresh_override()
        language = str(read_preferences().get("language", "en"))
        with self._state_lock:
            players, index, cache = self.players, self._seed_by_name, self.cache
            hit = self._pairs_by_language.get(language)
            if hit is not None and hit[0] is players and hit[1] is cache:
                return hit[2]
        pairs = self._build_replacement_pairs(language, players, index, cache)
        with self._state_lock:
            if players is self.players and cache is self.cache:
                self._pairs_by_language[language] = (players, cache, pairs)
        return pairs

    def _build_replacement_pairs(self, language, players, index, cache) -> tuple[tuple[str, str], ...]:
        pairs: list[tuple[str, str]] = []
        for row in players:
            target = str(row.get(language) or row.get("en") or "")
            if not target:
                continue
            values = [row.get("en", ""), row.get("ko",""), row.get("ja",""), *(row.get("aliases", []) or [])]
            for value in values:
                source = str(value or "").strip()
                if source and source != target and source not in target:
                    pairs.append((source, target))
        for pid, cached in cache.items():
            if not isinstance(cached, dict):
                continue
            raw_id = str(pid)
            curated = self._verified_players.get(int(raw_id), {}) if raw_id.isascii() and raw_id.isdecimal() and len(raw_id) <= 10 else {}
            seed = index.get(_norm(str(cached.get("en") or "")), {})
            target = str((seed if language in (seed.get("locked_locales") or []) else curated).get(language) or "")
            if not target and (language != "ko" or (
                    is_mlb_locale_profile(cached.get("ko_source"), raw_id, "ko") and _contains_hangul(cached.get("ko")))):
                target = self._sanitize_cached_display_name(cached.get(language))
            if not target:
                continue
            for value in (cached.get("en"), cached.get("ko"), cached.get("ja")):
                source=self._sanitize_cached_display_name(value)
                if source and source != target and source not in target:
                    pairs.append((source,target))
        for verified in self._verified_players.values():
            primary = verified.get(language)
            if primary and language not in (index.get(_norm(verified["en"]), {}).get("locked_locales") or ()):
                for source in (verified["en"], *(verified.get("legacy_aliases") or ())):
                    if source != primary:
                        pairs.append((source, primary))
        pairs.sort(key=lambda item: len(item[0]), reverse=True)
        return tuple(dict.fromkeys(pairs))

    def _fetch_locale_name(self, player_id: int, english_name: str, language: str) -> tuple[str | None, str]:
        url = MLB_PLAYER_PAGE.format(locale=language, slug=quote(_slug(english_name)), player_id=player_id)
        try:
            page, final_url = sync_get_page(url, timeout=min(15, SETTINGS.request_timeout_seconds))
            if not is_mlb_locale_profile(final_url, player_id, language):
                return None, url
            name = extract_mlb_locale_player_name(page, language)
            url = final_url
        except HttpError as error:
            if error.status in (404, 410):
                self._no_page.add((player_id, language))
            return None, url
        name=self._sanitize_cached_display_name(name)
        if not name or _norm(name)==_norm(english_name) or language == "ko" and not _contains_hangul(name):
            return None,url
        return name,url

    def missing_languages(self, player_id: int, english_name: str,
                          languages: tuple[str, ...] | None = None) -> list[str]:
        """Languages for which an official name still has to be requested."""
        seed = self.seed_entry(english_name)
        curated = self._verified_players.get(player_id, {})
        current = self.cache.get(str(player_id), {})
        found = []
        for language in languages or ("ko", "ja"):
            if (language not in {"ko", "ja"} or language in (seed.get("locked_locales") or [])
                    or (player_id, language) in self._no_page):
                continue
            provisional = (language == "ko"
                           and current.get("ko_source") == "derived-from-mlb-japan-katakana")
            if curated.get(language) or seed.get(language) or (current.get(language) and not provisional):
                continue
            found.append(language)
        return found

    def ensure_official_names(self, player_id: int, english_name: str, *, languages: tuple[str,...] | None = None) -> None:
        self._refresh_override()
        original = self.cache.get(str(player_id), {})
        current = dict(original)
        changed=False
        for language in self.missing_languages(player_id, english_name, languages):
            name,url=self._fetch_locale_name(player_id,english_name,language)
            if name:
                current[language]=name; current[f"{language}_source"]=url; changed=True
        if changed:
            with self._state_lock:
                latest = self.cache.get(str(player_id), {})
                merged = dict(latest)
                for lang in ("ko", "ja"):
                    # Concurrent lookups for one ID may fill different languages.
                    # An official value can replace a provisional transliteration.
                    value = current.get(lang)
                    source_key = f"{lang}_source"
                    if not value or (original.get(lang) == value
                                     and original.get(source_key) == current.get(source_key)):
                        continue
                    if not latest.get(lang) or (latest.get(source_key) == "derived-from-mlb-japan-katakana"
                                               and current.get(source_key) != latest.get(source_key)):
                        if lang == "ko" and latest.get(lang) and latest[lang] != value:
                            merged["ko_legacy_alias"] = latest[lang]
                        merged[lang], merged[source_key] = value, current.get(source_key)
                if merged != latest or not latest.get("en"):
                    merged["en"] = english_name
                if merged != latest:
                    self.cache = {**self.cache, str(player_id): merged}
                    self._cache_version += 1
                    self._pairs_by_language.clear()
        # A subsequent cache hit also retries a failed disk write without refetch.
        self._persist_if_dirty()

    def _persist_if_dirty(self):
        with self._state_lock:
            if self._cache_version == self._saved_version:
                return
        # Serialize writers, not UI reads or HTTP. Always take the latest snapshot
        # after acquiring the writer lock so a stale saver cannot win a race.
        with self._writer_lock:
            with self._state_lock:
                version, snapshot = self._cache_version, self.cache
                if version == self._saved_version:
                    return
            try:
                self._write_snapshot(snapshot)
            except OSError:
                LOGGER.warning("Player name cache could not be saved; will retry")
                return
            with self._state_lock:
                self._saved_version = version

    def _write_snapshot(self, snapshot):
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                             prefix=f".{self.cache_path.name}.", suffix=".tmp",
                                             dir=self.cache_path.parent) as f:
                temp = Path(f.name)
                json.dump(snapshot, f, ensure_ascii=False, indent=2)
            temp.replace(self.cache_path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)


LOCALIZER = PlayerNameLocalizer()


def localized_player_name(player_id: int, english_name: str, language: str | None = None) -> str:
    return LOCALIZER.display_name(player_id, english_name, language)


def localized_player_team(english_name: str, team: str, season: int = 2026) -> str:
    return LOCALIZER.display_team(english_name, team, season)


def _replace_names(text: str, pairs: tuple[tuple[str, str], ...]) -> str:
    result = str(text or "")
    for source, target in pairs:
        result = result.replace(source, target)
    return result


def _replace_widget_tree(root: Any) -> None:
    from PyQt6.QtWidgets import QAbstractButton, QGroupBox, QLabel, QListWidget, QTableWidget, QWidget
    pairs = LOCALIZER.replacement_pairs()
    translated = {}

    def localize(text, setter):
        if text not in translated:
            translated[text] = _replace_names(text, pairs)
        if translated[text] != text:
            setter(translated[text])

    widgets = [root, *root.findChildren(QWidget)]
    for widget in widgets:
        if isinstance(widget, QLabel):
            localize(widget.text(), widget.setText)
        elif isinstance(widget, QAbstractButton):
            localize(widget.text(), widget.setText)
        elif isinstance(widget, QGroupBox):
            localize(widget.title(), widget.setTitle)
        elif isinstance(widget, QListWidget):
            for index in range(widget.count()):
                item = widget.item(index)
                localize(item.text(), item.setText)
        elif isinstance(widget, QTableWidget):
            for row in range(widget.rowCount()):
                for col in range(widget.columnCount()):
                    item = widget.item(row, col)
                    if item is not None:
                        localize(item.text(), item.setText)


def _game_people(detail: Any) -> list[Any]:
    people = (
        getattr(detail,"batter",None), getattr(detail,"pitcher",None),
        *getattr(detail,"away_lineup",[]), *getattr(detail,"home_lineup",[]),
        *getattr(detail,"away_pitchers",[]), *getattr(detail,"home_pitchers",[]),
    )
    return [person for person in people if person is not None]


def _named_people(detail: Any) -> dict[int, str]:
    """Everyone the game pages name, including pinch hitters outside the lineup."""
    found = {int(person.id): str(person.name) for person in _game_people(detail)
             if getattr(person, "id", 0) and getattr(person, "name", "")}
    plays = ((detail.raw or {}).get("liveData") or {}).get("plays") or {}
    for play in plays.get("allPlays") or ():
        for role in ("batter", "pitcher"):
            person = (play.get("matchup") or {}).get(role) or {}
            if type(person.get("id")) is int and person.get("fullName"):
                found.setdefault(person["id"], person["fullName"])
    return found


async def complete_game_names(detail: Any) -> bool:
    """Fetch the names a shown game still lacks; True when any label changes."""
    pending, detail.names_pending = detail.names_pending, {}
    language = LOCALIZER.language()
    if not pending or language not in {"ko", "ja"}:
        return False
    wanted = ("ko", "ja") if language == "ko" else ("ja",)
    before = [localized_player_name(pid, name, language) for pid, name in pending.items()]
    await asyncio.gather(*(asyncio.to_thread(LOCALIZER.ensure_official_names, pid, name, languages=wanted)
                           for pid, name in pending.items()), return_exceptions=True)
    return before != [localized_player_name(pid, name, language) for pid, name in pending.items()]


def _apply_localized_game_detail(detail: Any, language: str) -> None:
    for person in _game_people(detail):
        try: pid=int(person.id)
        except (AttributeError,TypeError,ValueError): continue
        person.name=localized_player_name(pid,str(person.name),language)
    apply_team_ref(detail.away,language); apply_team_ref(detail.home,language)


def install_player_name_localization() -> None:
    from PyQt6.QtCore import QTimer
    from services.player_service import PlayerService
    from services.mlb_api import MLBApiService
    from ui.game_view import GameView
    from ui.lineup_view import LineupView

    if getattr(PlayerService, "_player_name_localization_installed", False):
        return

    original_live_game = MLBApiService.get_live_game
    original_schedule = MLBApiService.get_schedule
    original_standings = MLBApiService.get_standings
    original_league_team_stats = MLBApiService.get_league_team_stats
    original_bundle = PlayerService.get_bundle
    original_lineup = LineupView.set_game
    original_game = GameView.set_game

    async def get_bundle(self: PlayerService, player_id: int, season: int) -> Any:
        bundle = await original_bundle(self, player_id, season)
        language=LOCALIZER.language()
        wanted=("ko","ja") if language=="ko" else (("ja",) if language=="ja" else ("ko","ja"))
        await asyncio.to_thread(LOCALIZER.ensure_official_names,bundle.profile.id,bundle.profile.full_name,languages=wanted)
        return bundle

    async def localized_live_game(self: MLBApiService, game_pk: int) -> Any:
        detail=await original_live_game(self,game_pk)
        language=LOCALIZER.language()
        if language in {"ko","ja"}:
            wanted=("ko","ja") if language=="ko" else ("ja",)
            # Never hold the score back for names. The controller completes them.
            detail.names_pending = {
                pid: name for pid, name in _named_people(detail).items()
                if LOCALIZER.missing_languages(pid, name, wanted)}
            _apply_localized_game_detail(detail,language)
        return detail

    async def localized_schedule(self: MLBApiService, game_date: Any) -> list[Any]:
        games=await original_schedule(self,game_date)
        language=LOCALIZER.language()
        if language in {"ko","ja"}:
            for game in games:
                apply_team_ref(game.away,language); apply_team_ref(game.home,language)
        return games

    async def localized_standings(self: MLBApiService, season: int, standings_type: str="regularSeason") -> list[dict[str,Any]]:
        rows=await original_standings(self,season,standings_type)
        language=LOCALIZER.language()
        if language in {"ko","ja"}:
            for row in rows:
                row["team"]=localized_team_name(int(row.get("team_id",0) or 0),str(row.get("team","")),language)
        return rows

    async def localized_league_stats(self: MLBApiService, season: int) -> list[dict[str,Any]]:
        rows=await original_league_team_stats(self,season)
        language=LOCALIZER.language()
        if language in {"ko","ja"}:
            for row in rows:
                row["team"]=localized_team_name(int(row.get("team_id",0) or 0),str(row.get("team","")),language)
        return rows

    def lineup(self: LineupView, detail: Any) -> None:
        original_lineup(self, detail)
        _replace_widget_tree(self)

    def game(self: GameView, detail: Any) -> None:
        original_game(self, detail)
        _replace_widget_tree(self)

    MLBApiService.get_live_game = localized_live_game  # type: ignore[method-assign]
    MLBApiService.get_schedule = localized_schedule  # type: ignore[method-assign]
    MLBApiService.get_standings = localized_standings  # type: ignore[method-assign]
    MLBApiService.get_league_team_stats = localized_league_stats  # type: ignore[method-assign]
    PlayerService.get_bundle = get_bundle  # type: ignore[method-assign]
    LineupView.set_game = lineup  # type: ignore[method-assign]
    GameView.set_game = game  # type: ignore[method-assign]

    try:
        import ui.settings_dialog as settings_dialog
        original_set_language = settings_dialog.set_language

        def set_language(language: str) -> None:
            original_set_language(language)
            QTimer.singleShot(0, lambda: [_replace_widget_tree(w) for w in __import__("PyQt6.QtWidgets", fromlist=["QApplication"]).QApplication.topLevelWidgets()])

        settings_dialog.set_language = set_language
    except Exception:
        LOGGER.exception("player-name language refresh hook failed")

    PlayerService._player_name_localization_installed = True  # type: ignore[attr-defined]
