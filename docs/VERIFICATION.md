# Windows x64 · v1.0.0 验收记录

本页记录本机验证的范围。可从 [GitHub Release](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/tag/v1.0.0) 获取对应文件，或按 [构建与回归说明](WINDOWS_BUILD.md) 在独立环境中复测。

## 环境与结果

Windows 11 x64，CPython 3.14.6，PyInstaller 6.22.3，Inno Setup 6。客户端使用独立的 SQLite 和浏览器测试配置。以下结果来自本机运行。本次 [GitHub Actions](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/actions/workflows/windows.yml) 任务在调度阶段停止，未执行测试步骤。

| 项目 | 已验证内容 |
| --- | --- |
| Python 全量回归 | 81 项通过，包括安装说明、文件摘要、仓库文档链接和依赖锁定检查 |
| 浏览器扩展 | 3 项 Node.js 测试通过。使用 Edge 与 Chrome for Testing 的空白配置验证握手、弹窗独立同步和暂停 |
| Windows 程序 | 核对主程序 AMD64、产品版本及内嵌的 17 个必需模块。安装版与便携版共有 1,543 个相同文件，便携版另含 5 个启动和说明文件 |
| 实机交互 | 两种分发形式均已实际启动。验证端口冲突回退、托盘隐藏与恢复、重复启动唤回、内嵌 Edge 加载和复用、退出清理 |
| 数据维护 | 测试一致性备份、加密迁移包与去敏诊断导出。退出后分别核对 SQLite 完整性与外键 |
| Agent 安装 | Windows PowerShell 5.1 与 PowerShell 7 在含中文和空格的目录完成离线安装。已有目录、非 D 盘目标及错误哈希均被拒绝 |

## 校验与限制

- [校验清单](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/releases/download/v1.0.0/SHA256SUMS.txt) 记录已发布的安装版和便携版 SHA-256。每次重新构建时，编译器、时间及路径可能使产物哈希变化。
- 安装器通过 `/FLEETEXTRACT=1` 模式解包后启动验证。未修改系统卸载登记、创建快捷方式或变更登录自启任务。Windows 程序未进行代码签名。
- 空白浏览器配置的扩展验收只覆盖连接流程。实际账号的可用配额、权限和生成时间受上游服务影响。WebView2 网络检查不要求输入登录信息。
- 本机验收所用账号、笔记本、数据库、配置文件和原始日志均不随源码或二进制包发布。

[返回首页](../README.md) · [查看安装脚本](../scripts/install_portable.ps1) · [查看验收器](../build/accept_windows.py)
