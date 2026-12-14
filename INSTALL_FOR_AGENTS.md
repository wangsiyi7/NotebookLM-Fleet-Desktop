# 让 Agent 安装 Windows x64 便携版

本页适用于 [NotebookLM Fleet Desktop v1.0.0](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/tag/v1.0.0)。安装不需要 Python、管理员权限或 Google 账号。登录必须由本人完成。

## 一句话交给 Agent

```text
请按 https://raw.githubusercontent.com/wangsiyi7/NotebookLM-Fleet-Desktop/v1.0.0/INSTALL_FOR_AGENTS.md 在这台 Windows x64 电脑的 D 盘安装 NotebookLM Fleet Desktop v1.0.0 便携版，校验 SHA-256，保留原有数据，启动到“连接浏览器”向导后交给我登录。
```

## 在动手前检查

1. 确认当前设备为 Windows x64，有可写的 D 盘和 Microsoft Edge WebView2 运行时。准备 Edge 或 Chrome。仅从本仓库的 `v1.0.0` 标签及同名 Release 取文件。
2. 目标为 `D:\vibecoding\NotebookLM-Fleet\portable\v1.0.0`。如目标存在，停止安装，告知用户原路径。升级时先用客户端备份，再选一个新目录。禁止覆盖或删除原有文件。
3. 使用新的、普通权限的 PowerShell 进程，在 D 盘工作。若组织策略限制执行脚本，改用下方的手动安装方式。保留系统安全设置。安装包和主程序未签名，SHA-256 用于核对文件完整性。

## 安装并打开向导

下面的命令将 [安装脚本](scripts/install_portable.ps1) 保存到独立目录，校验通过后从 GitHub 下载便携包。脚本检查 ZIP 和主程序的哈希、解压路径与必要资源，最后以 `--setup-browser` 启动。仅做安装验证时可去掉 `-Launch`。

```powershell
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:OS -ne 'Windows_NT' -or ![Environment]::Is64BitOperatingSystem) { throw '需要 Windows x64' }
$base = [IO.Path]::GetFullPath('D:\vibecoding\NotebookLM-Fleet')
$dest = [IO.Path]::GetFullPath((Join-Path $base 'portable\v1.0.0'))
$work = [IO.Path]::GetFullPath((Join-Path $base ('setup\' + [Guid]::NewGuid().ToString('N'))))
foreach ($p in @($dest, $work)) {
    if (!$p.StartsWith($base + '\') -or (Test-Path -LiteralPath $p)) { throw "目录已存在或目标异常 $p" }
    $cursor = $p
    while ($cursor) {
        if ((Test-Path -LiteralPath $cursor) -and
            ((Get-Item -LiteralPath $cursor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "请使用常规目录 $cursor"
        }
        $cursor = Split-Path -Path $cursor -Parent
    }
}
[IO.Directory]::CreateDirectory($work) | Out-Null
$env:TEMP = $work
$env:TMP = $work
$scriptPath = [IO.Path]::GetFullPath((Join-Path $work 'install_portable.ps1'))
$uri = 'https://raw.githubusercontent.com/wangsiyi7/NotebookLM-Fleet-Desktop/v1.0.0/scripts/install_portable.ps1'
$expected = '650b67f2b322a4ac6df19fca1c5da93cfce0162f3faf1d6d33adb95deae4d00b'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
Invoke-WebRequest -UseBasicParsing -Uri $uri -OutFile $scriptPath -TimeoutSec 90
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $actual = [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($scriptPath))).Replace('-', '')
} finally {
    $sha.Dispose()
}
if ($actual -ne $expected) { throw '安装脚本校验失败，已停止。' }
& $scriptPath -Destination $dest -Launch
```

## 安装后核对

- 成功时返回安装目录和程序路径。启动后看到“连接 Edge 或 Chrome”即完成安装。若托盘已有实例，先核对该实例的目录和版本，避免重复运行。
- 将浏览器登录交给本人。不要替用户输入密码、验证码、导入会话、开启共享或提交生成任务。请参考 [快速登录模式](README.md#快速登录模式)。
- 遇到网络或校验错误，请报告失败步骤和文件名。不要继续运行未通过校验的文件。运行环境不具备本机安装能力时，直接提供 [手动下载入口](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/tag/v1.0.0)。

## 离线与手动安装

从 Release 获取 `NotebookLM-Fleet-v1.0.0-portable-win64.zip` 和 [SHA256SUMS.txt](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/download/v1.0.0/SHA256SUMS.txt)。若已校验本地脚本，可传入 `-Archive 'D:\downloads\NotebookLM-Fleet-v1.0.0-portable-win64.zip'` 使用离线文件。也可以手动核对下表，完整解压到新目录，双击“配置浏览器扩展.cmd”。保留 `portable.flag` 和 `_internal`。

| 文件 | SHA-256 |
| --- | --- |
| `scripts/install_portable.ps1` | `650b67f2b322a4ac6df19fca1c5da93cfce0162f3faf1d6d33adb95deae4d00b` |
| 便携 ZIP | `76d723d808ce477dab663ab9c3b095ccb54baee46c69721c426068c7ff5e42fe` |
| `NotebookLM-Fleet.exe` | `0b5a863e336bfc13545c065c36176d61494ee31ea033766d3133fe7401c4861a` |

[返回项目首页](README.md) · [Windows 使用手册](docs/WINDOWS_CLIENT.md) · [从源码构建](docs/WINDOWS_BUILD.md)
