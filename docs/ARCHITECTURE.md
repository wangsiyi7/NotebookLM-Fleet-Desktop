# 整体架构与数据流

[回到首页](../README.md) · [Windows 手册](WINDOWS_CLIENT.md) · [构建与回归](WINDOWS_BUILD.md)

桌面客户端同时运行一个 Windows 外壳和一个本地 FastAPI 服务。主窗、扩展、任务执行器共用一份账号台账。浏览器发现、API 授权和 Studio 登录分别有自己的状态。

## 从知识工作台到执行器

桌面和独立网页共用 [Fleet Core](https://github.com/wangsiyi7/NotebookLM-Fleet-Core) 的执行器与界面组件。独立网页只有本地操作。桌面宿主以账号和远端笔记本标识生成访问关系，分别接入 CH1 官方来源目录、CH2 已授权问答与 Studio 任务。登录凭证不进入核心。详见[工作台集成与数据边界](KNOWLEDGE.md)。

## 从启动到主窗

1. [desktop_launcher.py](../desktop_launcher.py) 获取 Windows 单实例互斥锁，在 `127.0.0.1` 上选择端口，记录 `runtime_port.json`。首选 8765，最多尝试到 8775。已有实例时尝试唤回主窗。
2. [app/main.py](../app/main.py) 加载配置，执行 [数据库初始化和迁移](../app/db.py)，按配置启动额度轮询和任务调度。健康检查为 `GET /api/health`。
3. 主窗通过 WebView2 加载 [工作台](../web/index.html)。界面访问同一进程的 HTTP API。使用 `--setup-browser` 启动时，默认定位到账号页和扩展配置向导。
4. 托盘继续管理已隐藏的主窗。完全退出会关闭本机服务。已向上游提交的任务可能继续运行，下次启动请先回查。

## 浏览器发现和授权

```mermaid
sequenceDiagram
    participant U as 使用者
    participant B as Edge 或 Chrome 扩展
    participant F as 本机 Fleet
    participant N as NotebookLM
    U->>B: 在对应配置中登录并点击同步
    B->>F: 在回环端口查找兼容的服务
    B->>F: 发送邮箱、账号槽位与连接状态
    F-->>U: 在台账显示已发现账号
    U->>N: 在专属窗口完成本人登录
    U->>F: 复测配额
    F->>N: 使用本机已授权的账号查询
    N-->>F: 返回可用指标或错误
    F-->>U: 显示测量结果与授权状态
```

- [扩展](../browser_extension/)由 Manifest V3 事件和弹窗驱动。弹窗支持独立同步。默认间隔 15 分钟，扫描上限 16 个槽位，允许暂停。服务不存在时不会向其他主机发送台账更新。
- [配置发现](../app/core/browser_profiles.py)用于识别浏览器和配置。已发现的本机浏览器、扩展的近期握手、用户已完成上游授权是三件不同的事。日常浏览器可以保持运行。
- [本机访问校验](../app/core/local_access.py)用于受保护的本机控制入口。默认回环绑定适用于可信的单机环境。不要将本服务直接转发到公网。
- 已有 SDK 授权配置可在本机导入。若另用 Google 官方 API，请单独配置自己的 OAuth 应用并完成授权。原生 Studio 有独立的 WebView2 配置，首次可能需要再次登录。

## 一次协作生成如何执行

| 阶段 | 核心模块 | 操作与边界 |
| --- | --- | --- |
| 选材与估算 | [inventory.py](../app/api/inventory.py) · [quota_poller.py](../app/core/quota_poller.py) | 读取所有者、笔记本、选中的来源和候选账号的最近额度。未测数据保持未知 |
| 共享与核验 | [collaboration.py](../app/core/collaboration.py) | 根据用户选择，检查现有成员或授予执行账号 Editor。处理上游成员名单延迟，权限不足时保留错误。公开链接由独立选项控制 |
| 执行与审计 | [scheduler.py](../app/core/scheduler.py) · [studio_audit.py](../app/core/studio_audit.py) | 记录任务、执行账号、产物与前后测量值。网络中断后先查原有任务和产物，避免重复提交 |
| 原生操作 | [studio_sessions.py](../app/core/studio_sessions.py) · [studio_window.py](../app/core/studio_window.py) | 并排显示本地来源与原生 NotebookLM，允许手动操作后回查结果 |

授权编辑者会改变云端共享名单。撤销任务不会自动撤销编辑权限。请在原笔记本的共享界面确认成员和访问范围。

## 存储与迁移

| 数据 | 位置或入口 | 迁移行为 |
| --- | --- | --- |
| 工作台数据 | 默认安装版 `D:\vibecoding\NotebookLM-Fleet\data`。便携版和源码版为程序或仓库下的 `data` | `FLEET_DATA_DIR` 可指定独立目录，`FLEET_DB_PATH` 可覆盖数据库位置 |
| 账号、配额、笔记本、任务和设置 | [schema.sql](../app/schema.sql) 声明的 SQLite 表，采用 WAL 和外键约束 | 通过 [maintenance.py](../app/core/maintenance.py) 创建一致的备份，先预览再恢复。请勿仅在运行中复制单个数据库文件 |
| 本机授权 | 客户端数据目录下的授权配置，SDK 位置可由 `NOTEBOOKLM_HOME` 指定 | 需单独保护。禁止提交到版本库或附在 Issue 中 |
| 跨设备清单 | [vault.py](../app/core/vault.py) 生成的加密 `.fleetvault` | 迁移账号标识、笔记本清单和偏好。排除登录凭证、提示词、来源正文和任务。新设备仍需授权 |

## 网络与可选接入

[net_env.py](../app/core/net_env.py) 支持跟随系统代理、手动代理和直连。只调整当前进程的网络配置，将回环地址排除在代理外，清理失效的证书路径，保持 TLS 校验。连接异常时可在“系统设置 → 网络与证书”检查 HTTPS 和 WebView2 的结果。

原项目的 [MCP 工具入口](../app/mcp_server.py)、[云盘桥接](../app/core/cloud_bridge.py) 和 [Colab 对接](../app/core/colab_bridge.py) 作为可选模块保留。使用这些模块前请检查目标目录、第三方服务配置和操作权限。基础桌面启动不需要提供网盘授权。

## 发布边界

[PyInstaller 规格](../build/notebooklm_fleet.spec) 收集桌面运行时、Web 资源、扩展和必要依赖。[发布检查](../build/package_release.py) 核对版本、资源摘要、必需模块、PE 架构与 ZIP 内容。[Inno Setup 脚本](../build/installer.iss) 构建中文安装器。用户数据、测试工作目录和本地授权文件均不属于发布内容。
