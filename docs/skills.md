# 技能系统

agent³ 的技能是 Hermes 兼容格式：一个目录带 `SKILL.md`（YAML frontmatter + markdown）和可选
的 `references/`、`scripts/`、`templates/`、`assets/`。

## 来源与优先级

```text
self/skills/                  内置技能（随 harness 发布，当前 4 个）
~/.agent3/skills/             用户/迁移技能库（$AGENT3_SKILLS_DIR）
<session>/workspace/skills/   实际被 deepagents SkillsMiddleware 读取的工作区
```

- 新会话从 `self/skills/` seed 内置技能到工作区；`workspace_for` 每次访问还会把用户库
  **overlay** 进工作区。
- 同名时工作区已有文件（内置技能或 agent 改过的文件）优先，用户库不覆盖。
- 新安装的用户技能下一回合自动可见，无需重启网关；`/reload skills` 会重建技能索引。

## 来源追踪：manifest

用户库根目录的 `.manifest.json` 记录通过 `agent3 skills install` 安装的技能：

```json
{"version": 1, "skills": {"arxiv": {"hash": "…", "source": "…", "origin": "hermes-bundled"}}}
```

- `agent3 skills install <dir> [--origin LABEL]` 写入 manifest（`--target self` 不写）。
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

已迁移 **37 / 43** 到用户库（`origin=hermes-bundled`，manifest 全部 clean）：

- 第一批 8 个：`arxiv`、`codebase-inspection`、`document-to-action-items`、
  `meeting-action-items`、`microsoft-office`、`pdf`、`systematic-debugging`、
  `test-driven-development`。
- 第二批 29 个：其余官方内置中可适配的 Linux 技能（含 creative、devops、email、
  media、productivity、research、software-development、web、note-taking，以及
  claude-code / codex / computer-use / himalaya / xurl 的 CLI/桌面技能）。

明确跳过 6 个（平台或运行时依赖，不在 Linux agent³ 中安装）：

```
  apple/apple-notes
  apple/apple-reminders
  apple/findmy
  apple/imessage
  autonomous-ai-agents/hermes-agent
  productivity/teams-meeting-pipeline
```

| 技能 | 初始结论 | 迁移状态 | 需适配/备注 |
|---|---|---|---|
| `apple/apple-notes` | skip | 跳过 | terminal |
| `apple/apple-reminders` | skip | 跳过 | terminal |
| `apple/findmy` | skip | 跳过 | terminal |
| `apple/imessage` | skip | 跳过 | terminal |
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
