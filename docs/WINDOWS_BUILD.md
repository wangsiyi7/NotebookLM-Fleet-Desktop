# Windows x64 构建与回归

## 环境

- D 盘普通目录中的源码，Windows x64、PowerShell 5.1 或更高、项目 `.venv`、Microsoft Edge WebView2 运行时、Inno Setup 6 和 Node.js。桌面与构建依赖分别见 `pyproject.toml` 的 `desktop` 选项和 `build` 组。
- 依赖由 `uv.lock` 固定。请准备 uv、Git 和 CPython 3.11 至 3.14 x64，建议 3.14。首次执行 `.\scripts\sync_ecosystem_deps.ps1`，可用 `-Python 3.14` 选择版本。脚本在仓库下创建或同步 `.venv`，并从 GitHub 下载 [NotebookLM-Unified-API](https://github.com/wangsiyi7/NotebookLM-Unified-API/tree/c1917c8247120fcb79c68660ad0a4073c0c4c0e3) 与 [Colab-Cloud-Relay](https://github.com/wangsiyi7/Colab-Cloud-Relay/tree/4c43cd05a921cc34e29ae24f56eb6756d55e6667) 的指定版本。首次克隆请使用空目录。
- 在仓库根目录的同一个 PowerShell 会话执行以下步骤。先确保仓库上级路径为普通目录。示例将临时目录、缓存、测试数据库和授权配置分开，全部落在 D 盘，并保留先前的结果。

```powershell
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath '.').ProviderPath
if ($repo -notmatch '^D:\\.') { throw '请在 D 盘的源码目录运行' }
$work = [IO.Path]::GetFullPath((Join-Path $repo ('build\work\' + [Guid]::NewGuid().ToString('N'))))
$parent = $work
while ($parent) {
    if ((Test-Path -LiteralPath $parent) -and
        ((Get-Item -LiteralPath $parent -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "请使用常规目录 $parent"
    }
    $parent = Split-Path -Path $parent -Parent
}
if ($work -notlike "$repo\build\work\*" -or (Test-Path -LiteralPath $work)) { throw '临时路径无效' }
$env:TEMP = Join-Path $work 'tmp'
$env:TMP = $env:TEMP
[IO.Directory]::CreateDirectory($env:TEMP) | Out-Null
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:UV_CACHE_DIR = Join-Path $work 'uv'
$env:FLEET_DATA_DIR = Join-Path $work 'data'
$env:FLEET_DB_PATH = Join-Path $env:FLEET_DATA_DIR 'fleet.db'
$env:NOTEBOOKLM_HOME = Join-Path $work 'nlm'
$env:WORKSPACE_ROOT = $work
$env:DRIVE_HUB_ROOT = Join-Path $work 'hub'
$env:DRIVE_LIBRARY_ROOT = Join-Path $work 'library'
$env:COLAB_RELAY_CONFIG_PATH = Join-Path $work 'relay.json'
$env:FLEET_DISABLE_WORKERS = '1'
$env:DEFAULT_MASTER_EMAIL = 'ultra-1@example.com'
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $work 'browsers'
$python = Join-Path $repo '.venv\Scripts\python.exe'
& $python -m pytest -q -o "cache_dir=$work\pytest-cache"
if ($LASTEXITCODE) { throw 'pytest 未通过' }
$specs = (Get-ChildItem -Path 'tests\*.cjs' -File).FullName
node --test @specs
if ($LASTEXITCODE) { throw '扩展回归未通过' }
```

## 构建

在上述环境中执行。脚本找不到编译器时，可通过 `-InnoCompiler` 指定已安装的 `ISCC.exe` 绝对路径。

```powershell
& .\scripts\build_windows.ps1 -Version 1.1.0
```

1. 检查 Windows AMD64、项目版本、锁文件、运行依赖、MV3 权限和静态资源。
2. 按 `build/notebooklm_fleet.spec` 调用 PyInstaller，生成带版本属性的目录式程序。每次使用全新暂存目录，默认位于 `build\work`。
3. 检查主程序内部的 Python 归档，确保两个生态依赖与核心模块都可用。核对静态资源摘要、Edge 运行库、Playwright 驱动与证书，再打包便携版。`portable.flag` 和三个中文启动脚本位于压缩包首层文件夹中。
4. 使用 `build/installer.iss` 生成简体中文安装向导。[语言文件说明](../build/languages/SOURCE.md) 含来源和校验值。
5. 检查 PE、ZIP 完整性和文件清单，生成 SHA-256，再将三份成品复制到 `dist\release\v1.1.0`。如果默认发布目录已存在会自动选用带时间和随机后缀的新目录。显式指定的 `-WorkRoot` 和 `-ReleaseDirectory` 必须是新的 D 盘绝对路径。

## 成品验收

仓库提供 `build\accept_windows.py`，只用于自己刚构建并信任的安装器。下例在上述隔离环境中运行。将 `$stage` 和 `$release` 分别替换成构建脚本开头输出的绝对路径。验收器会执行安装包的独立解包模式，比对全部文件，然后在本机依次启动两个程序。只读核对自启状态，在空台账上创建备份、加密的迁移包和诊断包。`--webview` 访问 Google 首页或登录页，无需输入账号。

```powershell
& $python .\build\accept_windows.py --release $release --payload (Join-Path $stage 'bundle\NotebookLM-Fleet') --desktop --webview
if ($LASTEXITCODE) { throw '客户端验收失败' }
```

仅检查文件可省去 `--desktop --webview`。若要同时做扩展握手实测，请在本机安装 Edge，将 `PLAYWRIGHT_BROWSERS_PATH` 指向已有 Chrome for Testing 的 D 盘 Playwright 浏览器目录，并在命令末尾附加 `--extensions`。脚本使用全新 D 盘配置，既有桌面实例存在时停止检查。测试完成后可从输出的验收目录查阅安装日志和两种产品的独立数据。

### 逐项核对

- 双击安装前，请在 PowerShell 7 用 `Get-FileHash -LiteralPath <文件> -Algorithm SHA256` 对照 `SHA256SUMS.txt`。在缺少该命令的 Windows PowerShell 5.1 中，可用 `certutil.exe -hashfile "<文件路径>" SHA256` 核对。摘要用于检查文件是否一致，发布者身份须另行验证。
- 使用空目录分别解压 ZIP 和安装器。测试安装器可传 `/FLEETEXTRACT=1 /VERYSILENT /SP- /NORESTART /NOICONS /NOCLOSEAPPLICATIONS` 和 `/DIR=` 后接独立的 D 盘目标目录。该模式跳过卸载登记、快捷方式和安装后启动。常规安装另有注册卸载器的步骤。
- 核对两者中主程序和所有 `_internal` 文件的摘要。便携程序验收时清除当前测试进程的 `FLEET_DATA_DIR` 与 `FLEET_DB_PATH`，确认数据写在解压目录。安装程序验收时用单独的测试数据目录。将 `DEFAULT_MASTER_EMAIL` 留空，保持测试授权目录为空。
- 启动主窗，核对端口文件中的进程和版本，验证托盘隐藏、恢复、重复启动唤回与退出。通过「系统设置 → 网络与证书 → 检查内嵌 Edge」查看真实网页，无需在诊断窗口登录。
- 在独立 Edge 和 Chrome 配置分别加载包内扩展，检查初次握手、`popup.html?autosync=1` 和暂停。确认账号空白时没有登记记录。真实配额需要经过授权的账号。
- 关闭窗口后确认退出，检查 SQLite 完整性和外键。测试中禁用的调度器只影响当前测试进程。正常使用请从不带这些测试环境变量的会话启动客户端。

## 更改版本

同步调整 `app/__init__.py`、`pyproject.toml`、`uv.lock`、构建脚本和安装器。FastAPI、启动器和 Windows 资源使用应用版本。浏览器扩展独立版本由 `manifest.json` 管理，发布检查也需同步更新。
