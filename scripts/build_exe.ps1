$ErrorActionPreference = "Stop"
$RepoDir = Split-Path -Parent $PSScriptRoot
Set-Location $RepoDir

$IcoOut = Join-Path $RepoDir "build\ambisync.ico"
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $IcoOut) | Out-Null
uv run python -c "from pathlib import Path; from ambisync.ui import ensure_app_icon; ensure_app_icon(Path(r'$IcoOut'))"

$CtkPath = uv run python -c "import customtkinter, pathlib; print(pathlib.Path(customtkinter.__file__).parent)"

uv run --with pyinstaller pyinstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onedir `
    --paths src `
    --name AmbiSync `
    --icon "$IcoOut" `
    --add-data "$CtkPath;customtkinter" `
    --hidden-import pystray._win32 `
    --hidden-import PIL._tkinter_finder `
    src/ambisync/__main__.py

$ZipPath = Join-Path $RepoDir "dist\AmbiSync-Windows-x64.zip"
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Compress-Archive -Path (Join-Path $RepoDir "dist\AmbiSync\*") -DestinationPath $ZipPath -CompressionLevel Optimal
Write-Output "Built release archive: $ZipPath"
