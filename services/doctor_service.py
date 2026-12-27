"""Evidence-based source diagnostics and safe recovery actions (Dugout Doctor).

Pure Python / Qt-optional so both CLI (diagnose_sources.py) and GUI
(ui/doctor_panel.py) share the exact same checks, policy allowlist, and
privacy guarantees (no absolute paths, usernames, or private search data).
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from config.paths import app_identity, is_frozen, resource_path
from services.bref_local_store import BREF_DATA_PAGE, BRefLocalStore
from services.bref_service import BaseballReferenceService
from services.provider_cache import SOURCES
from services.settings_service import clear_cache

_REQUIRED_DEPS = ("requests", "aiohttp", "pandas", "pybaseball", "lxml")
_STALE_SNAPSHOT_DAYS = 7


@dataclass(frozen=True, slots=True)
class DoctorFinding:
    code: str
    severity: str
    area: str
    title: str
    evidence: list[str]
    fixes: list[str]
    confidence: str
    knowledge_id: str
    action_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class DoctorReport:
    verdict: str
    created_at: str
    identity: str
    frozen: bool
    sqlite_ok: bool
    bref_breaker_open: bool
    bref_snapshot_present: bool
    bref_snapshot_file: str
    bref_snapshot_age_days: int | None
    source_counts: dict[str, int]
    missing_dependencies: list[str]
    findings: list[DoctorFinding]
    privacy: str = "No filesystem paths, usernames, search history, or file contents included."

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "created_at": self.created_at,
            "identity": self.identity,
            "frozen": self.frozen,
            "sqlite_ok": self.sqlite_ok,
            "bref_breaker_open": self.bref_breaker_open,
            "bref_snapshot_present": self.bref_snapshot_present,
            "bref_snapshot_file": self.bref_snapshot_file,
            "bref_snapshot_age_days": self.bref_snapshot_age_days,
            "source_counts": dict(self.source_counts),
            "missing_dependencies": list(self.missing_dependencies),
            "findings": [asdict(f) for f in self.findings],
            "privacy": self.privacy,
        }


@dataclass(frozen=True, slots=True)
class DoctorActionResult:
    action_id: str
    ok: bool
    verified: bool
    message: str
    details: dict[str, Any] = field(default_factory=dict)


def _load_doctor_json(name: str) -> dict[str, Any]:
    path = resource_path("config", "doctor", name)
    return json.loads(path.read_text(encoding="utf-8"))


def load_authority() -> dict[str, Any]:
    return _load_doctor_json("authority.json")


def load_knowledge_by_code() -> dict[str, dict[str, Any]]:
    doc = _load_doctor_json("knowledge.json")
    mapping: dict[str, dict[str, Any]] = {}
    for entry in doc.get("entries", []):
        for code in entry.get("codes", []):
            mapping[code] = entry
    return mapping


def load_codes_by_id() -> dict[str, dict[str, Any]]:
    doc = _load_doctor_json("codes.json")
    return {entry["code"]: entry for entry in doc.get("entries", [])}


def _check_sqlite(db) -> tuple[bool, str, dict[str, int]]:
    try:
        with db.connection() as conn:
            check_row = conn.execute("PRAGMA quick_check").fetchone()
            check_text = str(check_row[0]) if check_row else "unknown"
            ok = check_text.lower() == "ok"
            rows = conn.execute(
                "SELECT source, COUNT(*) AS cnt FROM player_stats GROUP BY source"
            ).fetchall()
            counts = {str(r["source"]): int(r["cnt"]) for r in rows}
            return ok, check_text, counts
    except (sqlite3.Error, OSError) as exc:
        return False, type(exc).__name__, {}


def _snapshot_age_days(imported_at: str | None, now: datetime) -> int | None:
    if not imported_at:
        return None
    try:
        stamp = datetime.fromisoformat(str(imported_at))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    delta = now - stamp.astimezone(UTC)
    return max(0, int(delta.total_seconds() // 86400))


def _check_dependencies() -> list[str]:
    missing: list[str] = []
    for pkg in _REQUIRED_DEPS:
        try:
            version(pkg)
        except PackageNotFoundError:
            missing.append(pkg)
    return missing


def _make_finding(
    code: str,
    evidence: list[str],
    codes_map: dict[str, dict[str, Any]],
    knowledge_map: dict[str, dict[str, Any]],
) -> DoctorFinding:
    code_row = codes_map[code]
    kb = knowledge_map[code]
    return DoctorFinding(
        code=code,
        severity=str(code_row["severity"]),
        area=str(kb["area"]),
        title=str(kb["title"]),
        evidence=evidence,
        fixes=list(kb["fixes"]),
        confidence=str(kb["confidence"]),
        knowledge_id=str(kb["id"]),
        action_ids=list(kb.get("action_ids", [])),
    )


def run_doctor(
    db,
    preferences: dict[str, Any] | None = None,
    bref_store: BRefLocalStore | None = None,
) -> DoctorReport:
    """Run bounded local probes and match observed findings to knowledge entries."""
    now = datetime.now(UTC)
    codes_map = load_codes_by_code = load_codes_by_id()
    knowledge_map = load_knowledge_by_code()
    findings: list[DoctorFinding] = []

    sqlite_ok, sqlite_status, source_counts = _check_sqlite(db)
    if not sqlite_ok:
        findings.append(
            _make_finding(
                "DA3001",
                [f"PRAGMA quick_check returned {sqlite_status}"],
                codes_map,
                knowledge_map,
            )
        )

    missing_deps = _check_dependencies()
    if missing_deps:
        findings.append(
            _make_finding(
                "DA4001",
                [f"Missing packages: {', '.join(missing_deps)}"],
                codes_map,
                knowledge_map,
            )
        )

    breaker_open = BaseballReferenceService._network_blocked()
    breaker_reason = BaseballReferenceService._network_reason()
    if breaker_open:
        ev = ["Baseball-Reference circuit breaker is active."]
        if breaker_reason:
            ev.append(f"Last status: {breaker_reason[:120]}")
        findings.append(_make_finding("DA1001", ev, codes_map, knowledge_map))

    store = bref_store or BRefLocalStore()
    has_bat = store.dataset_path(False).is_file()
    has_pitch = store.dataset_path(True).is_file()
    snapshot_present = has_bat or has_pitch
    meta = store.metadata() if snapshot_present else {}
    # Privacy: keep basename only, never full directory paths.
    raw_file = str(meta.get("last_source_file") or "")
    snapshot_file = Path(raw_file.replace("\\", "/")).name if raw_file else ""
    imported_at = str(meta.get("last_imported_at") or meta.get("imported_at") or "")
    age_days = _snapshot_age_days(imported_at, now) if snapshot_present else None

    if not snapshot_present:
        findings.append(
            _make_finding(
                "DA1002",
                ["Local B-Ref store has no batter or pitcher WAR snapshot."],
                codes_map,
                knowledge_map,
            )
        )
    elif age_days is not None and age_days > _STALE_SNAPSHOT_DAYS:
        findings.append(
            _make_finding(
                "DA1003",
                [f"Last imported snapshot ({snapshot_file or 'local WAR'}) is {age_days} days old."],
                codes_map,
                knowledge_map,
            )
        )

    if sum(source_counts.values()) == 0:
        findings.append(
            _make_finding(
                "DA2001",
                ["SQLite player_stats cache has 0 stored rows."],
                codes_map,
                knowledge_map,
            )
        )

    identity = app_identity()
    if identity != "prod":
        findings.append(
            _make_finding(
                "DA4002",
                [f"Active runtime identity is '{identity}' (isolated from standard profile)."],
                codes_map,
                knowledge_map,
            )
        )

    severities = {f.severity for f in findings}
    if "error" in severities:
        verdict = "action_needed"
    elif "warning" in severities:
        verdict = "attention"
    else:
        verdict = "healthy"

    return DoctorReport(
        verdict=verdict,
        created_at=now.isoformat(),
        identity=identity,
        frozen=is_frozen(),
        sqlite_ok=sqlite_ok,
        bref_breaker_open=breaker_open,
        bref_snapshot_present=snapshot_present,
        bref_snapshot_file=snapshot_file,
        bref_snapshot_age_days=age_days,
        source_counts=source_counts,
        missing_dependencies=missing_deps,
        findings=findings,
    )


def execute_doctor_action(
    action_id: str,
    db,
    *,
    source: str | None = None,
    bref_service: BaseballReferenceService | None = None,
    import_path: Path | str | None = None,
    bref_store: BRefLocalStore | None = None,
) -> DoctorActionResult:
    """Execute an authority-listed local recovery action and verify its outcome."""
    authority = load_authority()
    allowed = {row["id"]: row for row in authority.get("actions", [])}
    if action_id not in allowed:
        raise ValueError(f"Unknown or disallowed doctor action: {action_id}")

    if action_id == "bref.resetBreaker":
        BaseballReferenceService.reset_network_breaker()
        with BaseballReferenceService._daily_cache_lock:
            BaseballReferenceService._daily_cache.clear()
        if bref_service is not None:
            bref_service._daily_source.clear()
        verified = not BaseballReferenceService._network_blocked()
        return DoctorActionResult(
            action_id=action_id,
            ok=verified,
            verified=verified,
            message="Baseball-Reference circuit breaker reset.",
        )

    if action_id == "bref.openDownloadPage":
        return DoctorActionResult(
            action_id=action_id,
            ok=True,
            verified=False,
            message="Open official Baseball-Reference data page in browser.",
            details={"url": BREF_DATA_PAGE},
        )

    if action_id == "bref.importLocalFile":
        if import_path is None:
            raise ValueError("import_path is required for bref.importLocalFile")
        store = bref_store or (bref_service.local_store if bref_service is not None else BRefLocalStore())
        imported = store.import_path(Path(import_path))
        deleted = clear_cache(db, "Baseball-Reference")
        if bref_service is not None:
            bref_service._daily_source.clear()
        verified = store.dataset_path(False).is_file() or store.dataset_path(True).is_file()
        return DoctorActionResult(
            action_id=action_id,
            ok=verified,
            verified=verified,
            message="Imported local B-Ref snapshot and refreshed B-Ref cache.",
            details={"source_file": imported.source_file, "cleared_rows": deleted},
        )

    if action_id == "cache.clearSource":
        if source not in SOURCES:
            raise ValueError(f"Unknown source: {source}")
        deleted = clear_cache(db, source)
        if source == "Baseball-Reference" and bref_service is not None:
            bref_service._daily_source.clear()
        return DoctorActionResult(
            action_id=action_id,
            ok=True,
            verified=True,
            message=f"Cleared {source} cache.",
            details={"source": source, "cleared_rows": deleted},
        )

    if action_id == "cache.clearAll":
        deleted = clear_cache(db, None)
        if bref_service is not None:
            bref_service._daily_source.clear()
        return DoctorActionResult(
            action_id=action_id,
            ok=True,
            verified=True,
            message="Cleared all disposable provider caches.",
            details={"cleared_rows": deleted},
        )

    if action_id == "db.checkIntegrity":
        ok, status_text, _ = _check_sqlite(db)
        return DoctorActionResult(
            action_id=action_id,
            ok=ok,
            verified=ok,
            message="Database integrity check passed." if ok else f"Database check failed: {status_text}",
            details={"quick_check": status_text},
        )

    raise ValueError(f"Unhandled doctor action: {action_id}")
