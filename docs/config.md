# 配置与环境变量

## 配置文件位置

| 路径 | 内容 | 由谁读 |
|---|---|---|
| `~/.agent3/`（`$AGENT3_HOME`） | agent3 home：`providers.yaml`、`config.yaml`、`skills/`、`cron.json`、`mcp.json` | `infra/config.py` |
| `~/.agent3/providers.yaml`（`$AGENT3_PROVIDERS_FILE`） | provider 定义（base_url / anthropic_base_url / api_key / api_mode / 模型与价格表） | `core/providers.py` |
| `~/.agent3/config.yaml`（`$AGENT3_CONFIG_FILE`） | 持久化的默认模型等 | `core/providers.py` |
| `~/.hermes/config.yaml`（`$AGENT3_HERMES_CONFIG`） | 共享 Hermes 配置：`providers.<name>` 凭据、`fallback_model` 块 | `core/providers.py`、`infra/config.py` |
| `<gateway>.yaml` + `<gateway>.yaml.env` | 网关渠道定义 + 部署旋钮（`KEY=VALUE`） | `cli/serve.py`、`infra/config.py` |
| `$AGENT3_HOME/gateway.env` | 没有 `--config` 时读的网关 env 文件 | `infra/config.py` |

解析优先级（每个字段分别生效）：**环境变量** > `~/.agent3/providers.yaml` > Hermes
`providers.<name>` > 内置默认（`core/providers.py` 的 `BUILTINS`）。

## 环境变量

常用旋钮（完整清单：`grep -rho 'AGENT3_[A-Z0-9_]*' src/agent3 | sort -u`，定义位置见
`src/agent3/` 各模块的 `os.environ`/`config.env` 调用）。

### 模型与凭据

| 变量 | 默认 | 作用 |
|---|---|---|
| `AGENT3_MODEL` / `AGENT3_PROVIDER` | — | 默认模型 / provider |
| `AGENT3_LLM_BASE_URL` / `AGENT3_LLM_API_KEY` / `AGENT3_LLM_RETRIES` | — | 旧版直连配置（仍生效） |
| `AGENT3_PROVIDER_<NAME>_BASE_URL\|API_KEY\|API_MODE\|ANTHROPIC_BASE_URL` | — | 单 provider 覆盖（api_mode: openai / anthropic / gemini；`ANTHROPIC_BASE_URL` 供 `claude_code` 等 Anthropic-format 客户端使用） |
| `AGENT3_FALLBACK_MODEL` / `_BASE_URL` / `_API_KEY` | — | 回退模型：**只在模型/网络错误时**用一次（429/5xx/超时/连接）；本地异常（I/O、工具、校验）不切模型；402/401 且与主模型同端点/key 时直接失败。跳过原因记 `fallback_skipped` 事件 |
| `AGENT3_HERMES_CONFIG` / `AGENT3_HERMES_ENV` | `~/.hermes/config.yaml` | 共享 Hermes 配置路径 |

### 网关与交互

| 变量 | 默认 | 作用 |
|---|---|---|
| `AGENT3_HEARTBEAT_SECONDS` | 180 | 长回合心跳间隔（0 关） |
| `AGENT3_TURN_TIMEOUT_SECONDS` | 1800 | **空闲**看门狗（= Hermes `agent.gateway_timeout`；0 关） |
| `AGENT3_TURN_TIMEOUT_WARNING_SECONDS` | 900 | 空闲警告（只提醒一次；= Hermes `agent.gateway_timeout_warning`；0 关） |
| `AGENT3_APPROVAL_TIMEOUT` | — | 聊天审批等待秒数 |
| `AGENT3_CLARIFY_TIMEOUT` | 300 | `clarify` 提问等待秒数 |
| `AGENT3_PAIRING_ALLOW` / `AGENT3_PAIRING_TTL_SECONDS` | — / 600 | 配对白名单 / 配对码有效期 |
| `AGENT3_RESTART_DELAY` / `AGENT3_RESTART_UNIT` / `AGENT3_RESTART_DRY` | 1.5 / agent3-gateway / — | 延后自重启 |
| `AGENT3_WEBHOOK_TOKEN` / `AGENT3_WEBHOOK_TOKEN_FILE` | — / `~/.agent3/webhook_token` | webhook 鉴权 |
| `AGENT3_SERVE_TOKEN` / `AGENT3_WEB_TOKEN` | — | `serve` / `web` 的鉴权 |

### 回合、压缩与预算

| 变量 | 默认 | 作用 |
|---|---|---|
| `AGENT3_MAX_TURNS` | 90 | 每回合模型调用上限（预算中间件） |
| `AGENT3_RECURSION_LIMIT` | 600 | LangGraph tick 硬上限 |
| `AGENT3_COMPACT_CHARS` / `_KEEP` / `_TAIL_CHARS` / `_SUMMARY_CHARS` / `_CHUNK` | 见源码 | 历史压缩阈值 |
| `AGENT3_COMPACT_PROFILE` | `balanced` | 压缩档位 `balanced\|aggressive\|conservative` |
| `AGENT3_LOOP_GUARD` / `AGENT3_BREAKER_*` | 见源码 | 循环护栏 / 熔断器 |

### 可靠性与观测

| 变量 | 默认 | 作用 |
|---|---|---|
| `AGENT3_TURN_CHECKPOINT` | 开 | 把回合内图状态（每个 model/tool 步）落到 `<session>/graph_state.pkl`，崩溃/重启后可从断点续跑 |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` / `OTEL_EXPORTER_OTLP_ENDPOINT` / `AGENT3_OTEL_ENDPOINT` | — | OTLP 导出端点（`agent3 otel export` 或自动导出用） |
| `OTEL_EXPORTER_OTLP_HEADERS` | — | OTLP 请求头，`k=v,k2=v2` |
| `AGENT3_OTEL_EXPORT` | 0 | `1` = 每个回合结束后自动把该回合 span 推到 collector |

### 编码反馈链

| 变量 | 默认 | 作用 |
|---|---|---|
| `AGENT3_CODE_LINT` / `AGENT3_CODE_GUARDS` | 开 | 写入后进程内 lint / 读写防护 |
| `AGENT3_SHELL_LINT` / `AGENT3_SHELL_LINT_TIMEOUT` | 开 / 10 | 外部 linter |
| `AGENT3_LSP` / `AGENT3_LSP_SERVER` / `AGENT3_LSP_WARNINGS` | 开 / basedpyright / 关 | LSP 诊断层 |
| `AGENT3_VERIFY` | 关 | 为 1/true 时注册 `verify_project` 工具（只执行项目探测到的 verify 命令） |
| `AGENT3_EXEC_TIMEOUT_SECONDS` | 120 | `execute_code` 超时 |
| `AGENT3_DELEGATE_MAX_CONCURRENT` / `_MAX_DEPTH` / `_RECURSION_LIMIT` | 3 / 2 / 200 | `delegate_task` |

### 工具与安全

| 变量 | 默认 | 作用 |
|---|---|---|
| `AGENT3_SANDBOX` / `AGENT3_SANDBOX_RW` | 关 | unshare 沙箱 |
| `AGENT3_SHELL_BACKEND` | `local` | `execute` shell 后端；内置 `local` / `sandbox`，或工作区 `plugin/*.py` 通过 `api.register_shell_backend(name, factory)` 注册的名字；找不到/构建失败 fail-closed |
| `AGENT3_PLUGIN_TOOLS` | 关 | 允许插件（builtin/workspace/external）通过 `api.register_tool(tool)` 注册 LangChain 工具（重名跳过；默认关；`default_on=True` 的迁移工具如 browser 例外） |
| `AGENT3_EXTERNAL_PLUGINS` | 关 | 允许从 entry point group `agent3.plugins` 加载**外部插件**（仍需白名单；默认关） |
| `AGENT3_EXTERNAL_PLUGIN_ALLOWLIST` | 空 | 外部插件入口点名称白名单（逗号分隔；为空则一律不加载；不接受 `*`） |
| `AGENT3_EGRESS_ALLOW` / `AGENT3_GUARD_OUTPUT` | — | egress 放行 / 输出护栏 |
| `AGENT3_TOOL_SEARCH` | 开 | 低频工具按需加载（`tool_search` / `call_tool`） |
| `AGENT3_COMPUTER_USE` | 关 | 启用内置插件 `src/agent3/builtin_plugins/computer_use.py` 的 `computer_use` 工具（还需 `AGENT3_PLUGIN_TOOLS=1`；安全策略保持 strict DENY / standard+system ASK / off ALLOW） |
| `AGENT3_CLAUDE_CODE` | 关 | 启用内置插件 `claude_code`（还需 `AGENT3_PLUGIN_TOOLS=1`；依赖 `agent3[claude]`；strict DENY / standard·system ASK） |
| `AGENT3_CLAUDE_CODE_MODEL` | 默认模型 | `claude_code` 使用的 provider/model（默认 agent3 默认模型；DeepSeek 走 `https://api.deepseek.com/anthropic`） |
| `AGENT3_CLAUDE_CODE_BASE_URL` | — | 覆盖 Claude Code 的 `ANTHROPIC_BASE_URL`（必须 Anthropic Messages API 兼容） |
| `AGENT3_CLAUDE_CODE_ALLOWED_TOOLS` | `Read,Write,Edit,Bash` | Claude Code 自动允许的工具白名单（逗号/空格分隔） |
| `AGENT3_CLAUDE_CODE_PERMISSION_MODE` | `dontAsk` | `plan`/`default`/`acceptEdits`/`dontAsk`/`auto`；`bypassPermissions` 始终拒绝 |
| `AGENT3_CLAUDE_CODE_CLI` | — | 自定义 Claude Code CLI 路径（默认用 SDK 内置 CLI） |
| `AGENT3_CUA_SDK` | 开 | `computer_use` 优先用 `cua-driver` Python SDK；设 0 强制走 CLI（SDK 未装时自动回退 CLI） |
| `AGENT3_CUA_DRIVER` | — | cua-driver 可执行路径 |
| `AGENT3_BROWSER_PROFILE` / `AGENT3_BROWSER_EPHEMERAL` | — | 浏览器持久登录态 |
| `AGENT3_SELF_REVIEW` / `AGENT3_SELF_REVIEW_MAX_CHARS` | 关 | 自改进复盘 |
| `AGENT3_SKILL_DAILY_CREATES` | 3 | 自动复盘每天最多新建技能数（0 = 只允许 patch）；同名/近似重复 create 直接拒绝，写入 `.skill_ledger.jsonl` |
| `AGENT3_WORLD_CONTEXT` / `AGENT3_HOOK_EVENT` | — | world 上下文 / hook 事件名 |

### 存储与媒体服务

| 变量 | 默认 | 作用 |
|---|---|---|
| `AGENT3_HOME` / `AGENT3_PROFILE` / `AGENT3_WORKSPACE` / `AGENT3_SELF_DIR` | — | 家目录 / profile 名（`default` 回默认）/ 工作区 / harness 目录；`-p/--profile` 等价于 `AGENT3_PROFILE` |
| `AGENT3_BUNDLED_SKILLS_DIR` | `<repo>/skills` 或 `share/agent3/skills` | 仓库级内置技能源（Hermes 风格 `skills/`）；自定义 `AGENT3_SELF_DIR` 下若仍有 `skills/` 则优先兼容旧布局 |
| `AGENT3_CRON_FILE` / `AGENT3_PROCESS_FILE` / `AGENT3_SWITCH_FILE` / `AGENT3_MCP_CONFIG` | `~/.agent3/…` | 状态文件位置 |
| `AGENT3_MCP_OAUTH_STORE` | `$AGENT3_HOME/mcp_oauth.json` | MCP OAuth pending flow + 各 server token（0600，含 refresh_token） |
| `AGENT3_SKILLS_DIR` | — | 用户技能库 |
| `AGENT3_SKILLS_EXTERNAL_DIRS` | — | 只读外部技能目录，`:` 或 `,` 分隔（等价于 `config.yaml` 的 `skills.external_dirs`） |
| `AGENT3_TRUSTED_PROJECT_DIRS` | — | 受信任项目根，`:` 或 `,` 分隔（等价于 `skills.trusted_project_dirs`） |
| `AGENT3_SKILLS_PROJECT_DISCOVERY` | true | 是否允许项目本地技能加载（仍需信任根） |
| `AGENT3_SKILLS_DISABLED` | — | 全层屏蔽的技能名，`:` 或 `,` 分隔（等价于 `skills.disabled`） |
| `AGENT3_SKILLS_CREATE_DIR` | — | 存放新/agent 创建技能的目录（等价于 `skills.create_dir`） |
| `AGENT3_SKILLS_AUTO_LOAD` | — | 每个新会话完整注入的技能名，`:` 或 `,` 分隔（等价于 `skills.auto_load`） |
| `AGENT3_SKILLS_GUARD_AGENT_CREATED` | 关 | 为 1/true 时 self-review 创建/修改技能前跑 skills_guard，仅拒绝**新增** critical finding（已有 finding 作为 baseline 豁免；等价于 `skills.guard_agent_created`） |
| `AGENT3_SKILLS_TEMPLATE_VARS` | 开 | 自动加载技能正文时展开 `${AGENT3_SKILL_DIR}` / `${HERMES_SKILL_DIR}`（会话 ID 变量无会话上下文时保留原样）；等价于 `skills.template_vars` |
| `AGENT3_SKILLS_WRITE_APPROVAL` | 关 | 为 1/true 时 self-review / learn 的技能改动先暂存 `.skills_pending.json`，需 `skills pending approve` 才写入（等价于 `skills.write_approval`） |
| `AGENT3_SKILLS_INDEX_DESC_LIMIT` | 60 | 技能索引描述宽度，范围 60..1024（等价于 `skills.index_desc_limit`） |
| `AGENT3_CURATOR_STALE_DAYS` | 14 | curate 标记 stale 的空闲天数（等价于 `curator.stale_after_days`） |
| `AGENT3_SKILL_CURATOR` | 0 | 为 1/true 时启用后台自动策展（等价于 `curator.enabled`） |
| `AGENT3_SKILL_CURATOR_INTERVAL_HOURS` | 168 | 自动策展间隔小时，clamp 1..8760（等价于 `curator.interval_hours`） |
| `AGENT3_CURATOR_MIN_IDLE_HOURS` | 2 | 自动策展要求用户空闲小时数，clamp 0..8760（等价于 `curator.min_idle_hours`；0=不等待空闲） |
| `AGENT3_CURATOR_BACKUP_ENABLED` | 1 | 为 1/true 时 `curate --apply` 自动创建 pre-backup（等价于 `curator.backup.enabled`） |
| `AGENT3_CURATOR_BACKUP_KEEP` | 0 | 创建备份后保留最新 N 份（0=全部保留；等价于 `curator.backup.keep`） |
| `AGENT3_CURATOR_ARCHIVE_DAYS` | 30 | curate/prune 归档的空闲天数（等价于 `curator.archive_after_days`） |
| `AGENT3_CURATOR_ARCHIVE_TTL_DAYS` | 0 | 归档保留天数（0=永不过期；等价于 `curator.archive_ttl_days`） |
| `AGENT3_IGNORE_RULES` | 关 | 为 1/true 时跳过 `skills.auto_load` 注入 |
| `AGENT3_SESSIONS_ROOT` | cwd/gateway_runs 等 | 额外会话输出根（`opt-out --remove` / `opt-in --sync` / `reset` 扫描工作区用） |

| `AGENT3_MEMORY_BANK` / `AGENT3_HINDSIGHT_URL` / `AGENT3_HINDSIGHT_EMBEDDED` | — / — / `1` | Hindsight；named profile 未显式指定时默认 `agent3-<profile>`（`profile.yaml` 可覆盖），默认 profile 不自动启用；默认内嵌（`hindsight-api` + pg0，按需拉起），设 URL 可改用外部服务 |
| `AGENT3_HINDSIGHT_PAGE_WRITE` | `0` | 启用页面创建/更新/删除/文件夹工具（`AGENT3_HINDSIGHT_PAGE_CREATE` 旧名兼容） |
| `AGENT3_STREAM` | `0` | 开启模型 token streaming；QQ C2C 走 `MessageEvent.delta` + QQ replace stream 原地更新气泡 |
| `AGENT3_ACK_SECONDS` | `0` | 回合超过 N 秒仍无答案 token 时先推一条「收到，正在处理…」（默认关闭；按需开启） |
| `AGENT3_HEARTBEAT_SECONDS` | `180` | 长回合进度心跳间隔（生产设为 60 秒） |
| `AGENT3_BAIDU_SEARCH_API_KEY` / `AGENT3_VISION_*` / `AGENT3_STT_*` / `AGENT3_VIDEO_*` / `AGENT3_IMAGE_*` | — | web 搜索 / 视觉 / 语音转写 / 视频 / 生图端点 |
| `AGENT3_STT_BACKEND` | `auto` | 语音转写后端：`auto`（有 API 配置走 API，否则本地 faster-whisper）/ `api` / `local` |
| `AGENT3_STT_LOCAL_MODEL` / `_MODEL_DIR` / `_PROMPT` | `small` / `~/.agent3/models/faster-whisper` / 内置技术词提示 | 本地 faster-whisper 模型名或目录、下载缓存目录、`initial_prompt`（设 `off` 关闭） |
| `AGENT3_TTS_VOICE` | — | edge-tts 音色 |
| `AGENT3_PYTHON` | — | 技能脚本使用的 Python 解释器（未设时回退 `python3`；生产指向 agent³ venv） |
| `AGENT3_VENV` | 当前解释器的 `sys.prefix` | agent³ 的 venv 根目录（如 `/data/envs/agent3`），用于定位 `bin` 并加入 shell `allow_paths`；未设时依次回退 `AGENT3_PYTHON` 的父目录、当前 Python 的 `sys.prefix/bin` |
| `AGENT3_OSV_BASE_URL` / `AGENT3_OSV_CACHE` | — | OSV 扫描 |

注意：`opt-out` 的 marker 在 `$AGENT3_HOME/.no-bundled-skills`；`ESSENTIAL_SKILLS` 为 `self-modify`。

config.yaml 示例：

```yaml
skills:
  external_dirs: ["~/.agents/skills", "/shared/team-skills"]
  project_discovery: true
  trusted_project_dirs: ["/data/agent3"]
  disabled: ["some-mounted-skill"]
  create_dir: "~/.agent3/created-skills"
  auto_load: ["working-memory"]
  guard_agent_created: true
  write_approval: false
  template_vars: true
  index_desc_limit: 60

curator:
  enabled: false
  interval_hours: 168
  min_idle_hours: 2
  backup:
    enabled: true
    keep: 0
  stale_after_days: 14
  archive_after_days: 30
  archive_ttl_days: 0
```

## 网关 env 文件示例

```bash
# agent3-gateway.env（与 gateway.yaml 同目录，gitignore）
AGENT3_FALLBACK_MODEL=deepseek-chat
AGENT3_TURN_TIMEOUT_SECONDS=1800
# AGENT3_TURN_TIMEOUT_WARNING_SECONDS=900
# AGENT3_HEARTBEAT_SECONDS=180
```
