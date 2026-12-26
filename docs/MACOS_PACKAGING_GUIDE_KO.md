# Dugout Atlas macOS 패키징·서명 및 개발 격리 안내

이 문서는 macOS(Apple Silicon / Intel, macOS 14 이상)에서 Dugout Atlas를 `.app` 및 `.dmg`로 빌드·서명·검증하는 절차와 `prod`/`dev` 이중 아이덴티티 격리 규칙을 설명합니다.

## 1. 이중 아이덴티티 격리 (`prod` vs `dev`)

개발·테스트 빌드와 실사용 설치판의 DB·캐시·설정이 섞이지 않도록 `DUGOUT_ATLAS_IDENTITY` 환경 변수로 프로필을 완전히 분리합니다.

| 항목 | 표준 (`prod`, 기본값) | 개발 격리 (`DUGOUT_ATLAS_IDENTITY=dev`) |
| --- | --- | --- |
| Windows 실행 스크립트 | `run.bat` | `run_dev.bat` |
| macOS 번들 이름 / ID | `DugoutAtlas.app` / `com.dhtjr1236.dugoutatlas` | `DugoutAtlasDev.app` / `com.dhtjr1236.dugoutatlas.dev` |
| 사용자 데이터 폴더 (frozen) | `~/Library/Application Support/Dugout Atlas` (Win: `%LOCALAPPDATA%\Dugout Atlas`) | `~/Library/Application Support/Dugout Atlas Dev` (Win: `%LOCALAPPDATA%\Dugout Atlas Dev`) |
| 소스 실행 데이터 폴더 | 프로젝트 루트 (`data/`, `cache/`, `logs/`) | 프로젝트 루트 `.dev_runtime/` |
| `QSettings` 저장소 | `('Dugout Atlas', 'Dugout Atlas')` | `('Dugout Atlas', 'Dugout Atlas Dev')` |

## 2. 사전 준비 (macOS)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -c constraints-release.txt
pip install -r requirements-build.txt
```

## 3. 빌드·서명·DMG 패키징

`tools/build_macos.sh`는 빌드 전에 `tools/verify_ssot.py --verify`로 번역·테마·선수명·Dugout Doctor 정책의 무결성을 검증한 뒤 PyInstaller `.app` 번들 생성, 코드 서명, `codesign --verify --deep --strict`, 오프라인 `--self-test` 스모크 검증, `.dmg` 및 SHA-256 체크섬 생성까지 일괄 수행합니다.

### 임시(ad-hoc) 서명 테스트 빌드 (dev 프로필)

```bash
bash tools/build_macos.sh --identity dev
```

### 자체 서명 인증서 빌드 (Team ID 없음)

자체 서명 인증서를 지정하고 `DUGOUT_SIGN_TEAM`을 비워 두면 Hardened Runtime과 함께 번들된 Qt/Python 라이브러리를 불러올 수 있도록 `disable-library-validation` 권한으로 서명합니다. 처음 열 때 시스템 설정 > 개인정보 보호 및 보안에서 한 번 허용해야 합니다.

```bash
export DUGOUT_SIGN_IDENTITY="Your Self-Signed Certificate"
unset DUGOUT_SIGN_TEAM
bash tools/build_macos.sh --identity prod
```

### Apple Developer ID 정식 서명 빌드

```bash
export DUGOUT_SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)"
export DUGOUT_SIGN_TEAM="TEAMID"
bash tools/build_macos.sh --identity prod
```

## 4. 산출물 확인

- 앱 번들: `dist/macos-v2.2/DugoutAtlas.app` (dev: `dist/macos-v2.2-dev/DugoutAtlasDev.app`)
- 디스크 이미지: `release/DugoutAtlas-v2.2-macos-<arch>.dmg`
- 체크섬: `release/DugoutAtlas-v2.2-macos-<arch>-SHA256SUMS.txt`
