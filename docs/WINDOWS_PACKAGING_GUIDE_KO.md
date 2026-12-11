# Dugout Atlas Windows 설치·패키징 안내

## 공개판 사용

[GitHub v1.95 릴리스](https://github.com/dhtjr1236-eng/dugout-atlas/releases/tag/v1.95)에는 세 파일이 있습니다.

| 파일 | 용도 |
| --- | --- |
| `DugoutAtlas-v1.95-Setup.exe` | Windows 10/11 x64용 설치판. 별도 Python 설치는 필요 없습니다. |
| `DugoutAtlas-v1.95-source.zip` | 소스 실행용. Python 3.12 이상에서 압축을 모두 풀고 `install.bat`, `run.bat` 순서로 실행합니다. |
| `DugoutAtlas-v1.95-SHA256SUMS.txt` | 위 두 파일의 SHA-256 검증용. PowerShell의 `Get-FileHash -Algorithm SHA256 <파일 경로>` 결과와 비교하세요. |

설치 프로그램의 기본 설치 위치는 `%LOCALAPPDATA%\Programs\Dugout Atlas`입니다. 설치된 프로그램 폴더와 사용자 데이터 폴더는 별도입니다.

## 설치판과 소스 실행의 저장 위치

| 항목 | 설치판 (frozen) | 소스 실행 |
| --- | --- | --- |
| 기본 데이터 루트 | `%LOCALAPPDATA%\Dugout Atlas` | 프로젝트 루트 |
| 사용자 지정 데이터 루트 | 사용하지 않음 | 설정에서 선택 가능. 데이터를 새 폴더에 복사하고 재시작 후 적용하며 원본을 보존합니다. |
| DB·다운로드 캐시·로그 | 데이터 루트의 `data/`, `cache/`, `logs/` | 동일한 상대 경로 |
| 설정 | 기존 Windows QSettings | 기존 Windows QSettings |

선수명 사용자 지정 파일(`config/player_names_override.json`)과 기본 내보내기 폴더(`exports/`)는 양쪽 모두 `%LOCALAPPDATA%\Dugout Atlas` 아래입니다. `LOCALAPPDATA`가 없거나 상대 경로면 사용자 홈의 `AppData/Local`을 사용합니다.

소스 폴더의 DB는 설치판으로 자동 이전되지 않습니다. 앱을 모두 종료한 뒤 원본·대상 폴더를 백업하고, DB와 함께 존재하는 `-wal`·`-shm` 파일도 보존하세요. 대상에 DB가 있으면 상태를 확인하지 않고 덮어쓰거나 두 파일을 합치지 마세요. 자세한 절차는 [설치판 데이터 이전 안내](https://github.com/dhtjr1236-eng/dugout-atlas/blob/v1.95/docs/WINDOWS_INSTALLER_BUILD_KO.md#데이터-위치와-기존-소스-실행-사용자)를 참고하세요.

## 개발자용 Windows 빌드

GitHub의 `v1.95` 태그에서 빌드하세요. Windows 빌드용 Python 3.12 가상환경에서 런타임 및 빌드 의존성을 설치한 후, Inno Setup 6.6 이상을 사용합니다. 저장소 루트에서 실행합니다.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints-release.txt
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
powershell -NoProfile -ExecutionPolicy Bypass -File tools/build_setup.ps1 -Iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
```

`build_setup.ps1`은 기본적으로 PyInstaller 빌드도 실행합니다. EXE와 런타임은 `dist/v1.95/DugoutAtlas/` 아래에 생성됩니다. 설치 없이 실행할 때는 EXE 한 개가 아니라 해당 폴더 전체가 필요합니다. 설치 EXE, 소스 ZIP, 체크섬은 `release/`에 생성됩니다.

`tools/pyinstaller/DugoutAtlas.spec`는 onedir 빌드의 리소스를 지정합니다. 앱은 소스 실행 시 프로젝트 루트에서, frozen 실행 시 PyInstaller 번들의 `sys._MEIPASS`에서 번역·QSS·seed·스키마를 읽습니다. 이 가이드도 빌드에 포함되지만, 일반 사용자 데이터 폴더는 포함되지 않습니다.

## 검증

[Windows 빌드 및 설치 검사 기록](https://github.com/dhtjr1236-eng/dugout-atlas/actions/workflows/windows-release.yml)

새 빌드는 실제 사용자 설치와 분리된 Windows 테스트 환경에서 검사하세요.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools/test_installer.ps1 -Installer (Resolve-Path "release/DugoutAtlas-v1.95-Setup.exe")
```
