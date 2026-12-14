#requires -Version 5.1
<#
.SYNOPSIS
    校验并解压 NotebookLM Fleet Desktop v1.1.0 便携版。默认不启动、不覆盖旧目录。
.EXAMPLE
    .\install_portable.ps1 -Launch
.EXAMPLE
    .\install_portable.ps1 -Archive 'D:\downloads\NotebookLM-Fleet-v1.1.0-portable-win64.zip' -Destination 'D:\tools\Fleet-1.1.0'
#>
[CmdletBinding()]
param(
    [string]$Destination = 'D:\vibecoding\NotebookLM-Fleet\portable\v1.1.0',
    [string]$Archive,
    [switch]$Launch
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Version = '1.1.0'
$Repository = 'wangsiyi7/NotebookLM-Fleet-Desktop'
$ArchiveName = "NotebookLM-Fleet-v$Version-portable-win64.zip"
$ExpectedZip = '31519ff9bdc356ca0c837e7ca86e97bd29fb29f3ef504dbd6201f9d91c026b67'
$ExpectedExe = '968fff89af50b49db4b1e7b27cacced8f75b518161afe4b859a867387dd06820'
$FolderName = "NotebookLM-Fleet-v$Version-win64"

function Resolve-FleetLocalPath([string]$Path) {
    if ($Path -notmatch '^D:[\\/]') { throw "请指定 D 盘绝对路径 $Path" }
    $Full = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    if ($Full -notmatch '^D:\\.' -or $Full.Substring(2).Contains(':') -or $Full.Contains('"')) {
        throw "无效目录 $Path"
    }
    $Cursor = $Full
    while ($Cursor) {
        if (Test-Path -LiteralPath $Cursor) {
            $Item = Get-Item -LiteralPath $Cursor -Force
            if (($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "请使用常规目录，避免经过链接 $Cursor"
            }
        }
        $Cursor = Split-Path -Path $Cursor -Parent
    }
    return $Full
}

function Confirm-FleetHash([string]$Path, [string]$Expected) {
    if (!(Test-Path -LiteralPath $Path -PathType Leaf)) { throw "缺少文件 $Path" }
    $Digest = [Security.Cryptography.SHA256]::Create()
    try {
        $Stream = [IO.File]::OpenRead($Path)
        try {
            $Actual = [BitConverter]::ToString($Digest.ComputeHash($Stream)).Replace('-', '')
        } finally {
            $Stream.Dispose()
        }
    } finally {
        $Digest.Dispose()
    }
    if ($Actual -ne $Expected) { throw "SHA-256 校验失败，已停止安装 $Path" }
}

if (![Environment]::Is64BitOperatingSystem -or $env:OS -ne 'Windows_NT') {
    throw '请在 64 位 Windows 上运行。'
}
$Target = Resolve-FleetLocalPath $Destination
if (Test-Path -LiteralPath $Target) {
    throw "已存在，未作更改。请直接使用原目录，或指定新的 -Destination 路径 $Target"
}
if ($Archive) {
    $Package = Resolve-FleetLocalPath $Archive
    Confirm-FleetHash $Package $ExpectedZip
}
$Parent = Resolve-FleetLocalPath (Split-Path -Path $Target -Parent)
$Stage = Resolve-FleetLocalPath (Join-Path $Parent ('.fleet-' + [Guid]::NewGuid().ToString('N').Substring(0,12)))
if (Test-Path -LiteralPath $Stage) { throw '临时目录已存在，请重试。' }
[IO.Directory]::CreateDirectory($Stage) | Out-Null
$OldTemp = $env:TEMP
$OldTmp = $env:TMP
$OldTls = [Net.ServicePointManager]::SecurityProtocol
try {
    $env:TEMP = $Stage
    $env:TMP = $Stage
    if (!$Archive) {
        $Package = Resolve-FleetLocalPath (Join-Path $Stage $ArchiveName)
        [Net.ServicePointManager]::SecurityProtocol = $OldTls -bor [Net.SecurityProtocolType]::Tls12
        $Uri = "https://github.com/$Repository/releases/download/v$Version/$ArchiveName"
        Write-Output "从 GitHub Release 下载 $ArchiveName"
        try {
            Invoke-WebRequest -UseBasicParsing -Uri $Uri -OutFile $Package -TimeoutSec 900
        } catch {
            Write-Output '直连下载失败，尝试 GitHub 官方 Release API。'
            $Api = "https://api.github.com/repos/$Repository/releases"
            $Release = Invoke-RestMethod -UseBasicParsing -Uri "$Api/tags/v$Version" -TimeoutSec 60
            $Assets = @($Release.assets | Where-Object { $_.name -ceq $ArchiveName -and $_.state -eq 'uploaded' })
            if ($Release.tag_name -cne "v$Version" -or $Release.draft -or $Release.prerelease -or
                $Assets.Count -ne 1 -or ([string]$Assets[0].id) -notmatch '^[0-9]+$') {
                throw '未找到对应版本的 GitHub 发布附件，请手动下载后指定 -Archive。'
            }
            $AssetUri = "$Api/assets/$($Assets[0].id)"
            Invoke-WebRequest -UseBasicParsing -Uri $AssetUri -Headers @{Accept = 'application/octet-stream'} -OutFile $Package -TimeoutSec 900
        }
        Confirm-FleetHash $Package $ExpectedZip
    }
    Write-Output '便携包 SHA-256 校验通过。'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $Unpacked = Resolve-FleetLocalPath (Join-Path $Stage $FolderName)
    $Zip = [IO.Compression.ZipFile]::OpenRead($Package)
    try {
        foreach ($Entry in $Zip.Entries) {
            $Member = $Entry.FullName.Replace('/','\')
            $Absolute = [IO.Path]::GetFullPath([IO.Path]::Combine($Stage, $Member))
            if ([IO.Path]::IsPathRooted($Member) -or $Member.Contains(':') -or
                !$Absolute.StartsWith($Unpacked + '\', [StringComparison]::OrdinalIgnoreCase)) {
                throw '压缩包内包含无效路径。'
            }
        }
    } finally {
        $Zip.Dispose()
    }
    [IO.Compression.ZipFile]::ExtractToDirectory($Package, $Stage)
    $Exe = Resolve-FleetLocalPath (Join-Path $Unpacked 'NotebookLM-Fleet.exe')
    Confirm-FleetHash $Exe $ExpectedExe
    foreach ($Asset in @('portable.flag','_internal\browser_extension\manifest.json','_internal\web\index.html')) {
        if (!(Test-Path -LiteralPath (Resolve-FleetLocalPath (Join-Path $Unpacked $Asset)) -PathType Leaf)) {
            throw "解压后缺少 $Asset"
        }
    }
    $Target = Resolve-FleetLocalPath $Target
    $Unpacked = Resolve-FleetLocalPath $Unpacked
    if ((Split-Path -Path $Unpacked -Parent) -ne $Stage -or (Test-Path -LiteralPath $Target)) {
        throw '安装目标已变化，请检查后重试。'
    }
    [IO.Directory]::Move($Unpacked, $Target)
    Write-Output "已安装至 $Target"
} finally {
    [Net.ServicePointManager]::SecurityProtocol = $OldTls
    $env:TEMP = $OldTemp
    $env:TMP = $OldTmp
    if (!$Archive -and $Package -and (Split-Path -Path $Package -Parent) -eq $Stage -and
        (Test-Path -LiteralPath $Package -PathType Leaf)) {
        Remove-Item -LiteralPath (Resolve-FleetLocalPath $Package) -Force
    }
    if ([IO.Directory]::Exists($Stage) -and [IO.Directory]::GetFileSystemEntries($Stage).Length -eq 0) {
        [IO.Directory]::Delete((Resolve-FleetLocalPath $Stage), $false)
    }
}
if ($Launch) {
    $Installed = Resolve-FleetLocalPath (Join-Path $Target 'NotebookLM-Fleet.exe')
    Confirm-FleetHash $Installed $ExpectedExe
    Start-Process -FilePath $Installed -ArgumentList '--setup-browser' -WorkingDirectory $Target
}
