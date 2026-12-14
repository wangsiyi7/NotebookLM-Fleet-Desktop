# 参与开发

感谢参与 NotebookLM Fleet Desktop。桌面入口、浏览器配对、Studio 分屏和 Windows 发布问题请在[本仓库](https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop/issues)反馈。通用调度和适配逻辑来自 [NotebookLM-Fleet](https://github.com/wangsiyi7/NotebookLM-Fleet)，涉及两者时请注明代码版本。

## 开始

1. 在可写的 D 盘新目录克隆仓库，按照 [首页的源码启动步骤](README.md#从源码运行) 安装依赖。工作目录需与日常客户端的数据目录分开。
2. 按 [Windows 构建与回归](docs/WINDOWS_BUILD.md) 准备隔离的数据库、授权目录和临时目录。测试数据只用于回归，不进入产品界面。
3. 修改后运行完整的 `pytest`、`node --test tests/test_extension.cjs` 和发布前检查。测试集中的官方 MCP 探测需要网络，若有跳过请说明原因。不要在 CI 中提供个人凭证。
4. 界面变更请附可复现步骤与脱敏截图。新增操作要接通真实后端，覆盖成功、空数据、权限不足和网络失败。新增表或字段请提供既有数据无损升级的测试。

## 提交前

- 列明 Windows、浏览器和客户端版本，写清预期、实际表现和验证结果。检查 `git diff --cached`，确认没有账号、日志、数据库、授权文件和发布产物。
- 扩展改动须兼顾 Edge 和 Chrome、弹窗独立同步、自动同步暂停及重连。确保扩展只处理必要的账号标识和连接信息。
- 真实创建、共享、生成或跨盘传输可能产生费用和权限变更。仅在用户明确同意的范围内，用单独的非敏感环境实测。
- 构建变更需在 Windows x64 实机验证安装文件与便携包，更新校验值和版本链接。发布时不要改写已经发布的标签。
- 涉及敏感数据请先查看 [安全说明](SECURITY.md)。公开报告中只提供最小复现信息。
