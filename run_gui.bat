@echo off
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" app.py
    exit /b 0
)

python -c "import requests, fastapi, uvicorn, webview" >nul 2>&1
if not errorlevel 1 (
    start "" pythonw app.py
    exit /b 0
)

echo [Xdnmb] First run: creating isolated venv and installing lightweight dependencies...
python -m venv .venv
if errorlevel 1 (
    echo [ERROR] Python 3 not found. Please install Python 3.9+ first.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies. Please check your network.
    pause
    exit /b 1
)

start "" ".venv\Scripts\pythonw.exe" app.py
exit /b 0
