#requires -Version 5.1
[CmdletBinding()]
param([switch]$NoBrowser,[ValidateRange(0,65535)][int]$Port=0)
$ErrorActionPreference = "Stop"
$Root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
function Get-FleetRuntimePath([string]$Path) {
    $name = [IO.Path]::GetFullPath($Path)
    if ($name -notmatch '^D:\\.+' -or $name.Substring(2).Contains(':')) { throw "仅支持 D 盘可写目录。$name" }
    for ($p = $name; $p; $p = Split-Path -Path $p -Parent) {
        if (Test-Path -LiteralPath $p) {
            $node = Get-Item -LiteralPath $p -Force
            if ($node.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "不允许目录链接。$p" }
        }
    }
    return $name
}
Set-Location -LiteralPath (Get-FleetRuntimePath $Root)
if (!$env:FLEET_DATA_DIR) { $env:FLEET_DATA_DIR = Join-Path $Root 'data' }
$data = Get-FleetRuntimePath $env:FLEET_DATA_DIR
if ($env:FLEET_DB_PATH) { $env:FLEET_DB_PATH=Get-FleetRuntimePath $env:FLEET_DB_PATH }
$env:NOTEBOOKLM_HOME = Get-FleetRuntimePath (Join-Path $data 'notebooklm')
$env:TEMP = Get-FleetRuntimePath (Join-Path $data 'tmp\web-launcher')
[IO.Directory]::CreateDirectory($env:TEMP) | Out-Null
$env:TMP = $env:TEMP
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = $Root
$env:FASTMCP_CHECK_FOR_UPDATES = 'off'
$env:FASTMCP_HOME = Get-FleetRuntimePath (Join-Path $data 'fastmcp')
$env:UV_CACHE_DIR = Get-FleetRuntimePath (Join-Path $Root '.runtime\uv-cache')
$env:UV_PYTHON_INSTALL_DIR = Get-FleetRuntimePath (Join-Path $Root '.runtime\python')
$python = Get-FleetRuntimePath (Join-Path $Root '.venv\Scripts\python.exe')
$launch = @('-B','desktop_launcher.py','--server-only','--knowledge')
if ($Port) { $launch += @('--port', "$Port") }
if ($NoBrowser) { $launch += '--no-browser' }
if (Test-Path -LiteralPath $python -PathType Leaf) {
    & $python @launch
} else {
    & uv run --frozen --extra ecosystem python @launch
}
exit $LASTEXITCODE
