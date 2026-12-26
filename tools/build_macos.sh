#!/usr/bin/env bash
# Reproducible macOS .app + .dmg build & signing pipeline for Dugout Atlas.
# Modeled on Doppel's signing & identity isolation workflow (supports ad-hoc, self-signed, or Developer ID).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IDENTITY="${DUGOUT_ATLAS_IDENTITY:-prod}"
SIGN_IDENTITY="${DUGOUT_SIGN_IDENTITY:--}"
SIGN_TEAM="${DUGOUT_SIGN_TEAM:-}"
SKIP_SMOKE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --identity)
      IDENTITY="$2"
      shift 2
      ;;
    --sign-identity)
      SIGN_IDENTITY="$2"
      shift 2
      ;;
    --skip-smoke)
      SKIP_SMOKE=1
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "build_macos.sh must run on macOS (Darwin)." >&2
  exit 1
fi

export DUGOUT_ATLAS_IDENTITY="$IDENTITY"
PYTHON_BIN="${PYTHON_BIN:-$ROOT/.venv/bin/python}"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="python3"
fi

echo "[1/6] Verifying SSOT integrity..."
"$PYTHON_BIN" "$ROOT/tools/verify_ssot.py" --verify

VERSION="$("$PYTHON_BIN" -c "import tomllib, pathlib; print(tomllib.loads(pathlib.Path('$ROOT/pyproject.toml').read_text('utf-8'))['project']['version'])")"
ARCH="$(uname -m)"
APP_NAME="DugoutAtlas.app"
DMG_SUFFIX=""
if [[ "$IDENTITY" == "dev" || "$IDENTITY" == "clone" ]]; then
  APP_NAME="DugoutAtlasDev.app"
  DMG_SUFFIX="-dev"
fi

echo "[2/6] Collecting third-party license notices..."
"$PYTHON_BIN" "$ROOT/tools/installer/collect_licenses.py"

DIST_DIR="$ROOT/dist/macos-v${VERSION}${DMG_SUFFIX}"
WORK_DIR="$ROOT/build/pyinstaller-macos${DMG_SUFFIX}"
RELEASE_DIR="$ROOT/release"
mkdir -p "$DIST_DIR" "$WORK_DIR" "$RELEASE_DIR"

echo "[3/6] Building macOS .app via PyInstaller ($IDENTITY)..."
"$PYTHON_BIN" -m PyInstaller \
  --noconfirm \
  --clean \
  --distpath "$DIST_DIR" \
  --workpath "$WORK_DIR" \
  "$ROOT/tools/pyinstaller/DugoutAtlas.macos.spec"

APP_PATH="$DIST_DIR/$APP_NAME"
if [[ ! -d "$APP_PATH" ]]; then
  echo "Expected app bundle missing: $APP_PATH" >&2
  exit 1
fi

echo "[4/6] Signing bundle ($SIGN_IDENTITY)..."
if [[ "$SIGN_IDENTITY" == "-" ]]; then
  codesign --force --deep --sign - "$APP_PATH"
elif [[ -z "$SIGN_TEAM" ]]; then
  # Self-signed local certificate without Apple Team ID (Hardened Runtime, library validation disabled for bundled Qt/Python).
  ENTITLEMENTS_TMP="$(mktemp "${TMPDIR:-/tmp}/dugout-entitlements.XXXXXX.plist")"
  cat > "$ENTITLEMENTS_TMP" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>com.apple.security.cs.disable-library-validation</key>
  <true/>
</dict>
</plist>
PLIST
  trap 'rm -f "$ENTITLEMENTS_TMP"' EXIT
  codesign --force --deep --options runtime --entitlements "$ENTITLEMENTS_TMP" --sign "$SIGN_IDENTITY" "$APP_PATH"
else
  codesign --force --deep --options runtime --timestamp --sign "$SIGN_IDENTITY" "$APP_PATH"
fi
codesign --verify --deep --strict "$APP_PATH"

if [[ "$SKIP_SMOKE" -eq 0 ]]; then
  echo "[5/6] Running offline isolated smoke test..."
  SMOKE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/dugout-smoke.XXXXXX")"
  QT_QPA_PLATFORM=offscreen "$APP_PATH/Contents/MacOS/DugoutAtlas" --self-test "$SMOKE_DIR/report.json"
  "$PYTHON_BIN" -c "import json, pathlib, sys; d=json.loads(pathlib.Path('$SMOKE_DIR/report.json').read_text('utf-8')); sys.exit(0 if d.get('ok') else 1)"
  rm -rf "$SMOKE_DIR"
else
  echo "[5/6] Skipping smoke test (--skip-smoke)."
fi

echo "[6/6] Packaging DMG and SHA-256 checksums..."
DMG_NAME="DugoutAtlas-v${VERSION}-macos-${ARCH}${DMG_SUFFIX}.dmg"
DMG_PATH="$RELEASE_DIR/$DMG_NAME"
rm -f "$DMG_PATH"
hdiutil create -volname "Dugout Atlas v${VERSION}" -srcfolder "$APP_PATH" -ov -format UDZO "$DMG_PATH"

(
  cd "$RELEASE_DIR"
  shasum -a 256 "$DMG_NAME" > "DugoutAtlas-v${VERSION}-macos-${ARCH}${DMG_SUFFIX}-SHA256SUMS.txt"
)
echo "MACOS_BUILD_OK: $DMG_PATH"
