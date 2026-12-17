# Development and release checks

Use a short, clean checkout on Windows with Python 3.13 x64. Keep the build and test environments separate. The release constraints capture the resolved Windows build packages. Platform tools, timestamps and compiler inputs can still change binary hashes.

```powershell
py -3.13 -m venv .qa
.\.qa\Scripts\python.exe -m pip install --upgrade pip -c constraints-release.txt
.\.qa\Scripts\python.exe -m pip install -r requirements-test.txt -c constraints-release.txt
.\.qa\Scripts\python.exe -m pip check
.\.qa\Scripts\python.exe -m pytest -o addopts= -q -ra
.\.qa\Scripts\python.exe main.py
```

[Test setup](../tests/conftest.py) redirects Qt preferences and application data to temporary storage. Qt runs offscreen by default in tests. Use `python -m pytest tests/test_data_integrity.py tests/test_pitch_analysis.py tests/test_bat_tracking_service.py` inside the activated QA environment for a focused run. Exercise conflicting IDs, duplicate season totals, zero denominators, partial responses, stale requests and shutdown before changing provider behavior.

For an offline application check, run `python main.py --self-test "$PWD\output\source\report.json"` inside that environment. Inspect the report and rendered widgets. This check uses controlled inputs. For a separate live check, use a permitted completed game and inspect a player’s ID, role, year, source status and sample. Record access failures separately. Keep the resulting caches and imports private.

## Build a candidate

Install Inno Setup 6.7.3 and use a fresh checkout of the candidate commit. Windows CI calls the same scripts.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip -c constraints-release.txt
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-build.txt -c constraints-release.txt
.\.venv\Scripts\python.exe -m pip check
.\tools\build_setup.ps1 -Iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
```

PyInstaller collects the application, resources and notices into a versioned directory. Inno Setup packages that directory. The source builder checks its allowlist against the commit and records the checked-out file hashes. Compare both release artifacts with the SHA256SUMS file. The source ZIP includes a source manifest and a build dependency inventory.

Use `.\tools\test_installer.ps1` on a disposable Windows account without an existing installation. It installs to a path containing Korean characters and spaces, starts the frozen self-test without Python on PATH, reinstalls the same version and checks that the isolated database and favorites survive reinstall and uninstall. The next Windows step supplies the published v1.95 installer via `-PreviousInstaller`. The script checks its SHA-256 before execution and runs the new app on the same isolated profile.

## Publication

[CI](../.github/workflows/ci.yml) checks Python, tests and security tools. [Windows release](../.github/workflows/windows-release.yml) builds on release branches or manual dispatch without publishing. A matching tag can prepare a draft. Review the exact commit, installer version, hashes, archived sources, [distribution rights](RIGHTS.md), release notes and upgrade evidence before making a release public. Never replace an existing published installer in place.
