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

来源：`/usr/local/lib/hermes-agent/skills/`（不是 `~/.hermes/skills` 的混合库）。
统计：`direct 14` / `adapt 17` / `skip 12`。

- `direct`：未引用 Hermes 专属工具名，可直接使用（仍建议跑 `prompt-check`）。
- `adapt`：引用 `terminal` / `skill_view` / `search_files` / `browser_exec` 等，需要适配
  agent³ 工具名（`terminal→execute`、`search_files→grep`、`skill_view→read_file`、
  `browser_exec→browser_eval`）。
- `skip`：依赖 macOS/Apple、外部 CLI、Hermes 运行时或特定 vault，暂不迁移。

| 技能 | 结论 | 需适配/备注 |
|---|---|---|
| `apple/apple-notes` | skip | terminal |
| `apple/apple-reminders` | skip | terminal |
| `apple/findmy` | skip | terminal |
| `apple/imessage` | skip | terminal |
| `autonomous-ai-agents/claude-code` | skip | terminal |
| `autonomous-ai-agents/codex` | skip | terminal |
| `autonomous-ai-agents/computer-use` | skip | terminal |
| `autonomous-ai-agents/hermes-agent` | skip | terminal |
| `creative/architecture-diagram` | adapt | skill_view |
| `creative/ascii-video` | adapt | terminal |
| `creative/baoyu-infographic` | direct | — |
| `creative/claude-design` | direct | — |
| `creative/humanizer` | direct | — |
| `creative/manim-video` | direct | — |
| `creative/p5js` | adapt | skill_view |
| `creative/popular-web-designs` | adapt | terminal, browser_exec, skill_view |
| `creative/songwriting-and-ai-music` | direct | — |
| `devops/sdlc-review` | adapt | terminal, search_files |
| `email/email-inbox-triage` | direct | — |
| `email/himalaya` | skip | terminal |
| `media/youtube-content` | adapt | terminal |
| `note-taking/obsidian` | skip | terminal, search_files |
| `productivity/document-to-action-items` | direct | — |
| `productivity/maps` | adapt | terminal |
| `productivity/meeting-action-items` | direct | — |
| `productivity/microsoft-office` | adapt | terminal, skill_view |
| `productivity/pdf` | adapt | terminal |
| `productivity/product-price-monitor` | adapt | browser_exec |
| `productivity/teams-meeting-pipeline` | skip | terminal |
| `productivity/weekly-review-planning` | direct | — |
| `research/arxiv` | direct | — |
| `research/competitor-news-monitor` | direct | — |
| `research/grounded-citations` | adapt | terminal, browser_exec |
| `social-media/xurl` | skip | — |
| `software-development/codebase-inspection` | direct | — |
| `software-development/dogfood` | adapt | browser_exec |
| `software-development/github` | direct | — |
| `software-development/requesting-code-review` | adapt | terminal |
| `software-development/simplify-code` | adapt | terminal, search_files |
| `software-development/spike` | adapt | terminal |
| `software-development/systematic-debugging` | adapt | terminal, search_files |
| `software-development/test-driven-development` | adapt | terminal |
| `web/blocked-page-recovery` | direct | — |

## 第一批迁移（2027-01-02，已安装到用户库）

`arxiv`、`codebase-inspection`、`document-to-action-items`、`meeting-action-items`、
`microsoft-office`、`pdf`、`systematic-debugging`、`test-driven-development`。

- 来源都是 Hermes 官方内置 `skills/`，manifest `origin=hermes-bundled`。
- 已做工具名/路径适配：`terminal→execute`、`search_files→grep`、`skill_view→read_file`、
  `browser_exec→browser_eval`；`web_extract(urls=[...])→web_extract(url=...)`；
  去掉 `delegate_task(toolsets=...)`；文档/PDF 技能改为使用 agent³ 自带的
  `agent3[documents]` 依赖（`AGENT3_PYTHON` 指向 agent³ 解释器）。
- 安装后的加载验证：`agent3 prompt-check` 通过、`agent3 skills search` 可见、工作区
  `skills/` 已包含。
