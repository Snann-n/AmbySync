$ErrorActionPreference = "Stop"
$RepoDir = Split-Path -Parent $PSScriptRoot
$PythonW = Join-Path $RepoDir ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $PythonW)) {
    throw "Virtual environment not found at $PythonW. Run install.bat or 'uv sync' first."
}

$IcoPath = Join-Path $env:APPDATA "AmbiSync\ambisync.ico"
& (Join-Path $RepoDir ".venv\Scripts\python.exe") -c "from ambisync.ui import ensure_app_icon; ensure_app_icon()"

$Desktop = [Environment]::GetFolderPath("Desktop")
$LinkPath = Join-Path $Desktop "AmbiSync.lnk"
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($LinkPath)
$sc.TargetPath = $PythonW
$sc.Arguments = "-m ambisync"
$sc.WorkingDirectory = $RepoDir
$sc.Description = "Launch AmbiSync screen-to-RGB sync"
if (Test-Path $IcoPath) {
    $sc.IconLocation = "$IcoPath,0"
}
$sc.Save()
Write-Output "Desktop shortcut created: $LinkPath"
