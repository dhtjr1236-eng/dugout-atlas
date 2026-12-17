@echo off
setlocal
cd /d "%~dp0"

echo [Dugout Atlas] Creating Python virtual environment...
py -3.13 -m venv .venv 2>nul
if errorlevel 1 (
    echo Python 3.13 launcher not found. Trying default python...
    python -m venv .venv
)
if errorlevel 1 (
    echo Failed to create virtual environment. Install Python 3.13+ from python.org.
    pause
    exit /b 1
)

call .venv\Scripts\activate.bat
if errorlevel 1 goto :error
python -m pip install --upgrade pip -c constraints-release.txt
if errorlevel 1 goto :error

python -m pip install -r requirements-test.txt -c constraints-release.txt
if errorlevel 1 goto :error

python -m compileall -q main.py diagnose_sources.py cache\__init__.py cache\file_cache.py cache\json_cache.py charts config controllers database models services ui workers tests tools\installer
if errorlevel 1 goto :error

python -m pytest -q
if errorlevel 1 goto :error

echo.
echo Installation and verification completed successfully.
echo Run run.bat to start Dugout Atlas.
pause
exit /b 0

:error
echo.
echo Installation or verification failed. Review the error above.
echo App runtime logs, if available: logs\dugout_atlas.log under your configured data folder.
pause
exit /b 1
