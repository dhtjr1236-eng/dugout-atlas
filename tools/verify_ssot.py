#!/usr/bin/env python3
"""Closed-schema SSOT cross-validator for Dugout Atlas.

Inspired by Doppel's stage_helper_rules.py --verify & verify_release_inputs.py:
1. 3-language translation symmetry (en/ko/ja) & unique English keys
2. theme_tokens.py <-> theme.qss / dark.qss token reference integrity
3. player_names_seed.json & player_names_verified.json schema/ID integrity
4. config/doctor/{codes,knowledge,authority}.json closed-schema cross-checks + SHA-256 manifest
5. PyInstaller spec resource existence & pyproject.toml <-> settings.py version parity
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DOCTOR_DIR = ROOT / "config" / "doctor"
DOCTOR_TRACKED = ("codes.json", "knowledge.json", "authority.json")
VALID_SEVERITIES = {"error", "warning", "info"}
VALID_CONFIDENCE = {"verified", "documented", "observed", "candidate"}
VALID_ACTION_KINDS = {"restoration", "reversible", "userGuided"}
QSS_TOKEN_RE = re.compile(r"\{\{(--[a-z0-9-]+)\}\}")
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
SPEC_RESOURCE_RE = re.compile(r"'((?:config|database|docs|tools)/[^']+)'")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assert_closed(obj: object, expected: set[str], label: str) -> None:
    if not isinstance(obj, dict):
        raise AssertionError(f"{label}: expected JSON object")
    actual = set(obj.keys())
    if actual != expected:
        raise AssertionError(
            f"{label}: closed-schema mismatch extra={sorted(actual - expected)} missing={sorted(expected - actual)}"
        )


def check_translations() -> int:
    rows = json.loads((ROOT / "config" / "translations.json").read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise AssertionError("translations.json: expected non-empty list")
    seen_en: set[str] = set()
    for idx, row in enumerate(rows):
        _assert_closed(row, {"en", "ko", "ja"}, f"translations.json[{idx}]")
        for lang in ("en", "ko", "ja"):
            val = row[lang]
            if not isinstance(val, str) or not val.strip():
                raise AssertionError(f"translations.json[{idx}].{lang}: must be non-empty string")
        if row["en"] in seen_en:
            raise AssertionError(f"translations.json[{idx}]: duplicate 'en' key {row['en']!r}")
        seen_en.add(row["en"])
    return len(rows)


def check_theme_tokens() -> int:
    from config.theme_tokens import ACCENT_OVERRIDES, DARK_TOKENS, LIGHT_TOKENS, tokens_for

    if set(DARK_TOKENS.keys()) != set(LIGHT_TOKENS.keys()):
        raise AssertionError("theme_tokens.py: DARK_TOKENS and LIGHT_TOKENS key sets differ")
    for accent, themes in ACCENT_OVERRIDES.items():
        _assert_closed(themes, {"dark", "light"}, f"ACCENT_OVERRIDES[{accent}]")
        for mode, overrides in themes.items():
            for key, value in overrides.items():
                if key not in DARK_TOKENS:
                    raise AssertionError(f"ACCENT_OVERRIDES[{accent}][{mode}]: unknown token {key}")
                if key.startswith("--color-") and not HEX_COLOR_RE.match(value):
                    raise AssertionError(f"ACCENT_OVERRIDES[{accent}][{mode}][{key}]: invalid hex {value!r}")

    referenced: set[str] = set()
    for qss_name in ("theme.qss", "dark.qss"):
        text = (ROOT / "config" / qss_name).read_text(encoding="utf-8")
        referenced.update(QSS_TOKEN_RE.findall(text))

    runtime_icon_tokens = {"--chevron-up", "--chevron-down"}
    for direction in ("up", "down"):
        if not (ROOT / "config" / f"chevron_{direction}.svg").is_file():
            raise AssertionError(f"theme_tokens: missing icon config/chevron_{direction}.svg")

    for theme in ("light", "dark"):
        for accent in ACCENT_OVERRIDES:
            resolved = tokens_for(theme, accent)
            missing = referenced - set(resolved.keys()) - runtime_icon_tokens
            if missing:
                raise AssertionError(f"theme_tokens({theme}, {accent}): missing QSS tokens {sorted(missing)}")
    return len(referenced)


def check_player_names() -> tuple[int, int]:
    seed = json.loads((ROOT / "config" / "player_names_seed.json").read_text(encoding="utf-8"))
    if not isinstance(seed.get("players"), list) or not seed["players"]:
        raise AssertionError("player_names_seed.json: missing players list")
    for idx, p in enumerate(seed["players"]):
        if not isinstance(p.get("en"), str) or not p["en"].strip():
            raise AssertionError(f"player_names_seed.json[{idx}]: missing 'en'")

    verified = json.loads((ROOT / "config" / "player_names_verified.json").read_text(encoding="utf-8"))
    players = verified.get("players")
    if not isinstance(players, list) or not players:
        raise AssertionError("player_names_verified.json: missing players list")
    seen_ids: set[int] = set()
    for idx, p in enumerate(players):
        pid = p.get("id")
        if type(pid) is not int or pid <= 0:
            raise AssertionError(f"player_names_verified.json[{idx}]: invalid MLBAM id {pid!r}")
        if pid in seen_ids:
            raise AssertionError(f"player_names_verified.json[{idx}]: duplicate MLBAM id {pid}")
        seen_ids.add(pid)
        for field in ("en", "ko"):
            if not isinstance(p.get(field), str) or not p[field].strip():
                raise AssertionError(f"player_names_verified.json[{idx}]: missing {field!r}")
    return len(seed["players"]), len(players)


def check_doctor_ssot(update_manifest: bool) -> tuple[int, int, int, str]:
    codes_doc = json.loads((DOCTOR_DIR / "codes.json").read_text(encoding="utf-8"))
    kb_doc = json.loads((DOCTOR_DIR / "knowledge.json").read_text(encoding="utf-8"))
    auth_doc = json.loads((DOCTOR_DIR / "authority.json").read_text(encoding="utf-8"))

    _assert_closed(codes_doc, {"schemaVersion", "project", "entries"}, "doctor/codes.json")
    seen_codes: set[str] = set()
    families: set[str] = set()
    for idx, entry in enumerate(codes_doc["entries"]):
        label = f"doctor/codes.json[{idx}]"
        _assert_closed(entry, {"code", "family", "severity", "meaning", "references"}, label)
        code = entry["code"]
        if not isinstance(code, str) or not re.fullmatch(r"DA\d{4}", code):
            raise AssertionError(f"{label}: invalid code {code!r}")
        if code in seen_codes:
            raise AssertionError(f"{label}: duplicate code {code}")
        seen_codes.add(code)
        if entry["severity"] not in VALID_SEVERITIES:
            raise AssertionError(f"{label}: invalid severity {entry['severity']!r}")
        families.add(entry["family"])
        for rel in entry["references"]:
            target = (ROOT / rel).resolve()
            if not target.is_relative_to(ROOT.resolve()) or not target.exists():
                raise AssertionError(f"{label}: missing reference {rel!r}")

    _assert_closed(auth_doc, {"schemaVersion", "unknownAction", "neverEffects", "actions"}, "doctor/authority.json")
    if auth_doc["unknownAction"] != "never":
        raise AssertionError("doctor/authority.json: unknownAction must be 'never'")
    seen_actions: set[str] = set()
    for idx, action in enumerate(auth_doc["actions"]):
        label = f"doctor/authority.json[{idx}]"
        _assert_closed(action, {"id", "kind", "askEachTime", "verification", "label", "description"}, label)
        aid = action["id"]
        if aid in seen_actions:
            raise AssertionError(f"{label}: duplicate action id {aid!r}")
        seen_actions.add(aid)
        if action["kind"] not in VALID_ACTION_KINDS:
            raise AssertionError(f"{label}: invalid kind {action['kind']!r}")
        if type(action["askEachTime"]) is not bool:
            raise AssertionError(f"{label}: askEachTime must be bool")

    _assert_closed(kb_doc, {"schemaVersion", "about", "entries"}, "doctor/knowledge.json")
    seen_kb_ids: set[str] = set()
    for idx, entry in enumerate(kb_doc["entries"]):
        label = f"doctor/knowledge.json[{idx}]"
        _assert_closed(
            entry,
            {"id", "area", "title", "symptoms", "cause", "checks", "fixes", "confidence", "codes", "action_ids"},
            label,
        )
        if entry["id"] in seen_kb_ids:
            raise AssertionError(f"{label}: duplicate id {entry['id']!r}")
        seen_kb_ids.add(entry["id"])
        if entry["area"] not in families:
            raise AssertionError(f"{label}: unknown area {entry['area']!r}")
        if entry["confidence"] not in VALID_CONFIDENCE:
            raise AssertionError(f"{label}: invalid confidence {entry['confidence']!r}")
        missing_codes = set(entry["codes"]) - seen_codes
        if missing_codes:
            raise AssertionError(f"{label}: unknown codes {sorted(missing_codes)}")
        missing_actions = set(entry["action_ids"]) - seen_actions
        if missing_actions:
            raise AssertionError(f"{label}: unknown action_ids {sorted(missing_actions)}")

    file_hashes = {name: _sha256(DOCTOR_DIR / name) for name in DOCTOR_TRACKED}
    rules_hash = hashlib.sha256(
        json.dumps(file_hashes, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    manifest = {"schemaVersion": 1, "rulesHash": rules_hash, "files": file_hashes}
    expected_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    manifest_path = DOCTOR_DIR / "manifest.json"

    if update_manifest:
        manifest_path.write_bytes(expected_bytes)
    else:
        if not manifest_path.is_file():
            raise AssertionError("config/doctor/manifest.json missing; run tools/verify_ssot.py --update-manifest")
        if manifest_path.read_bytes() != expected_bytes:
            raise AssertionError("config/doctor/manifest.json is stale; run tools/verify_ssot.py --update-manifest")

    return len(seen_codes), len(seen_kb_ids), len(seen_actions), rules_hash


def check_packaging_and_version() -> str:
    from config.settings import SETTINGS

    pyproject_ver = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if pyproject_ver != SETTINGS.app_version:
        raise AssertionError(f"Version mismatch: pyproject.toml={pyproject_ver} vs SETTINGS={SETTINGS.app_version}")

    for spec_rel in ("tools/pyinstaller/DugoutAtlas.spec", "tools/pyinstaller/DugoutAtlas.macos.spec"):
        spec_path = ROOT / spec_rel
        if not spec_path.is_file():
            raise AssertionError(f"Missing packaging spec: {spec_rel}")
        text = spec_path.read_text(encoding="utf-8")
        for resource_rel in SPEC_RESOURCE_RE.findall(text):
            if resource_rel.startswith("tools/installer/assets/app.icns"):
                # macOS .icns is generated at macOS build time if absent on Windows.
                continue
            if not (ROOT / resource_rel).exists():
                raise AssertionError(f"{spec_rel}: listed resource does not exist: {resource_rel}")
    return pyproject_ver


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Dugout Atlas SSOT integrity.")
    parser.add_argument("--verify", action="store_true", help="Fail if doctor manifest.json is missing or stale.")
    parser.add_argument("--update-manifest", action="store_true", help="Regenerate config/doctor/manifest.json.")
    args = parser.parse_args()

    tr_count = check_translations()
    token_count = check_theme_tokens()
    seed_count, verified_count = check_player_names()
    code_count, kb_count, action_count, rules_hash = check_doctor_ssot(update_manifest=args.update_manifest)
    ver = check_packaging_and_version()

    mode = "UPDATED" if args.update_manifest else "VERIFIED"
    print(
        f"DUGOUT_SSOT_{mode}: v{ver} translations={tr_count} qss_tokens={token_count} "
        f"players={seed_count}/{verified_count} doctor={code_count}c/{kb_count}k/{action_count}a "
        f"hash={rules_hash[:12]}"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print(f"DUGOUT_SSOT_ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
