# 知识工作台 · 使用与集成

[独立核心](https://github.com/wangsiyi7/NotebookLM-Fleet-Core) · [接口约定](https://github.com/wangsiyi7/NotebookLM-Fleet-Core/blob/main/docs/PROTOCOL.md) · [持续任务与验收](https://github.com/wangsiyi7/NotebookLM-Fleet-Core/blob/main/TASKS.md) · [原始项目](https://github.com/wangsiyi7/NotebookLM-Fleet)

## 三条使用路线

| 如果你已经有 | 操作 | 可以验证的结果 |
| --- | --- | --- |
| 一份本地资料 | 在“知识工作台”导入 TXT 或 Markdown，输入原文出现的词并预览 | 每条匹配都能定位到原始行和高亮片段 |
| 已授权的 CH1 账号 | 同步笔记本目录，选中一本，在“本次研究”中点“CH1 目录” | 按当前账号读取官方来源列表，可见资料名称与状态 |
| 已登录的 CH2 账号 | 选择笔记本和来源，输入问题、选模板并核对预览 | 逐本收到原生回答和上游提供的引用。单个未登录账号会明确标出 |

共享本在列表里合并，访问关系单独保存。选择哪一个账号会决定使用哪一份授权和额度。账号变化时请重新选择。官方目录不提供完整权限信息的条目以“角色待核验”记录，已有角色信息保留。需要发起生成时，在原生会话下同步角色，再实际核验编辑权限。

**留意对话历史。** 现用 SDK 可能沿用笔记本当前的原生对话。单本回答可点“继续提问”，客户端会锁定原账号、实际来源和对话编号。会话发生变化时停止续聊，避免误入其他对话。

## 组合与交付

1. 在资料库勾选目标，最多 12 本。为长期使用的范围保存集合。重新载入集合时，已不可用的目标需要移除或重新选择。
2. 在“提示词”新增版本。`{{topic}}` 是唯一变量。模板按修订号保存，旧记录保留当时的模板与内容摘要。
3. 在“执行预览”核对目标。相同账号串行处理，不同账号最多三个分支并行。原文检索使用输入的关键词，原生问答使用展开的提示词。
4. 在结果中查看证据或复制 Markdown 汇编。汇编逐本保留证据，不在后台发起额外模型总结。失效授权对应的云端回答在回读时会被遮蔽。
5. 要基于原生答复继续生成，在“送入 Studio”中选择本轮已完成的目标，审阅即将发送的全文。删除不应跨账号传递的内容。确认后才提交，工作台不新增分享，不公开链接。已有“借额度生成”面板保留其独立授权选项。

任务运行中断时先查“记录”或“队列与审计”。相同编号与参数的重投只读取原回执。提交成功不等同于生成完成。

## 运行与部署

- 安装版可通过 `NotebookLM-Fleet.exe --knowledge` 启动。控制台源代码可用 `.\.venv\Scripts\python.exe desktop_launcher.py --knowledge`。
- 需要完整桌面服务的浏览器模式时，直接访问当前实例的 `/knowledge`。端口在客户端和数据目录的 `runtime_port.json` 中可查。不要给同一台账启动两个后台调度器。
- 需要独立测试时，使用核心的 [start-web.cmd](https://github.com/wangsiyi7/NotebookLM-Fleet-Core/blob/main/start-web.cmd) 或 [Docker Compose](https://github.com/wangsiyi7/NotebookLM-Fleet-Core/blob/main/docs/DEPLOYMENT.md)。这条路径只有本地文档工作区，不继承桌面账号和会话。
- 运行中的账号资料只由宿主保管。请勿将桌面管理端口、登录凭证、工作目录或数据库放到公网。

## 给本机 Agent 的接口

从本仓库根目录使用已同步的虚拟环境，将端口替换为实际运行中的桌面实例。

```powershell
.\.venv\Scripts\python.exe -m app.knowledge_mcp --port 8765
```

这是标准输入输出服务，便于支持 MCP 的客户端启动。工具列表有 `fleet_summary`、`fleet_capabilities`、`fleet_find`、`fleet_collections`、`fleet_preview` 和 `fleet_local_search`。需要读取原生研究结果时，可显式追加 `--read-briefs` 开启 `fleet_brief`。此接口不允许 Agent 自主发送原生问题、批量授权或消费 Studio 额度。旧版综合管理服务 `app.mcp_server` 的权限不同，请按需选择。

## 核心版本、存储与回退

桌面仓库中的 `fleet_core/` 来自独立仓库指定提交，`fleet-core.lock.json` 记录提交、协议和每个文件摘要。桌面启动和打包都无需再下载核心。开发者先在核心仓库测试和提交，再执行下列命令。同步器会拒绝覆盖未核对的本地修改。

```powershell
$core = 'D:\vibecoding\NotebookLM-Fleet-Core'
$rev = git -C $core rev-parse HEAD
.\.venv\Scripts\python.exe scripts\vendor_fleet_core.py --source $core --rev $rev
.\.venv\Scripts\python.exe scripts\vendor_fleet_core.py --check
```

| 位置 | 内容 | 备份方式 |
| --- | --- | --- |
| `data/fleet.db` | 账号、访问关系、配额快照及生产任务 | 系统设置里的主台账备份 |
| `data/knowledge/knowledge.sqlite3` | 原文、提示词、集合和研究记录 | 停服后单独备份整个 knowledge 目录 |
| `data/knowledge/events.sqlite3` | 软件按键回执 | 随 knowledge 目录一起备份 |
| `data/notebooklm`、`data/oauth_tokens` | 当前设备独立登录资料 | 留在受信任的原设备，换机重新授权 |

旧客户端可继续使用原主台账，无法查看新增的独立知识工作区。恢复主台账不会自动回滚研究记录。切换旧备份后先复核账号、选本和访问范围。
