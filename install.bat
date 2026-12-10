@echo off
setlocal
cd /d "%~dp0"

where uv >nul 2>nul
if errorlevel 1 (
    echo [AmbiSync] Installing uv package manager...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)

echo [AmbiSync] Setting up Python dependencies...
uv sync
if errorlevel 1 (
    echo [AmbiSync] Failed to sync environment.
    pause
    exit /b 1
)

echo [AmbiSync] Creating Desktop shortcut...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\create_desktop_shortcut.ps1"

echo.
echo [AmbiSync] Ready! Launch AmbiSync from your Desktop shortcut or double-click Launch_AmbiSync.vbs.
pause
