#requires -Version 5.1
<#
.SYNOPSIS
  用 uv.lock 在项目 .venv 同步桌面、构建、测试和两个固定提交的生态依赖。
#>
[CmdletBinding()]
param([string]$Python)

$ErrorActionPreference = 'Stop'
$Root = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
if ($Root -notmatch '^D:\\.') { throw '请从 D 盘的源码目录执行。' }
$Uv = (Get-Command uv -CommandType Application -ErrorAction Stop).Source
function Test-FleetSyncDirectory([string]$Path) {
    $Full = [IO.Path]::GetFullPath($Path)
    if (!$Full.StartsWith($Root + '\', [StringComparison]::OrdinalIgnoreCase)) { throw "目录超出源码范围 $Full" }
    $Cursor = $Full
    while ($Cursor) {
        if ((Test-Path -LiteralPath $Cursor) -and
            ((Get-Item -LiteralPath $Cursor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "请使用常规目录 $Cursor"
        }
        $Cursor = Split-Path -Path $Cursor -Parent
    }
    return $Full
}

$Locations = @{
    TEMP = 'build\work\sync\tmp'
    TMP = 'build\work\sync\tmp'
    UV_PROJECT_ENVIRONMENT = '.venv'
    UV_CACHE_DIR = 'build\work\sync\uv'
    UV_PYTHON_INSTALL_DIR = 'build\work\sync\python'
    PIP_CACHE_DIR = 'build\work\sync\pip'
}
$Before = @{}
Push-Location -LiteralPath $Root
try {
    foreach ($Key in $Locations.Keys) {
        $Folder = Test-FleetSyncDirectory (Join-Path $Root $Locations[$Key])
        $Before[$Key] = [Environment]::GetEnvironmentVariable($Key, 'Process')
        [Environment]::SetEnvironmentVariable($Key, $Folder, 'Process')
    }
    [IO.Directory]::CreateDirectory($env:TEMP) | Out-Null
    $Options = @('sync', '--frozen', '--extra', 'desktop', '--extra', 'ecosystem', '--group', 'dev', '--group', 'build')
    if ($Python) { $Options += @('--python', $Python) }
    & $Uv @Options
    if ($LASTEXITCODE) { throw 'uv 同步失败，请核对 GitHub、PyPI 的网络连接与 Python 版本。' }
    Write-Output '已按 uv.lock 同步项目环境。'
} finally {
    foreach ($Key in $Before.Keys) {
        [Environment]::SetEnvironmentVariable($Key, $Before[$Key], 'Process')
    }
    Pop-Location
}
