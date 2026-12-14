<#
.SYNOPSIS
  Install or remove native Windows Scheduled Tasks for hands-free NotebookLM-Fleet residency:
    1) NotebookLM-Fleet-Daemon   (AtLogOn, interactive WinSta0\Default)
    2) NotebookLM-Fleet-Watchdog (Every 15 minutes indefinitely, auto-heals after crash/sleep)

.EXAMPLE
  .\scripts\install_autostart_task.ps1 -StartNow
  .\scripts\install_autostart_task.ps1 -Uninstall
#>
param(
    [int]$Port = 8765,
    [int]$WatchdogMinutes = 15,
    [switch]$Uninstall,
    [switch]$StartNow,
    [switch]$Desktop,
    [switch]$Status
)

$ErrorActionPreference = "Stop"
if ($Desktop) {
    # Independent of pre-existing daemon/watchdog jobs. Only this user's desktop task.
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    $TaskName = "NotebookLM-Fleet-Desktop"
    $Root = Split-Path -Parent $PSScriptRoot
    $Runner = Join-Path $Root ".venv\Scripts\pythonw.exe"
    $Entry = Join-Path $Root "desktop_launcher.py"
    $Command = ""
    if ((Test-Path -LiteralPath $Entry) -and (Test-Path -LiteralPath $Runner)) {
        $Command = '"' + $Entry + '"'
    } else {
        if ((Split-Path -Leaf $Root) -eq "_internal") { $Root = Split-Path -Parent $Root }
        $Runner = Join-Path $Root "NotebookLM-Fleet.exe"
    }
    $Service = New-Object -ComObject Schedule.Service
    $Service.Connect()
    $Folder = $Service.GetFolder('\')
    function Read-FleetDesktopRegistration {
        try { return $Folder.GetTask($TaskName) }
        catch [System.IO.FileNotFoundException] { return $null }
        catch { if ($_.Exception.HResult -eq -2147024894) {return $null}; throw }
    }
    $Existing = Read-FleetDesktopRegistration
    if (!$Status) {
        if ($Uninstall) {
            if ($null -ne $Existing) { $Folder.DeleteTask($TaskName, 0) }
        } else {
            if (!(Test-Path -LiteralPath $Runner -PathType Leaf)) { throw "Fleet executable missing" }
            $User = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
            $Definition = $Service.NewTask(0)
            $Definition.RegistrationInfo.Description = "NotebookLM Fleet - desktop sign-in"
            $Definition.Principal.UserId = $User
            $Definition.Principal.LogonType = 3
            $Definition.Principal.RunLevel = 0
            $Definition.Settings.DisallowStartIfOnBatteries = $false
            $Definition.Settings.StopIfGoingOnBatteries = $false
            $Definition.Settings.ExecutionTimeLimit = "PT0S"
            $Trigger = $Definition.Triggers.Create(9)
            $Trigger.UserId = $User
            $Action = $Definition.Actions.Create(0)
            $Action.Path = $Runner
            $Action.Arguments = $Command
            $Action.WorkingDirectory = $Root
            $Folder.RegisterTaskDefinition($TaskName, $Definition, 6, $User, $null, 3) | Out-Null
        }
    }
    $Current = Read-FleetDesktopRegistration
    $Enabled = ($null -ne $Current -and $Current.Enabled)
    if ($Enabled -and !$Status -and !$Uninstall) {
        if ($Current.Definition.Actions.Item(1).Path -ne $Runner) { throw "Readback mismatch" }
    }
    Write-Output (ConvertTo-Json -Compress -InputObject @{enabled=[bool]$Enabled})
    exit 0
}

$DaemonTask = "NotebookLM-Fleet-Daemon"
$WatchdogTask = "NotebookLM-Fleet-Watchdog"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PythonW = Join-Path $RepoRoot ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $PythonW)) {
    $PythonW = Join-Path $RepoRoot ".venv\Scripts\python.exe"
}
if (-not (Test-Path $PythonW)) {
    throw "未找到虚拟环境 Python: $PythonW ，请先在项目目录执行 uv sync"
}
$WatchdogScript = Join-Path $PSScriptRoot "ensure_fleet_daemon.ps1"
$SilentLauncher = Join-Path $PSScriptRoot "ensure_fleet_daemon_silent.vbs"
if (-not (Test-Path $SilentLauncher)) {
    throw "未找到静默引导脚本: $SilentLauncher"
}

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $DaemonTask -Confirm:$false -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $WatchdogTask -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "[OK] 已移除开机自启与守护巡检任务: $DaemonTask, $WatchdogTask"
    exit 0
}

$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Days 0) `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1)

# 1. Primary AtLogOn daemon task (interactive WinSta0\Default, via wscript GUI wrapper to prevent Windows Terminal flash)
$DaemonArgs = "//B //Nologo `"$SilentLauncher`" $Port"
$DaemonAction = New-ScheduledTaskAction -Execute "wscript.exe" -Argument $DaemonArgs -WorkingDirectory $RepoRoot
$DaemonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME

Register-ScheduledTask `
    -TaskName $DaemonTask `
    -Action $DaemonAction `
    -Trigger $DaemonTrigger `
    -Principal $Principal `
    -Settings $Settings `
    -Description "NotebookLM-Fleet local control center & proactive session keepalive daemon (WinSta0\Default)" `
    -Force | Out-Null

# 2. Periodic health watchdog task (auto-heals after sleep/crash, zero-flash via wscript.exe)
$WdArgs = "//B //Nologo `"$SilentLauncher`" $Port"
$WdAction = New-ScheduledTaskAction -Execute "wscript.exe" -Argument $WdArgs -WorkingDirectory $RepoRoot
$WdTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes ([Math]::Max(5, $WatchdogMinutes))) `
    -RepetitionDuration (New-TimeSpan -Days 3650)

Register-ScheduledTask `
    -TaskName $WatchdogTask `
    -Action $WdAction `
    -Trigger $WdTrigger `
    -Principal $Principal `
    -Settings $Settings `
    -Description "NotebookLM-Fleet 15-min health watchdog (auto-restarts daemon if stopped)" `
    -Force | Out-Null

Write-Host "[OK] 已注册双层免手动常驻任务 (WinSta0\Default, wscript 零弹窗):"
Write-Host "     1) $DaemonTask  -> 登录即自启 (wscript.exe $DaemonArgs)"
Write-Host "     2) $WatchdogTask -> 每 $([Math]::Max(5, $WatchdogMinutes)) 分钟健康巡检自愈"

if ($StartNow) {
    & $WatchdogScript -Port $Port
    Write-Host "[OK] 守护脚本已核验/拉起服务: http://127.0.0.1:$Port"
}
