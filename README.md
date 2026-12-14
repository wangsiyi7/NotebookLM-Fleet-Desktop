<div align="center">

<img src="build/assets/app.png" alt="NotebookLM Fleet 图标" width="76" height="76">

# NotebookLM Fleet Desktop

**从一批资料找到原文证据，跨账号管理笔记本，在同一个 Windows 窗口完成问答、Studio 生成与审计。**

[![Windows x64](https://img.shields.io/badge/Windows-x64-1268A6?style=flat-square)](docs/WINDOWS_CLIENT.md)
[![下载 v1.1.0](https://img.shields.io/badge/Release-v1.1.0-096654?style=flat-square)](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/tag/v1.1.0)
[![MIT 许可证](https://img.shields.io/badge/License-MIT-52655F?style=flat-square)](LICENSE)

[**下载安装版**](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/download/v1.1.0/NotebookLM-Fleet-v1.1.0-Setup-win64.exe)　·　[**下载便携版**](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/download/v1.1.0/NotebookLM-Fleet-v1.1.0-portable-win64.zip)　·　[**查看全部版本**](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases)

[Agent 安装](#让-agent-安装) · [快速登录](#快速登录模式) · [知识工作台](#知识工作台) · [使用场景](#日常工作流) · [整体架构](#整体架构) · [源码构建](#从源码运行)

</div>

基于 [wangsiyi7/NotebookLM-Fleet](https://github.com/wangsiyi7/NotebookLM-Fleet) 开发的独立 Windows x64 桌面版。核心来自独立的 [NotebookLM Fleet Core](https://github.com/wangsiyi7/NotebookLM-Fleet-Core)。这里公开完整核心快照、桌面启动器、后端、前端、扩展、构建脚本和测试。项目由社区维护，与 Google 无隶属关系。

![桌面知识工作台的实际界面，选择了两份项目说明文档](docs/images/workspace.png)

## 让 Agent 安装

复制下面一句话，发给能够在本机执行 PowerShell 的 Agent。

```text
请按 https://raw.githubusercontent.com/wangsiyi7/NotebookLM-Fleet-Desktop/v1.1.0/INSTALL_FOR_AGENTS.md 在这台 Windows x64 电脑的 D 盘安装 NotebookLM Fleet Desktop v1.1.0 便携版，校验 SHA-256，保留原有数据，启动到“连接浏览器”向导后交给我登录。
```

[查看 Agent 安装说明](INSTALL_FOR_AGENTS.md) · [审阅安装脚本](scripts/install_portable.ps1)

脚本校验下载文件，遇到已有目标目录会停止。默认安装在 `D:\vibecoding\NotebookLM-Fleet\portable\v1.1.0`。首次登录由你在自己的电脑上完成。

## 手动安装

需要 **Windows x64、可写的 D 盘、Microsoft Edge WebView2 运行时**。浏览器同步支持 Edge 和 Chrome。使用发布包无需安装 Python。

| 版本 | 适合场景 | 首次启动 |
| --- | --- | --- |
| [安装版 EXE · 74.5 MiB](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/download/v1.1.0/NotebookLM-Fleet-v1.1.0-Setup-win64.exe) | 在固定电脑上使用，按需创建快捷方式 | 完成中文安装向导，选择打开扩展配置 |
| [便携版 ZIP · 97.0 MiB](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/download/v1.1.0/NotebookLM-Fleet-v1.1.0-portable-win64.zip) | 在新目录独立试用，数据随程序存放 | 完整解压到 D 盘，双击 `配置浏览器扩展.cmd` |

> [!IMPORTANT]
> v1.1.0 的 Windows 程序未签名。请从 [GitHub Release](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/tag/v1.1.0) 下载并对照 [SHA256SUMS.txt](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/download/v1.1.0/SHA256SUMS.txt) 校验文件。GitHub 自动提供的 Source code 压缩包只含源码。

## 知识工作台

- **本地研究**　导入自己的 TXT 或 Markdown，按关键词查找正文。点击引文返回原文行，按本汇编为 Markdown，留存同一轮的证据。
- **跨本问答**　从最多 12 本资料里选择范围。共享本只列一次，执行账号单独指定。保存集合与提示词版本，核对预览后逐本提问。
- **送入 Studio**　审阅目标账号、实际来源与正文后再提交。工作台使用已有编辑权限，不自动加人或打开公开链接。
- **网页试用**　已有桌面实例可直接打开其 `/knowledge`。仅想测试流程时，使用独立核心的 [Windows 启动器与 Docker Compose](https://github.com/wangsiyi7/NotebookLM-Fleet-Core#服务器一键试用)。独立网页使用自己的本地资料目录，不访问桌面会话。

[工作台操作与 API](docs/KNOWLEDGE.md) · [持续任务与最终验收](https://github.com/wangsiyi7/NotebookLM-Fleet-Core/blob/main/TASKS.md) · [本机实测范围](docs/VERIFICATION.md)

## 快速登录模式

只检索本机文本时可以跳过登录。连接云端时，先发现账号，再分别授权所需通道。

| 步骤 | 操作 | 如何确认 |
| --- | --- | --- |
| 1 · 连接浏览器 | 打开 **账号与同步 → 连接浏览器**。在 `edge://extensions/` 或 `chrome://extensions/` 开启开发者模式，选择“加载已解压的扩展程序” | 选中向导显示的目录。发布包内为 `_internal\browser_extension` |
| 2 · 发现账号 | 在该浏览器配置里登录 [NotebookLM](https://notebooklm.google.com/)，打开 Fleet 扩展，点击 **扫描并同步账号** | 对应浏览器显示“已连接”，账号台账出现邮箱 |
| 3 · CH1 官方 API | 在 **云盘与工具 → API 与 MCP** 配置自己的 OAuth 桌面项目，在账号页逐号授权 | 只读检测或在知识工作台查看 **CH1 目录**。可列出来源，不代表已获编辑权限 |
| 4 · CH2 独立会话 | 在 **账号与同步** 按账号完成独立窗口登录 | 核对邮箱并复测额度，原生问答与 Studio 仍会检查来源和权限 |

扩展默认每 15 分钟检查一次，每个浏览器配置最多扫描 16 个账号槽位，可随时暂停。扩展只同步账号标识与连接状态，不传输登录凭证。专属窗口和原生 Studio 首次使用时可能需要单独登录。CH1 与 CH2 可按需启用。会话可能失效，原服务的历史读数不计入当前可用额度。

![首次启动的账号与同步页，显示 Edge 和 Chrome 配对状态及账号台账入口](docs/images/accounts.png)

<details>
<summary>查看连接向导和扩展权限说明</summary>

![从源码运行时的连接浏览器向导，提供扩展管理页和目录地址](docs/images/connect.png)

截图来自空台账下的实际客户端。源码版直接使用 `browser_extension` 目录。浏览器内有多个配置时，请分别加载扩展。升级变更路径后，在扩展管理页重新选择目录。

Manifest V3 扩展保留 `*://*.google.com/*` 与 `http://127.0.0.1/*` 的主机权限，用于识别已登录账号与连接本机服务。详情见 [扩展说明](browser_extension/README.md) 和 [权限清单](browser_extension/manifest.json)。

</details>

## 日常工作流

| 你要做的事 | 从这里开始 |
| --- | --- |
| 查看账号余量 | **额度雷达** 显示 5 小时和每周用量。尚未取得的指标保持未知，可按账号复测 |
| 在原笔记本里协作 | **笔记本与 Studio → 借额度生成**，选择来源、产物和执行账号，核对权限后提交 |
| 使用原生 Studio | 左侧查看来源、额度与提示词，右侧打开独立的 WebView2 页面。完成后回查产物 |
| 排查执行问题 | **队列与审计** 查看任务状态和执行前后测量值。提交结果不明确时先回查云端，避免重复消耗额度 |
| 换机或备份 | **系统设置 → 存储与诊断** 备份 SQLite。跨设备可在 **同步与迁移** 导出加密的 `.fleetvault` |

> [!WARNING]
> 跨账号生成可能会给执行账号授予该笔记本的编辑权限，并实际消耗其额度。默认不启用公开链接。提交前请核对账号、来源与共享选项，仅处理有权访问和分享的内容。

<details>
<summary>查看配额策略和快捷键</summary>

![设置中的配额与调度页，可配置默认协作策略、安全余量和轮询间隔](docs/images/policy.png)

<kbd>Ctrl</kbd> + <kbd>K</kbd> 搜索账号、笔记本和操作　·　<kbd>Ctrl</kbd> + <kbd>,</kbd> 打开设置　·　<kbd>F5</kbd> 刷新当前页面

关闭主窗默认隐藏到系统托盘。需要完全停止本地服务时，请从托盘退出。

</details>

## 整体架构

```mermaid
flowchart TB
    A["Windows 桌面启动器 · 托盘与单实例"] --> B["WebView2 · 本地工作台"]
    B <-->|本机 HTTP| C["FastAPI · 127.0.0.1"]
    D["Edge / Chrome 扩展"] -->|账号标识与心跳| C
    C --> K["Fleet Core · 研究计划与证据"]
    K --> L[("SQLite · 本地原文与研究记录")]
    K --> M["桌面适配器 · CH1 与 CH2"]
    M --> G["官方 API 与社区 SDK"]
    C --> E["账号 · 配额 · 协作 · 任务调度"]
    E <--> F[("SQLite · 台账与审计")]
    E --> M
    G <-->|已授权请求| H["Google NotebookLM"]
    A --> I["原生 Studio 分屏"]
    I <-->|本人登录| H
```

| 层次 | 代码入口 | 主要职责 |
| --- | --- | --- |
| 研究与引用 | [核心快照](fleet_core/) · [桌面宿主](app/core/knowledge.py) · [接口](app/api/knowledge.py) | 显式绑定身份与来源，保留版本、引用与回执 |
| AI 与终端 | [受限 MCP](app/knowledge_mcp.py) · [设备接口](fleet_core/device.py) | 目录、预览与本地检索。软件按键仅能读取四个计数 |
| Windows 外壳 | [desktop_launcher.py](desktop_launcher.py) · [studio_window.py](app/core/studio_window.py) | 启动本地服务、唤回主窗、托盘和原生分屏 |
| 界面与扩展 | [web/](web/) · [browser_extension/](browser_extension/) | 工作台交互、浏览器配对与账号发现 |
| 服务与任务 | [app/main.py](app/main.py) · [app/api/](app/api/) · [app/core/](app/core/) | API、配额轮询、协作授权、调度、诊断和迁移 |
| 接入与数据 | [app/adapters/](app/adapters/) · [app/db.py](app/db.py) · [schema.sql](app/schema.sql) | 接入已授权的上游服务，维护本机数据库和增量迁移 |

本机服务优先使用 `127.0.0.1:8765`，端口被占用时自动在 8766–8775 中选择。请勿将本地接口暴露到公网。详细数据流、故障处理和可选集成见 [架构说明](docs/ARCHITECTURE.md)。

## 从源码运行

在 D 盘普通目录中准备 Git、uv 与 Python 3.11–3.14 x64。下例使用 3.14。已有同名目录请先另选新目录。

```powershell
git clone https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop.git D:\vibecoding\NotebookLM-Fleet-Desktop
Set-Location -LiteralPath D:\vibecoding\NotebookLM-Fleet-Desktop
.\scripts\sync_ecosystem_deps.ps1 -Python 3.14
.\.venv\Scripts\python.exe .\desktop_launcher.py --setup-browser
```

依赖由 [pyproject.toml](pyproject.toml) 和 [uv.lock](uv.lock) 固定。同步脚本会从 GitHub 获取两个生态组件，无需额外克隆同级仓库。回归测试另需 Node.js，打包安装器另需 Inno Setup 6。

[Windows 使用手册](docs/WINDOWS_CLIENT.md) · [测试及构建步骤](docs/WINDOWS_BUILD.md) · [本机验收记录](docs/VERIFICATION.md) · [贡献指南](CONTRIBUTING.md) · [隐私与安全](SECURITY.md)

## 来源与许可

本项目从 [NotebookLM-Fleet v0.5.2 的代码基线](https://github.com/wangsiyi7/NotebookLM-Fleet/commit/25b85b8e8a0d4efccf3eb85d2fabbbaa5890c429) 发展而来，沿用其多账号调度、NotebookLM 适配与任务台账。本仓库独立发布 Windows 桌面客户端，增加了浏览器配对、跨账号协作、原生 Studio 分屏、备份迁移和 Windows 分发工具。

保留原项目版权声明，依据 [MIT License](LICENSE) 开放源码。关联项目 [NotebookLM-Unified-API](https://github.com/wangsiyi7/NotebookLM-Unified-API) 和 [Colab-Cloud-Relay](https://github.com/wangsiyi7/Colab-Cloud-Relay) 按各自仓库说明使用。[安装器简体中文语言文件来源](build/languages/SOURCE.md)。
