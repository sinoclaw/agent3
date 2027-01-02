# 插件系统

agent³ 的内置工具族全部经由插件层装配：`src/agent3/builtin_plugins/*.py` 随包发布、只读、可信，先于工作区插件和外部插件加载。`DeepAgentsSubstrate._build_tools` 本身不再直接构造任何内置工具族，只保留调用方传入的 `extra_tools` 和插件注册的工具。

## 四层加载顺序

| 层 | 位置 | 信任 | 说明 |
|---|---|---|---|
| `builtin` | `src/agent3/builtin_plugins/*.py` | 可信、只读 | 随包发布，不可被工作区同名插件覆盖 |
| `workspace` | `<workspace>/plugin/*.py` | 不可信 | 属于工作区 editable surface；不能 shadow `builtin` |
| `installed` | `$AGENT3_HOME/plugins/<name>/plugin.json` + entry | 不可信 | `agent3 plugins install` 安装；默认 disable；仅 `AGENT3_INSTALLED_PLUGINS=1` 且 manifest `enabled: true` 时加载 |
| `external` | entry point `agent3.plugins` | 不可信 | 默认关闭：需 `AGENT3_EXTERNAL_PLUGINS=1` 且 `AGENT3_EXTERNAL_PLUGIN_ALLOWLIST` 白名单 |

同名插件按 `builtin > workspace > installed > external` 优先级加载，后者被跳过并告警。加载顺序不是契约，测试与自检应断言集合与数量。

## `register(api)`

插件模块定义 `register(api: PluginAPI)`；没有 `register` 时也兼容旧式 `HOOKS` / `pre_tool_use` 等模块级钩子。`register` 抛异常时整个插件被跳过并告警，不影响其他插件。

`PluginAPI` 主要成员：

| 成员 | 作用 |
|---|---|
| `api.register_tool(tool, default_on=False, feature=None, deferred=False)` | 注册 LangChain 工具；`feature` 须匹配 `[a-z][a-z0-9_]{0,32}`；`deferred=True` 让插件工具默认隐藏在 `tool_search` 后（模型先搜索再 `call_tool`，减少每调用 schema）；deepagents 内置工具名（`execute`/`read_file`/`write_file`/`edit_file`/`delete`/`ls`/`glob`/`grep`/`task`/`compact_conversation` 等）与已有工具同名会被跳过并告警，插件不能覆盖内置工具 |
| `api.register_middleware(middleware, default_on=False, feature=None, anchor="after_security")` | 注册 LangChain middleware；anchor 可选 `after_security`（默认）、`after_budget`、`after_steering`、`innermost`；`budget`/`hooks`/`paths`/`outermost` 槽位仅保留给 builtin 插件；非 builtin 插件使用这些槽位或未知 anchor 会被静态校验/加载拒绝。除 builtin 槽位外，插件 middleware 都在核心 `SecurityMiddleware` 内侧，不能绕过安全策略 |
| `api.register_prompt(text)` | 注册一段插件说明（单个插件 ≤4000 字；所有插件合计注入封顶 12000 字，按加载顺序超出即截断/丢弃）；插件加载时注入系统提示 `## Plugin instructions` 区块，适合告诉模型何时/如何用插件工具 |
| `api.register_shell_backend(name, factory)` | 注册 shell backend；`local` / `sandbox` 为保留名，不可覆盖 |
| `api.on(event, fn, matcher=None)` | 注册钩子；事件仅允许 `PreToolUse` / `PostToolUse` / `UserPromptSubmit` |
| `api.workspace` | 当前会话工作区（可能为 `None`，需要工作区的插件应先判空） |
| `api.features` | 宿主 feature 开关映射（可能为 `None` 表示调用方未传） |
| `api.feature_enabled(feature, default=True)` | 在 `register()` 内预判 feature；高成本插件初始化应放在判开关之后 |
| `api.context` | 宿主注入的运行时上下文（见下） |
| `api.kind` / `api.trusted` / `api.source` / `api.name` | 插件来源元数据 |

### 默认开关语义

- 工具保持迁移前的**名字 / 默认值 / 开关语义**三不变；
- `default_on=True` 的插件工具在 `AGENT3_PLUGIN_TOOLS` 关闭时仍然加载，用于承接原核心工具族；
- `feature="..."` 的工具跟随宿主 feature 开关（通过 `load_plugin_tools(..., features=...)` 传入），关闭时被过滤；
- 高成本插件（`mcp`、`kanban`、`patch_tool`、`memory`、`code_exec`、`delegate`）在 `register()` 内先用 `api.feature_enabled(...)` 预判，关闭时不构造工具、不读配置、不发起连接。

### 宿主上下文 `api.context`

`DeepAgentsSubstrate` 装配插件时传入：

| 键 | 值 |
|---|---|
| `clarifier` | 当前渠道的 `ask(question, options)` 回调，或 `None` |
| `memory_bank` | 长期记忆 bank id；无记忆时为 `None` |
| `code_exec_policy` | `execute_code` 的 mutable policy holder |
| `delegate_factory` | `(workspace) -> tool or None`，委托子任务工具工厂；未启用时为 `None` |
| `progress` | `TurnProgress`（实时进度/心跳/批处理提醒），无则为 `None` |
| `steering` | `SteeringQueue`（运行中转向消息队列），无则为 `None` |
| `budget` | `TurnBudget`（本回合模型调用预算） |
| `loop_guard` | `LoopGuard`（连续重复工具调用计数器） |

## 内置插件清单

| 插件 | 工具族 | feature 开关 |
|---|---|---|
| `browser` | `browser_*` | `browser` |
| `computer_use` | `computer_use` | `AGENT3_COMPUTER_USE=1`（需 `AGENT3_PLUGIN_TOOLS=1`） |
| `claude_code` | 子代理工具 | — |
| `env_guard` | 环境守卫 | — |
| `swe_rex` | 远程 shell backend | — |
| `vision` | `vision_analyze` | `vision` |
| `tts` | `text_to_speech` | `tts` |
| `imagegen` | `generate_image` | `imagegen` |
| `stt` | `transcribe_audio` | `stt` |
| `video` | `generate_video` | `video` |
| `web` | `web_search` / `web_extract` | `web` |
| `a2a_client` | `a2a_peers` / `a2a_discover` / `a2a_call` | `a2a_client` |
| `cognition` | `cognition_*` | `cognition` |
| `worldgraph` | `world_*` | `worldgraph` |
| `workflow` | `workflow_*` | `workflow` |
| `mcp` | `mcp_<server>_<tool>` | `mcp_servers`（off 时不读配置、不连 server） |
| `todo` | `todo_write` / `todo_read` | 始终启用 |
| `processes` | `process_*` | 始终启用 |
| `kanban` | `kanban_*` + kanban summary | `kanban` |
| `coding_assist` | coding-assist middleware（写后 lint / read tracking / stale guard）+ LSP 导航工具（可选 `AGENT3_VERIFY=1` 加 `verify_project`） | `coding_assist` |
| `progress` | progress middleware（心跳 / 批处理提醒） | `progress`（`progress is not None`） |
| `steering` | steering middleware（运行中转向注入） | `steering`（`steering is not None`） |
| `loopguard` | loop guard middleware（连续重复工具调用拦截） | —（始终启用；`AGENT3_LOOP_GUARD=0` 由核心对象控制） |
| `trace` | trace middleware（最外层每 model/tool 调用 span；builtin-only `outermost` anchor） | —（始终启用） |
| `tool_search` | tool-search disclosure middleware（低频工具族藏到 `tool_search`/`call_tool` 后；`innermost` anchor） | `tool_search`（`AGENT3_TOOL_SEARCH` / substrate `tool_search=` 开关） |
| `budget` | turn budget middleware（每回合模型调用上限 + 汇总收尾；`budget` anchor） | —（始终启用） |
| `hooks` | workspace hooks middleware（`hooks.json` / 工作区插件 PreToolUse/PostToolUse；`hooks` anchor） | —（始终启用） |
| `paths` | virtual-path normalisation middleware（`/workspace/...` 与 host workspace 路径折叠；`paths` anchor） | —（始终启用） |
| `documents` | `read_document`（PDF/DOCX/PPTX/XLSX/文本 提取纯文本，支持 `max_chars`/`max_pages` 截断） | 默认注册；解析器懒加载，缺失时返回工具错误（安装 `agent3[documents]` 获得 PDF/Office 解析器） |
| `youtube` | `youtube_transcript`（YouTube URL/视频 ID → 字幕文本，支持语言偏好、时间戳前缀、字符截断） | 默认注册；`youtube-transcript-api` 懒加载，缺失时返回工具错误（安装 `agent3[youtube]`） |
| `skill_usage` | （仅注册 `PostToolUse` hook，不注册工具）监听 `read_file` 读取 `skills/<name>/SKILL.md` → 更新用户库 `.usage.json` 的 `used_count`/`last_used_at`/`state` | 默认加载；读取失败静默忽略，不影响工具调用 |
| `patch_tool` | `patch` | `coding_assist` |
| `clarify` | `clarify` | 始终启用（使用 `context["clarifier"]`） |
| `memory` | `memory_*` | `memory`（`memory_bank` 非空） |
| `code_exec` | `execute_code` | `code_exec`（且 `security != "strict"`） |
| `delegate` | `delegate_task` | `delegate`（`subagents` 开启） |

## 校验与自检

```bash
agent3 plugins list [--workspace DIR] [--json]
agent3 plugins check [--workspace DIR] [--load-installed] [--json]
agent3 plugins validate [PATH] [--json]
agent3 plugins install <dir|file.py|git-url> [--name NAME] [--force] [--enable] [--json]
agent3 plugins enable <name>
agent3 plugins disable <name>
agent3 plugins uninstall <name>
agent3 plugins update <name> [--json]
agent3 plugins retry-evicted [--no-update] [--json]
agent3 plugins rehash <name> [--json]
agent3 plugins scaffold <name> [--dir DIR] [--permissions tools,hooks] [--description TEXT]
agent3 plugins info <name> [--json]
```

- `list`：静态列出 builtin / workspace / installed 插件，不执行插件代码；
- `check`：加载 builtin 插件（所有 feature 关闭，避免网络/服务发现）确认 `register()` 可运行、来源为可信 builtin；同时校验 installed manifest（enabled 且 invalid 为错误）；`--load-installed` 会实际执行已启用 installed 插件的 `register()`（会运行插件代码），用于在下一次重启前发现权限缺失/入口异常，失败的 enabled 插件记为错误；`--workspace` 时同时调用静态校验；发现缺失或错误返回 1；
- `validate`：静态校验工作区 `plugin/*.py` + `hooks.json`，不执行插件代码；
- `install`：从本地目录、单个 `.py`、本地或 http(s) URL 的 `.zip`/`.tar.gz`/`.tgz` 归档或 git URL（浅克隆、不执行源内脚本）安装到 `$AGENT3_HOME/plugins/<name>/`；远程归档 30s 超时、下载上限 50MB；归档安全解包（拒绝 `..`/绝对路径/符号链接/非普通文件；最多 2000 文件 / 解压后 50MB；单顶层目录会自动下钻）；支持 `URL#subdir=plugins/hello` 形式安装 monorepo 子目录（也适用于本地目录与归档，必须是源内相对路径）；默认 **disabled**，`--enable` 可一次启用；拒绝与 builtin 同名；安装前静态校验 entry；
- `enable/disable`：修改 installed manifest 的 `enabled`（加载仍需 `AGENT3_INSTALLED_PLUGINS=1`）；
- `uninstall`：删除 installed 插件目录；
- `update`：按 manifest 记录的 `source` 重新安装，保留 `enabled` 状态；被更新禁用的插件在 update 成功后自动重新启用并清除记录；替换前把旧目录移入 `$AGENT3_HOME/plugins/.backups/<name>-<时间戳>/`（保留最近 3 份）；
- `retry-evicted`：重试被更新禁用（`plugins-disabled-by-update.json`）的插件：当前版本已兼容的直接启用，否则从记录的 `source` 重新安装（`--no-update` 只做本地兼容性恢复）；有仍 pending 的插件时返回 1；
- `rollback <name> [--backup NAME]`：从 `.backups/` 最近备份（或指定备份）原子恢复旧版本；当前版本先归档为 `<name>-<时间戳>-pre-rollback`，恢复前重新校验 manifest/digest，保留最近 3 份；
- `rehash`：在有意改动 installed 插件文件后重新计算并信任新的文件摘要（否则摘要不匹配会让插件被标记 invalid 并跳过加载）；
- `scaffold`：在 `<dir>/<name>/` 生成最小可用的插件包（`plugin.json` + `plugin.py` + `README.md`），默认权限 `tools`；随后可 `install` → `enable`；
- `info`：显示 manifest、启用状态与校验结果。

### 安装插件 manifest（`plugin.json`）

```json
{
  "name": "demo-plugin",
  "version": "0.1.0",
  "entry": "plugin.py",
  "description": "single-point capability",
  "permissions": ["tools", "hooks"],
  "requires_agent3": ">=0.262",
  "requires_python": ">=3.13",
  "enabled": false
}
```

- `name` 必须匹配 `[a-z0-9][a-z0-9_-]{0,63}`，且不能与 builtin 同名；
- `entry` 必须是插件目录内的相对路径（不能 `..` / 绝对路径）；
- `permissions` 必须是列表，允许值：`tools` / `hooks` / `middleware` / `shell_backends` / `prompt`；installed 插件在 `register()` 中调用未声明的注册方法会抛 `PermissionError`，插件被跳过并告警（fail-closed）；
- 可选 `requires_agent3` / `requires_python`：PEP 440 版本范围（如 `>=0.262`、`>=3.13`），安装/更新/启用/回滚时校验；enabled 插件在核心升级后变得不兼容时，网关启动（或 `plugins retry-evicted`）会把它置为 disabled、写入 `$AGENT3_HOME/plugins-disabled-by-update.json`（0600，含原因/原 enabled 状态/版本/重试次数）并继续启动；后续核心升级后本地恢复兼容会自动重新启用，插件发布兼容新版本时用 `plugins update` / `retry-evicted` 从源更新；手动 `plugins disable` 会清除该记录并停止重试；
- 安装只复制普通文件，拒绝符号链接；git 源只做浅克隆，不运行仓库脚本/hook；
- installed 插件属于 untrusted 层：`api.kind == "installed"`、`api.trusted == False`；
- 安装时会把插件文件树的 SHA-256 摘要写入 manifest `digest`（排除 `plugin.json` 与缓存文件）；`plugins enable/disable` 不改代码摘要；若插件文件被改动，`plugins check/info` 会报 `digest mismatch`，enabled 但 invalid 的插件会被 loader 跳过并告警。可用 `plugins update` 从源恢复，或有意改动后用 `plugins rehash <name>` 重新信任当前文件。

## 约束与易错点

- `register()` 中才做高成本初始化；先判 `api.workspace is None` 与 `api.feature_enabled(...)`；
- 不要在 `register()` 中发起网络请求或连接 MCP/外部服务；`mcp` 插件以 `feature_enabled("mcp_servers", default=False)` 为硬前置；
- 工作区插件不能 shadow builtin；插件工具重名时跳过并告警；
- 工具顺序会随插件文件名排序变化，测试请用集合 + 计数；
- `AGENT3_PLUGIN_TOOLS` 控制非 `default_on` 的插件工具；`default_on=True` 用于承接迁移前默认启用的工具族；
- 外部插件入口默认关闭，开启时必须同时配置 allowlist。
