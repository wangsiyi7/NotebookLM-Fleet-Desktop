<#
.SYNOPSIS
  Zero-touch watchdog for NotebookLM-Fleet: checks http://127.0.0.1:<Port>/api/health
  and silently launches uvicorn in the interactive WinSta0\Default session with
  persistent file logging (avoids pythonw.exe sys.stderr=None uvicorn isatty crash).
#>
param(
    [int]$Port = 8765
)

$ErrorActionPreference = "SilentlyContinue"
$HealthUrl = "http://127.0.0.1:$Port/api/health"

try {
    $resp = Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 3
    if ($resp -and $resp.status -eq "ok") {
        exit 0
    }
} catch {
    # Daemon not responding; proceed to launch cleanly.
}

$RepoRoot = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    exit 1
}

$LogDir = Join-Path $RepoRoot "data"
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}
$OutLog = Join-Path $LogDir "daemon_stdout.log"
$ErrLog = Join-Path $LogDir "daemon_stderr.log"

Start-Process -FilePath $PythonExe `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$Port", "--no-use-colors" `
    -WorkingDirectory $RepoRoot `
    -WindowStyle Hidden `
    -RedirectStandardOutput $OutLog `
    -RedirectStandardError $ErrLog

for ($i = 0; $i -lt 10; $i++) {
    Start-Sleep -Seconds 1
    try {
        $check = Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 3
        if ($check -and $check.status -eq "ok") {
            exit 0
        }
    } catch {}
}
exit 1
