# Windows 빌드와 설치 검사

저장소 루트에서 Python 3.13 x64와 Inno Setup 6.7.3을 사용합니다. 검사용 환경과 배포용 환경을 분리하세요. 새 체크아웃에서 실행합니다.

```powershell
py -3.13 -m venv .qa
.\.qa\Scripts\python.exe -m pip install -r requirements-test.txt -c constraints-release.txt
.\.qa\Scripts\python.exe -m pytest
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-build.txt -c constraints-release.txt
.\.venv\Scripts\python.exe -m pip check
.\tools\build_setup.ps1 -Iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
```

PyInstaller가 `dist/v2.1/DugoutAtlas`에 프로그램과 런타임을 생성합니다. Inno Setup이 이 폴더를 패키징합니다. `release/`의 설치 파일과 소스 ZIP을 SHA-256 목록과 대조하고 ZIP의 `SOURCE-MANIFEST.json`을 확인하세요. 빌드 도구와 라이브러리의 고지는 `_internal/licenses`에 포함됩니다.

기존 설치본이 없는 일회용 Windows 환경에서만 `.\tools\test_installer.ps1`을 실행합니다. 한글과 공백이 있는 경로에 설치한 후 독립 실행, 같은 버전 재설치, 제거와 검사 데이터 보존을 확인합니다. 이전 버전에서의 업그레이드는 별도로 검증하세요. `--self-test`는 외부 데이터 제공처를 호출하지 않습니다.

공개 전에는 배포 권한, 제공처 약관, 설치 파일 서명 상태와 [빌드 기록](https://github.com/dhtjr1236-eng/dugout-atlas/actions/workflows/windows-release.yml)을 확인하세요. 작업 브랜치 빌드는 릴리스를 게시하지 않습니다.
