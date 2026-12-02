@echo off
cd /d "%~dp0"

echo [Xdnmb] Checking PyInstaller...
python -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo [Xdnmb] Installing PyInstaller...
    python -m pip install pyinstaller
)

echo [Xdnmb] Building lightweight single-file Xdnmb.exe...
python -m PyInstaller --noconfirm --onefile --windowed --name "Xdnmb" ^
    --icon "assets\icon.ico" ^
    --add-data "web;web" ^
    --add-data "assets;assets" ^
    --exclude-module PyQt6 ^
    --exclude-module PyQt5 ^
    --exclude-module PySide6 ^
    --exclude-module qtpy ^
    --exclude-module numpy ^
    --exclude-module PIL ^
    --exclude-module pygame ^
    --exclude-module tkinter ^
    --exclude-module matplotlib ^
    --exclude-module pytest ^
    app.py

if errorlevel 1 (
    echo [ERROR] Build failed.
    pause
    exit /b 1
)

echo.
echo [DONE] Single-file executable generated: dist\Xdnmb.exe
pause
