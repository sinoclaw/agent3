# 技能系统

agent³ 的技能是 Hermes 兼容格式：一个目录带 `SKILL.md`（YAML frontmatter + markdown）和可选
的 `references/`、`scripts/`、`templates/`、`assets/`。

## 来源与优先级

```text
skills/                       内置技能（仓库根目录，Hermes 风格 bundled 源，当前 4 个）
~/.agent3/skills/             用户/迁移技能库（$AGENT3_SKILLS_DIR）
<session>/workspace/skills/   实际被 deepagents SkillsMiddleware 读取的工作区
```

- 新会话从仓库根 `skills/`（`DEFAULT_BUNDLED_SKILLS_DIR`，自 `self/skills` 迁移）seed 内置技能到工作区；`workspace_for` 每次访问还会把用户库
  **overlay** 进工作区。
- 同名时工作区已有文件（内置技能或 agent 改过的文件）优先，用户库不覆盖。
- 新安装的用户技能下一回合自动可见，无需重启网关；`/reload skills` 会重建技能索引。

## 分层与优先级（对齐 Hermes）

技能来源按覆盖优先级解析（工作区里 agent 改过的副本永远保留，不被任何层覆盖）：

```text
trusted project   <repo>/.agent3/skills、.hermes/skills 或 .agents/skills（仅信任仓库）
  > 用户库         ~/.agent3/skills
  > 内置           skills/（仓库根，seed 到工作区；wheel 为 share/agent3/skills）
  > create_dir     skills.create_dir（新/agent 创建技能目录）
  > external_dirs  共享只读目录（skills.external_dirs）
  > 会话工作区本地编辑（最高实际优先级，永不覆盖）
```

安装（`skills install` / `hub install` / `update`）与发布（`skills publish`）都会先跑 vendored Hermes `skills_guard v19` 扫描；安装策略对齐 Hermes `INSTALL_POLICY`：本地/hub 安装默认按 `community` 处理，`dangerous` 直接阻止（不会落盘/复制，`--force` 也不放行），`caution` 默认阻止、显式 `--force` 才允许；`trusted` 来源（URL/git 命中 Hermes `TRUSTED_REPOS`）的 `caution` 直接允许，`dangerous` 仍硬阻止；`update`/`update --all`/snapshot 重放只覆盖已有安装，不会用 `force` 绕过 caution 闸门；`skills snapshot import --force` 才显式允许 caution（dangerous 永不覆盖）。

### 信任分级与 `skills audit` 范围（对齐 Hermes）

用户库技能按 manifest 的 `origin`/`source` 归为四档（`library_entries()` 与 `skills audit --json` 的 `trust_level` 字段可见）：

```text
builtin        origin = hermes-bundled / bundled / official / builtin
trusted        origin/source 命中 Hermes TRUSTED_REPOS（openai/skills、anthropics/skills 等）
community      origin = hub:<tap> / remote / community / external，或 URL/git source
agent-created  origin = agent-created / curator / self-review
user-created   无 manifest（手工/历史同步），或其它本地来源
```

扫描策略与 Hermes 对齐：

- `skills audit` 的结构/凭据/重复检查覆盖全库；`skills_guard` 扫描只对 **community / trusted**（已安装的 hub 技能）执行
- `builtin`、`user-created`、`agent-created` 的 `guard_verdict` 为 `skipped`，不计入 guard 结果
- `--deep` 额外运行 Python AST 诊断，仅作 review 报告（guard 命中记为 warning，不会把 `ok` 置 false）
- 真正的安装闸门仍在 `install`/`hub install`/`publish`；agent 创建技能由 `skills.guard_agent_created` 单独控制（默认关）
- agent-created 守卫采用 Hermes 的 finding baseline：修改已有技能时只阻止**新增**的 critical finding，既有命中（例如历史文档示例）不因周围正常编辑反复拦截
- `skills audit --deep` 文本会输出 `skills_guard 扫描 N 个 / 跳过 M 个`
- `skills audit --json` 的 `summary.trust` 与 `skills report --json` 的 `trust` 给出信任层级分布；`skills report` 文本首部显示 `信任层级：...`
- 项目/只读层 guard 缓存按 `内容 hash + source + trust_level` 分文件，避免同一内容在不同信任级别间复用错误 verdict
- `skills inspect <name>` 的 JSON 与文本输出显示用户库技能的 `trust_level`；未安装且只读层也没有时，回退到已配置 tap 预览（`status=available`、`origin=hub:<tap>`，不安装）；inspect 输出新增 `locked` 字段并展示 disabled/revoked/locked/pinned 标记行（`flags:` / chatops `标记:`）；输出带 `preview`（SKILL.md 前 50 行）；registry tap 只做元数据预览（`files=[]`、`preview=""`，不下载内容，文本明确提示 install 后再读 SKILL.md）；chatops `/curator inspect` 在用户库未命中时同样回退 create / external / builtin 只读层（project 与 tap 预览仍走 CLI）
- `skills audit-log [--limit N] [--action X] [--skill NAME] [--verdict V] [--since ISO] [--until ISO] [--json]` 读取最近的安全审计行（新的在前，可在截断前按 action/技能名/verdict/时间区间（`--since` / `--until`，非法 ISO 值或 `until < since` 直接报错不静默返回空）过滤；流式读取只保留最近 N 条；文本输出在存在 `source` 时附 `source=<去敏来源>`，chatops 同格式；若匹配总数超过显示条数，文本/chatops 会提示匹配总数并给出 `--limit N` 取全量出口，`--json` 模式则把同样的截断提示写到 stderr（stdout 仍为合法 JSON））；`skills report` 的 JSON `audit`（`rows/blocked/invalid/actions/verdicts`）与文本「安全审计」「审计动作」「审计结论」行汇总全量有效行数、`BLOCKED` 数、损坏行数、各 action 计数与各 verdict 计数（流式计数，不截断；损坏行不静默消失）
- 安装/发布结果写入 `$AGENT3_HOME/skills-audit.jsonl`（JSONL，0600，best-effort；写失败会记 warning 日志而非静默丢弃）：`BLOCKED` / `INSTALL` / `UNINSTALL` / `RESTORE` / `PUBLISH` / `REVOKE` / `UNREVOKE` / `LOCK` / `UNLOCK` / `DISABLE` / `ENABLE` / `PIN` / `UNPIN`，字段 `ts/action/skill/source/trust_level/verdict/detail`（`BLOCKED` 的 verdict 含 scan verdict 或 `locked`/`revoked`）；URL 源只记录 scheme+host+path（去 query/userinfo），与 Hermes hub audit log 的 `BLOCKED`/`INSTALL` 行语义对齐；`agent3 doctor` 的 `skills.audit` 同时检查该文件权限，宽于 0600 会 warn 并提示 `chmod 600`

`agent3 skills config [--json]` 提供非交互的全层 enabled/disabled 视图；`agent3 skills config <name> on|off` 与 `disable`/`enable` 等价（Hermes 交互式 `skills config` TUI 的 CLI 对应）。

`skills.auto_load`（或 `AGENT3_SKILLS_AUTO_LOAD`）：列出的技能会把完整 SKILL.md 文本注入每个新会话的 system prompt（带 auto-loaded 重要提示，总预算 12000 字；缺失/disabled 名字跳过；`AGENT3_IGNORE_RULES=1` 时整体跳过）。

- `skills.template_vars`（默认开，`AGENT3_SKILLS_TEMPLATE_VARS`）：`auto_load` 技能正文中的 `${AGENT3_SKILL_DIR}` / `${HERMES_SKILL_DIR}` 会展开为技能根目录；`${AGENT3_SESSION_ID}` / `${HERMES_SESSION_ID}` 有会话上下文时展开，无则保留原样（同时作用于 `auto_load` prompt 与工作区 seed/overlay 的 `SKILL.md`，后者按目标技能目录与会话 id 展开并记录展开后的 seed hash）。

## Curator 运维、锁与审批（对齐 Hermes）

```text
agent3 skills curator status|pause|resume|run|usage|ledger|archive|list-archived
agent3 skills curator restore|pin|unpin|lock|unlock|backup|rollback
agent3 skills curator list-unmanaged|adopt|prune|purge
agent3 skills pending list|show|approve|reject
```

- `curator status --json` 含计数/生命周期、阈值（`stale_after_days`/`archive_after_days`/`archive_ttl_days`）、自动策展配置（`auto_enabled`/`interval_hours`/`min_idle_hours`）、备份配置（`backup_enabled`/`backup_keep`）、`pending`/`backups`/`last_backup`。
- `curator lock <name>` 写入内容锁：self-review 修改、安装/重装、archive/uninstall、prune、PreToolUse 文件与 execute 写操作都会拦截（`source=skill-lock`）。
- `skills.write_approval`（默认关）开启后 self-review / learn 的改动先暂存 `<library>/.skills_pending.json`（0600，最多 50 条），由 `skills pending approve|reject <id>` 或 chatops `/curator approve|reject <id>` 审批；审批/驳回写入 `.skill_ledger.jsonl`。
- `curator adopt/prune/purge/rollback` 默认 dry-run，`purge` 需 `--days N > 0` 且显式 `--apply`；`rollback` 无参数取最新备份（`list_library_backups()` 最新在前取 `rows[0]`），`--entry <ledger-id>` 可按条目恢复归档技能。
- 自动策展默认关；`curator.enabled` / `curator.interval_hours` / `curator.min_idle_hours` 从配置或 env 读取，网关 tick 还需无活跃回合且会话文件最近修改时间超过空闲窗口。
- 备份策略 `curator.backup.enabled`（默认 true）/ `curator.backup.keep`（默认 0 全留；>0 时创建备份后按 mtime 保留最新 N 份，仅删普通文件）。

### 与 Hermes curator 的剩余差异（截至 v0.256）

信任分级、按信任范围的 audit 扫描、trust-aware 安装策略、信任分布可观测、扫描缓存按 source+trust 分键、`update`/snapshot 不绕过 caution 闸门均已对齐（v0.204–v0.212）。安全审计流水（`skills-audit.jsonl`）、`audit-log` 过滤/来源展示、`skills report` 按动作分桶及 `doctor` 的 `skills.audit` 检查是 agent³ 在对齐面之上的扩展（v0.213–v0.256）。

- `curator.consolidate` 后台轮询已接入（`curator.consolidate` / `AGENT3_SKILL_CURATOR_CONSOLIDATE`，默认关）：开启后 curator tick 在有重复簇时做一次只读 LLM 审阅，摘要写入 curator state 的 `last_consolidate`；**只报告不改写技能**（自动改写需单独授权）。
- `curator.prune_builtins`（`curator.prune_builtins` / `AGENT3_CURATOR_PRUNE_BUILTINS`，默认关）：`agent3 skills curator prune-builtins [--apply]` 列出可清理的内置技能（保留 `self-modify` 等 essential）；`--apply` 要求开关已开启，写入 `skills.disabled` 并记 `DISABLE` 审计。
- `skills.template_vars` 已扩展到工作区 seed/overlay 的 `SKILL.md`（user / create / external / 内置 seed）：复制时按目标工作区技能目录和 session id 展开，seed 记录展开后的 hash；关闭开关后下次同步会重新落原文。`auto_load_skill_prompt()` 行为不变。

- **project 层**：从会话工作区向上找最近 `.git` 根；仅当根在
  `skills.trusted_project_dirs` 中且 `skills.project_discovery` 为真（默认 true）时加载。
  每个项目技能都经 `skill_guard` 静态扫描（内置 vendored Hermes `skills_guard v19` 规则集，
  含 134 条 threat patterns + credential 规则；缓存按内容 hash 放在
  `$AGENT3_HOME/cache/project_skill_scans/`，不写进仓库）；`dangerous` 直接隔离（不进入工作区），
  `caution` 仍加载；扫描器异常按 fail-closed 隔离。
- **external 层**：`skills.external_dirs`（或 `AGENT3_SKILLS_EXTERNAL_DIRS`，路径列表用 `:` 或 `,` 分隔）
  只读挂载，不参与 curator 自动维护；本地用户库同名优先；工作区缺文件时才补入。
- 项目层只在工作区副本是“未改动的低层 pristine 副本”时覆盖同名技能；agent 改过的副本永远保留。
- 命令：
  - `agent3 skills trust [path]` / `untrust [path]`：管理 `skills.trusted_project_dirs`
  - `agent3 skills list [--source all|local|user|builtin|create|external|project] [--enabled-only]`：默认显示 user / builtin / create / external / trust 项目的非隔离技能；`--source` 按层过滤，`--enabled-only` 隐藏 disabled；被 `skill_guard` 判 `dangerous` 的项目技能不进列表，名称汇总在 `tiers.project_quarantined`（JSON）
  - `agent3 skills inspect <name>`：用户库找不到时回退到只读层显示
  - `agent3 skills uninstall/update/...` 只作用于用户库；对 external/project/builtin 执行 `disable`/`enable` 会写入 config 的 `skills.disabled`（全层按名字屏蔽，工作区 pristine 副本会被移除，agent 改过的保留）
  - `skills.disabled` 也支持 `AGENT3_SKILLS_DISABLED`（`:`/`,` 分隔）

## 内置技能 opt-out / opt-in / 恢复

- `agent3 skills opt-out`：写 `$AGENT3_HOME/.no-bundled-skills`；之后新工作区只 seed 必需内置技能
  （`ESSENTIAL_SKILLS = {"self-modify"}`），其余内置技能不再 seed。
- `agent3 skills opt-out --remove --yes`：额外删除各已知会话工作区里 **byte-identical 且未修改** 的内置副本；
  用户改过的副本保留；不 `--yes` 时只预览并返回 1。
- `agent3 skills opt-in [--sync]`：删除 marker；`--sync` 立即给已知工作区补回缺失的内置技能。
- `agent3 skills reset <builtin-name> [--restore --yes]`：
  - 不带 `--restore`：把当前工作区副本作为新的 seed 基线（后续上游更新可覆盖）；
  - 带 `--restore --yes`：先把现有工作区副本归档到 `<workspace>/.agent3/skill_backups/<name>-reset-<ts>/`，
    再从 `skills/` 恢复并重写 seed。

## 来源追踪：manifest

用户库根目录的 `.manifest.json` 记录通过 `agent3 skills install` 安装的技能：

```json
{"version": 1, "skills": {"arxiv": {"hash": "…", "source": "…", "origin": "hermes-bundled"}}}
```

- `agent3 skills install <dir> [--origin LABEL]` 写入 manifest（`--target self` 不写）。
- `agent3 skills browse [--page N] [--limit N] [--tap NAME] [--json]` 分页浏览 tap 中的全部技能（对齐 Hermes browse）。
- `agent3 skills repair-official <name> [--restore --yes] [--workspace DIR] [--json]` 从仓库 `skills/` 补回缺失的工作区内置技能副本；`--restore` 先归档被改过的副本再恢复。
- `agent3 skills list-modified [--all] [--json]` 对比当前内容与安装时 hash：
  `clean` / `modified` / `missing`。
- `agent3 skills reset <name>` 清掉一个条目；下次安装会重新记录基线。

## 用户库更新传播

工作区使用 `.agent3/user_skills_seed.json` 记录每个用户技能文件的 seed hash，规则与
Hermes 的 bundled 同步语义对齐：

| 情况 | 行为 |
|---|---|
| 新技能 / 新文件 | 复制到工作区 |
| 工作区副本未被改过，用户库更新 | 更新工作区副本 |
| 工作区副本被 agent 改过 | 保留本地修改（记 `<edited>`），不再覆盖 |
| 工作区已有同名内置技能 / 无 seed 文件 | 不覆盖 |

## Hermes 官方内置技能盘点（43 个）

来源：`/usr/local/lib/hermes-agent/skills/`（与官方 main 的 43 个一致）。
统计：`direct 14` / `adapt 17` / `skip 12`。

- `direct`：未引用 Hermes 专属工具名，可直接使用（仍建议跑 `prompt-check`）。
- `adapt`：引用 `terminal` / `skill_view` / `search_files` / `browser_exec` 等，需要适配
  agent³ 工具名（`terminal→execute`、`search_files→grep/glob`、`skill_view→read_file`、
  `browser_exec→agent³ browser_*`、`cronjob→cron_add`、`HERMES_HOME→AGENT3_HOME`）。
- `skip`：依赖 macOS/Apple、外部 CLI、Hermes 运行时或特定 vault，暂不迁移。

### 当前迁移状态（2027-01-02）

已迁移 **41 / 43** 到用户库（`origin=hermes-bundled`，manifest 全部 clean）。

明确跳过 2 个：

```
  autonomous-ai-agents/hermes-agent
  productivity/teams-meeting-pipeline
```

原因：`hermes-agent` 是 Hermes 自身的 meta 技能；`teams-meeting-pipeline` 依赖
`hermes teams-pipeline` 运行时插件，agent³ 无对应运行面。

Apple 四个技能（`apple-notes` / `apple-reminders` / `findmy` / `imessage`）已适配并安装，
要求 macOS（`memo` / `remindctl` / `imsg` / `peekaboo` 等 CLI 由 Mac mini 侧提供）；
agent³ 在 Linux 主机上运行时需通过 Mac mini 本地或 SSH 执行。

| 技能 | 初始结论 | 迁移状态 | 需适配/备注 |
|---|---|---|---|
| `apple/apple-notes` | skip | 已迁移 | terminal |
| `apple/apple-reminders` | skip | 已迁移 | terminal |
| `apple/findmy` | skip | 已迁移 | terminal |
| `apple/imessage` | skip | 已迁移 | terminal |
| `autonomous-ai-agents/claude-code` | skip | 已迁移 | terminal |
| `autonomous-ai-agents/codex` | skip | 已迁移 | terminal |
| `autonomous-ai-agents/computer-use` | skip | 已迁移 | terminal |
| `autonomous-ai-agents/hermes-agent` | skip | 跳过 | terminal |
| `creative/architecture-diagram` | adapt | 已迁移 | skill_view |
| `creative/ascii-video` | adapt | 已迁移 | terminal |
| `creative/baoyu-infographic` | direct | 已迁移 | — |
| `creative/claude-design` | direct | 已迁移 | — |
| `creative/humanizer` | direct | 已迁移 | — |
| `creative/manim-video` | direct | 已迁移 | — |
| `creative/p5js` | adapt | 已迁移 | skill_view |
| `creative/popular-web-designs` | adapt | 已迁移 | terminal, browser_exec, skill_view |
| `creative/songwriting-and-ai-music` | direct | 已迁移 | — |
| `devops/sdlc-review` | adapt | 已迁移 | terminal, search_files |
| `email/email-inbox-triage` | direct | 已迁移 | — |
| `email/himalaya` | skip | 已迁移 | terminal |
| `media/youtube-content` | adapt | 已迁移 | terminal |
| `note-taking/obsidian` | skip | 已迁移 | terminal, search_files |
| `productivity/document-to-action-items` | direct | 已迁移 | — |
| `productivity/maps` | adapt | 已迁移 | terminal |
| `productivity/meeting-action-items` | direct | 已迁移 | — |
| `productivity/microsoft-office` | adapt | 已迁移 | terminal, skill_view |
| `productivity/pdf` | adapt | 已迁移 | terminal |
| `productivity/product-price-monitor` | adapt | 已迁移 | browser_exec |
| `productivity/teams-meeting-pipeline` | skip | 跳过 | terminal |
| `productivity/weekly-review-planning` | direct | 已迁移 | — |
| `research/arxiv` | direct | 已迁移 | — |
| `research/competitor-news-monitor` | direct | 已迁移 | — |
| `research/grounded-citations` | adapt | 已迁移 | terminal, browser_exec |
| `social-media/xurl` | skip | 已迁移 | — |
| `software-development/codebase-inspection` | direct | 已迁移 | — |
| `software-development/dogfood` | adapt | 已迁移 | browser_exec |
| `software-development/github` | direct | 已迁移 | — |
| `software-development/requesting-code-review` | adapt | 已迁移 | terminal |
| `software-development/simplify-code` | adapt | 已迁移 | terminal, search_files |
| `software-development/spike` | adapt | 已迁移 | terminal |
| `software-development/systematic-debugging` | adapt | 已迁移 | terminal, search_files |
| `software-development/test-driven-development` | adapt | 已迁移 | terminal |
| `web/blocked-page-recovery` | direct | 已迁移 | — |

## 适配规则

- `terminal→execute`；`execute` 只接受 `command` / `timeout`，原 `workdir` 写成
  `cd <dir> && ...`；原 `pty` / `background` 用 `tmux` 或 `process_start` 替代。
- `search_files→grep`/`glob`（Obsidian 改为 `glob(pattern, path)` / `grep(pattern, path)`）。
- `skill_view→read_file`，引用路径写成 `skills/<name>/references/...`。
- `browser_exec` 等 Hermes 浏览器 Python 助手改写为 agent³
  `browser_navigate` / `browser_snapshot` / `browser_click` / `browser_type` / `browser_eval` / `browser_screenshot`。
- `cronjob(action="create", ...)→cron_add(schedule=..., prompt=..., label=...)`。
- `HERMES_HOME→AGENT3_HOME`、`~/.hermes→~/.agent3`。
- 办公 / PDF 依赖：`agent3[documents]`；YouTube 依赖：`agent3[youtube]`；
  技能脚本使用 `AGENT3_PYTHON` 指向 agent³ 解释器。
