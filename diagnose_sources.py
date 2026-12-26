from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from config.settings import DATA_DIR, SCHEMA_PATH
from database.sqlite_manager import SQLiteManager
from services.bref_service import BaseballReferenceService
from services.bref_local_store import BRefLocalStore


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Test Baseball-Reference source/import status without the app cache."
    )
    parser.add_argument("--player-id", type=int, default=592450, help="MLBAM player id")
    parser.add_argument("--season", type=int, default=2026, help="Season")
    parser.add_argument("--name", default="Aaron Judge", help="Player full name")
    parser.add_argument(
        "--pitcher",
        action="store_true",
        help="Treat the player as a pitcher (default: batter)",
    )
    parser.add_argument(
        "--import-file",
        type=Path,
        default=None,
        help="Optional official B-Ref WAR ZIP/TXT/CSV to import before testing.",
    )
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Run Dugout Doctor evidence-based diagnostics across DB, B-Ref, cache, and runtime.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output when used with --doctor.",
    )
    return parser.parse_args()


def _run_doctor_cli(as_json: bool) -> int:
    from config.settings import DB_PATH
    from services.doctor_service import run_doctor

    db = SQLiteManager(DB_PATH, SCHEMA_PATH)
    report = run_doctor(db)
    if as_json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"=== Dugout Doctor ({report.verdict.upper()}) ===")
        print(f"Identity: {report.identity} | Frozen: {report.frozen} | SQLite OK: {report.sqlite_ok}")
        print(f"B-Ref breaker open: {report.bref_breaker_open} | Local snapshot: {report.bref_snapshot_file or 'none'}")
        print(f"Cached rows: {sum(report.source_counts.values())} across {len(report.source_counts)} sources")
        for f in report.findings:
            print(f"  [{f.code}] ({f.severity}) {f.title}")
            for ev in f.evidence:
                print(f"      evidence: {ev}")
            if f.fixes:
                print(f"      fix: {f.fixes[0]}")
    return 0 if report.verdict != "action_needed" else 1


def main() -> int:
    args = parse_args()
    if args.doctor:
        return _run_doctor_cli(args.json)

    # Normal app import store: this makes the diagnostic reflect what the GUI
    # will actually see after an import.
    local_store = BRefLocalStore(DATA_DIR / "bref")
    if args.import_file is not None:
        imported = local_store.import_path(args.import_file)
        print("\n=== Imported B-Ref snapshot ===")
        print(json.dumps(imported.to_dict(), ensure_ascii=False, indent=2))

    with tempfile.TemporaryDirectory(prefix="mlb_gameday_diag_") as tmp:
        db = SQLiteManager(Path(tmp) / "diag.sqlite3", SCHEMA_PATH)
        service = BaseballReferenceService(db)
        service.local_store = local_store
        BaseballReferenceService._daily_cache.clear()
        BaseballReferenceService.reset_network_breaker()
        result = service.get_bwar(
            args.player_id,
            args.season,
            args.pitcher,
            args.name,
        )
        snapshot = service.local_snapshot_status()

    print("\n=== Baseball-Reference diagnostic ===")
    print(f"Player: {args.name} (MLBAM {args.player_id})")
    print(f"Season: {args.season}")
    print("Local snapshot:")
    print(json.dumps(snapshot, ensure_ascii=False, indent=2, default=str))
    print("Result:")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))

    status = result.get("_status")
    if status == "ok":
        print("\nRESULT: OK - Baseball-Reference values were loaded.")
        return 0
    if status == "partial":
        print("\nRESULT: PARTIAL - official B-Ref data loaded, but not every + metric is present.")
        return 2

    print("\nRESULT: UNAVAILABLE")
    print(
        "If HTTP 403 is shown, use a normal browser to open "
        "https://www.baseball-reference.com/data/, download the latest WAR archive, "
        "then import it with the app's 'B-Ref 파일 가져오기' button."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
