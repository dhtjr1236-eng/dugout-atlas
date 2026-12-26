@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo Virtual environment is missing. Run install.bat first.
    pause
    exit /b 1
)
call .venv\Scripts\activate.bat
if errorlevel 1 goto :error
python -m compileall -q main.py diagnose_sources.py cache\__init__.py cache\file_cache.py cache\json_cache.py charts config controllers database models services ui workers tests tools\installer tools\verify_ssot.py
if errorlevel 1 goto :error
python tools\verify_ssot.py --verify
if errorlevel 1 goto :error
python -m pytest -q
if errorlevel 1 goto :error
echo Verification passed.
pause
exit /b 0
:error
echo Verification failed.
pause
exit /b 1
