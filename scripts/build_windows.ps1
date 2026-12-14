#requires -Version 5.1
# 每轮构建使用独立的 D 盘目录，不清理旧版程序、数据库或发布包。
[CmdletBinding()]
param(
    [ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version = "1.0.0",
    [string]$WorkRoot,
    [string]$ReleaseDirectory,
    [string]$InnoCompiler
)
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$BuildId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,8)

function Resolve-FleetBuildPath([string]$Path) {
    if ($Path -notmatch '^D:[\\/]') { throw "必须指定 D 盘绝对路径 $Path" }
    $Full = [IO.Path]::GetFullPath($Path)
    if ($Full -notmatch '^D:\\.' -or $Full.Contains('"') -or $Full.Substring(2).Contains(':')) {
        throw "拒绝写入此路径 $Full"
    }
    $Cursor = $Full
    while ($Cursor) {
        if (Test-Path -LiteralPath $Cursor) {
            $Entry = Get-Item -LiteralPath $Cursor -Force
            if (($Entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "请使用非链接目录 $Cursor"
            }
        }
        $Cursor = Split-Path -Path $Cursor -Parent
    }
    return $Full
}
function Get-FleetBuildDigest([string]$Path) {
    $CheckedPath = Resolve-FleetBuildPath $Path
    $Digest = [Security.Cryptography.SHA256]::Create()
    try {
        $Stream = [IO.File]::OpenRead($CheckedPath)
        try {
            return [BitConverter]::ToString($Digest.ComputeHash($Stream)).Replace('-', '')
        } finally {
            $Stream.Dispose()
        }
    } finally {
        $Digest.Dispose()
    }
}

function New-FleetBuildDirectory([string]$Path) {
    $Target = Resolve-FleetBuildPath $Path
    if (Test-Path -LiteralPath $Target) { throw "请使用新目录，现有文件将保留 $Target" }
    [IO.Directory]::CreateDirectory($Target) | Out-Null
    return $Target
}

$RepoRoot = Resolve-FleetBuildPath $RepoRoot
if (!$WorkRoot) { $WorkRoot = Join-Path $RepoRoot "build\work\v$Version-$BuildId" }
if (!$ReleaseDirectory) {
    $ReleaseDirectory = Join-Path $RepoRoot "dist\release\v$Version"
    if (Test-Path -LiteralPath $ReleaseDirectory) { $ReleaseDirectory += "-$BuildId" }
}
$Output = Resolve-FleetBuildPath $ReleaseDirectory
if (Test-Path -LiteralPath $Output) { throw "不能覆盖发布目录 $Output" }
$Work = New-FleetBuildDirectory $WorkRoot
$env:TEMP = New-FleetBuildDirectory (Join-Path $Work 'tmp')
$env:TMP = $env:TEMP
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYINSTALLER_CONFIG_DIR = New-FleetBuildDirectory (Join-Path $Work 'pyinstaller')
$env:PLAYWRIGHT_BROWSERS_PATH = New-FleetBuildDirectory (Join-Path $Work 'browsers')
$env:NOTEBOOKLM_HOME = New-FleetBuildDirectory (Join-Path $Work 'nlm')
$env:FLEET_DATA_DIR = New-FleetBuildDirectory (Join-Path $Work 'data')
$env:FLEET_DB_PATH = Resolve-FleetBuildPath (Join-Path $env:FLEET_DATA_DIR 'fleet.db')
$env:FLEET_DISABLE_WORKERS = '1'
$env:PYTHONPATH = $RepoRoot
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $Python -PathType Leaf)) { throw "未找到项目虚拟环境 $Python" }
if (!$InnoCompiler) {
    $Compiler = Get-Command 'ISCC.exe' -ErrorAction SilentlyContinue
    if ($Compiler) { $InnoCompiler = $Compiler.Source }
    else {
        foreach ($Folder in @([Environment]::GetFolderPath('ProgramFilesX86'),$env:ProgramFiles,(Join-Path $env:LOCALAPPDATA 'Programs'))) {
            if (!$Folder) { continue }
            $Candidate = Join-Path $Folder 'Inno Setup 6\ISCC.exe'
            if (Test-Path -LiteralPath $Candidate -PathType Leaf) { $InnoCompiler = $Candidate; break }
        }
    }
}
if (!$InnoCompiler -or !(Test-Path -LiteralPath $InnoCompiler -PathType Leaf)) {
    throw '未找到 Inno Setup 6 编译器，请通过 -InnoCompiler 指定 ISCC.exe'
}

Push-Location -LiteralPath $RepoRoot
try {
    Write-Output "构建目录 $Work"
    Write-Output "发布目录 $Output"
    Write-Output '[1/5] 检查版本、解释器、图标和扩展权限'
    & $Python 'build\package_release.py' check --version $Version
    if ($LASTEXITCODE) { throw '发布前检查未通过' }

    $Obj = Resolve-FleetBuildPath (Join-Path $Work 'obj')
    $Dist = Resolve-FleetBuildPath (Join-Path $Work 'bundle')
    Write-Output '[2/5] 构建 Windows x64 桌面程序'
    & $Python -m PyInstaller --noconfirm --workpath $Obj --distpath $Dist 'build\notebooklm_fleet.spec'
    if ($LASTEXITCODE) { throw 'PyInstaller 构建失败' }
    $Payload = Resolve-FleetBuildPath (Join-Path $Dist 'NotebookLM-Fleet')
    $Exe = Get-Item -LiteralPath (Join-Path $Payload 'NotebookLM-Fleet.exe')
    if ($Exe.VersionInfo.ProductVersion -ne $Version) { throw '程序资源版本不匹配' }

    $Stage = New-FleetBuildDirectory (Join-Path $Work 'artifacts')
    Write-Output '[3/5] 核对内嵌资源并生成便携 ZIP'
    & $Python 'build\package_release.py' portable --version $Version --payload $Payload --output $Stage
    if ($LASTEXITCODE) { throw '便携包生成失败' }

    Write-Output '[4/5] 生成简体中文安装程序'
    & $InnoCompiler '/Q' "/DMyAppVersion=$Version" "/DPayloadDir=$Payload" "/DReleaseDir=$Stage" (Join-Path $RepoRoot 'build\installer.iss')
    if ($LASTEXITCODE) { throw '安装包编译失败' }

    Write-Output '[5/5] 校验文件并生成 SHA256SUMS.txt'
    & $Python 'build\package_release.py' verify --version $Version --payload $Payload --output $Stage
    if ($LASTEXITCODE) { throw '发布校验未通过' }
    $Release = New-FleetBuildDirectory $Output
    foreach ($Name in @("NotebookLM-Fleet-v$Version-Setup-win64.exe", "NotebookLM-Fleet-v$Version-portable-win64.zip", 'SHA256SUMS.txt')) {
        $From = Resolve-FleetBuildPath (Join-Path $Stage $Name)
        $To = Resolve-FleetBuildPath (Join-Path $Release $Name)
        [IO.File]::Copy($From, $To, $false)
        if ((Get-FleetBuildDigest $From) -ne (Get-FleetBuildDigest $To)) {
            throw "复制校验未通过 $Name"
        }
    }
    Get-ChildItem -LiteralPath $Release | Select-Object Name, Length, FullName | Format-Table -AutoSize
} finally {
    Pop-Location
}
