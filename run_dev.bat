@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo Virtual environment is missing. Run install.bat first.
    pause
    exit /b 1
)
set DUGOUT_ATLAS_IDENTITY=dev
call .venv\Scripts\activate.bat
python main.py %*
