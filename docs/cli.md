# CLI 参考

所有子命令都能用 `agent3 <cmd> --help` 查看完整选项；下表按用途分组。

## Harness² 与评测

| 命令 | 作用 |
|---|---|
| `agent3 demo` | 阶段 0：零成本确定性闭环（proposer 不调模型），产出 base/refined harness 与判分 |
| `agent3 run` | 阶段 1：真模型的 harness 优化（**花钱**） |
| `agent3 eval` | 阶段 2：在 `evals/tasks/` 上跑 base rollout 并判分；`--harness DIR` 换执行用的 harness，`--base-harness DIR` 用 `self/` 这类真实 harness 当基线（否则基线是 4 行 eval prompt）；报告带 `manifest`（commit/dirty/python/model），脏工作区会标 not reproducible |
| `agent3 memory-eval` | 记忆召回对照（有/无 Hindsight bank 两臂同题） |
| `agent3 optimize [--base-harness DIR]` | **默认 `self/`**（真实线上 harness）；需要合成 4 行 eval prompt 时必须显式 `--eval-base` 且会告警不可 promote；`--base-harness` 缺 `systemprompt.md` 在开跑前直接报错（0 花费）。候选通过 adapter 的 `candidate_gate` 钩子在**选择阶段**就被过滤（promote 干跑 + 暂存树 `prompt-check` 失败者不进候选池，选择器不再为它们花钱；记录在被拒候选的 `gate_rejected`）；每行报告带 `promote_gate`；**全部候选 gate 失败时 repeat 立即中止**并返回非零（不再跑完 N 轮）；全满分题会在报告里标 `score_saturated` |
| `agent3 optimize --repeat N` | 同一轮 sweep 跑 N 次（各自 `repeat-r<i>` + 独立 library），写 `repeat.json`：每题 llm_calls 的 mean±sd、wins/ties/losses、精确符号检验 p、pass 次数与总花费；单样本的 run 间方差本身就等于小改动的影响 |
| `agent3 harness promote SRC [--task T\|--label L] [--to DIR] [--only GLOB] [--yes]` | 把优化出来的 harness **改动**（run 的 `base → chosen`）三方合并回活的 harness 树（默认 `self/`）：目标自己改过的文件变 conflict 不覆盖、新增技能/脚本是 add、上下文还在的分歧行做行锚定合并。默认干跑；先在暂存副本上跑 `prompt-check`，不过就拒写（exit 2，`--force` 强制）；`--yes` 先备份到 `~/.agent3/harness_backups/<name>-<ts>/` 再只写受影响的文件，重跑是 no-op；有未合并冲突 exit 1 |

## 模型与记忆

| 命令 | 作用 |
|---|---|
| `agent3 model list\|show\|set` | provider 列表 / 当前模型 / 设默认模型 |
| `agent3 memory recall\|save\|reflect <text> [--bank B] [--url U]` | Hindsight 长期记忆读写 |
| `agent3 sessions search\|reindex\|stats` | 会话检索（新写入走 Hindsight sessions）、重建旧 SQLite 索引、统计 |
| `agent3 sessions backfill [--session S] [--dry-run]` | 把 `transcript.jsonl` 里 Hindsight 会话缺的消息补回去（后台镜像 best-effort，丢了一轮没有别的修复路径）：按 `(role, 文本)` 比对、按顺序逐边补（某行只有 user 落了也补回 assistant），`--dry-run` 只列缺的行；重跑幂等 |

## 会话与运行

| 命令 | 作用 |
|---|---|
| `agent3 ask "..."` | 单轮：deepagents + harness + 记忆 |
| `agent3 chat` | 多轮交互（带 session 日志与压缩） |
| `agent3 tui` | 终端 UI（Textual） |
| `agent3 web` | 本地 Web UI（标准库 HTTP + 单页聊天） |
| `agent3 serve` | OpenAI 兼容 HTTP API（`/v1/chat/completions`、`/api/*`） |
| `agent3 acp` | ACP（编辑器客户端协议）服务 |
| `agent3 a2a` | A2A v1.0 服务（Agent Card + JSON-RPC） |
| `agent3 cron` | 定时任务管理（与 agent 的 cron 工具共用存储） |

## IM 网关

| 命令 | 作用 |
|---|---|
| `agent3 gateway` | 启动 IM 网关（octop-gateway：QQ / TG / Feishu / WeCom / …） |
| `agent3 pairing list\|approve\|add\|revoke` | 准入白名单管理 |
| `agent3 pause` / `agent3 resume` | 停止开关（网关 / cron / A2A 全部停或恢复） |
| `agent3 doctor` | 只读自诊断（可加 `--live` 做有界探针、`--ack <id>` 确认安全公告）；覆盖版本/入口/仓库/harness/LLM/回退/记忆/开关/定时/输出状态/A2A/磁盘/压缩/沙箱/依赖/插件/插件影子/技能库 tap/审计/审计权限/配置解析/TLS CA/外部工具/工具开关/MCP 安全/checkpoint 体积/网关 systemd/解释器/profiles；`gateway.state` 按 `inflight.json` 的 pid 存活判定「活回合」还是「遗留 marker」；`skills.audit` 报告技能审计行数/拦截数/损坏行数/文件权限（损坏行或权限宽于 0600 为 warn）；完整对照见 `docs/doctor-coverage.md` |
| `agent3 logs` | 看会话 `events.jsonl` |
| `agent3 trace` | 看 ledger（轮次、tokens、费用、工具调用），`--calls/--spans N` 看 call 级 span |
| `agent3 metrics` | 聚合看板：轮次健康度/延迟分位/费用/tokens/缓存命中率/模型分布/按渠道拆账（`by_channel`）/工具榜/生命周期事件（`--days`、`--reprice` 按 trace 实测命中率估算旧标价行的真实花费、`--json`） |
| `agent3 otel export\|status` | 把本地 ledger+trace 转成 OTLP/JSON span 推到 collector（`--dry-run`）；`status` 看端点与可导 span 数 |

## 运维与安全

| 命令 | 作用 |
|---|---|
| `agent3 status` | 只读状态：模型 / 暂停 / cron / 会话 / ledger / 今日用量 |
| `agent3 usage` | 按日 / 模型 / 会话的用量与费用 |
| `agent3 prompt-size` | 拆解 prompt 各段字节数（system prompt / 历史 / 目标 / 文件） |
| `agent3 backup` | 把 home(+runs) 打包为 zip + sha256 sidecar |
| `agent3 import` | 校验并恢复备份（冲突需 `--force`，支持 `--dry-run`） |
| `agent3 security scan` | OSV 依赖漏洞扫描（`--fail-on high`，缓存 0600） |
| `agent3 approvals review` | 聚合审批历史，给白名单建议（只读） |
| `agent3 skills browse [query] [--tap NAME] [--page N] [--limit N] [--refresh] [--json]` | 分页浏览配置 tap 的全部可用技能（对齐 Hermes browse） |
| `agent3 skills search\|install` | Hermes 格式技能搜索/安装（本地目录/`SKILL.md` URL/git URL + `#subdir=`；install 记录来源 manifest，`--origin` 标来源；安装/更新/发布前跑 skills_guard，dangerous 阻止） |
| `agent3 skills list [--source all\|local\|user\|builtin\|create\|external\|project] [--enabled-only]` | 列出技能（默认含 user / builtin / create / external / 非隔离 project 全层；`--source` 按层过滤，`--enabled-only` 隐藏 disabled/revoked/quarantined；文本与 JSON 标记 revoked/disabled/locked/pinned；被隔离的 project 技能在文本模式向 stderr 给出提示（JSON 见 `tiers.project_quarantined`））/ 查看单个技能详情 |
| `agent3 skills inspect <name>` | 查看单个技能详情（digest、来源、文件、状态标记 flags/locked；project 隔离返回 `status=quarantined`） |
| `agent3 skills trust\|untrust [path]` | 管理项目技能信任根（`skills.trusted_project_dirs`） |
| `agent3 skills config [name on\|off] [--json]` | 非交互版技能配置：列出 user/builtin/create/external/project 全层及 enabled/disabled（项目技能带 `quarantined` 标记，文本显示 `[blk]`）；带 name on/off 等同 toggle |
| `agent3 skills repair-official <name> [--restore --yes] [--workspace DIR] [--json]` | 对齐 Hermes repair-official：从仓库 `skills/` 补回缺失的内置技能工作区副本；`--restore`（需 `--yes`）先归档改过的副本再恢复（对齐 optional/official 恢复语义） |
| `agent3 skills install <src> --target create` | 安装到 `skills.create_dir`（未配置时返回 1；优先级在用户库之后、external 之前） |
| `agent3 skills disable\|enable <name>` | 用户库写入 `.disabled.json`；external/project/builtin 写入 config `skills.disabled`（全层屏蔽，下次覆盖/同步生效） |
| `agent3 skills opt-out [--remove --yes]` / `opt-in [--sync]` | 停止/恢复内置技能 seed；`--remove` 只删未修改的内置工作区副本 |
| `agent3 skills reset <builtin> [--restore --yes]` | 重置内置技能 seed 基线；`--restore` 归档现有副本后从内置源恢复 |
| `agent3 skills audit-log [--limit N] [--action X] [--skill NAME] [--verdict V] [--since ISO] [--until ISO] [--json]` | 查看最近技能安装/发布安全审计记录（BLOCKED/INSTALL/UNINSTALL/RESTORE/PUBLISH 等），可按 action、技能名、verdict 或时间区间（`--since` / `--until`，ISO 日期/时间）过滤 |
| `agent3 skills audit [name] [--deep]` | 静态审计：frontmatter/校验、凭据、符号链接、重复内容/相似名称；`--deep` 额外对 Python 文件做 AST 风险扫描并跑 vendored `skills_guard`（结果带 `guard_verdict`，critical 计 error；有 error 退出 1） |
| `agent3 skills disable\|enable <name>` | 写入 `.disabled.json`；disabled 技能被工作区 overlay 跳过，且会移除工作区中未改动的 pristine 副本（agent 改过的副本保留） |
| `agent3 skills diff <name> [--workspace DIR]` | 已安装技能与 manifest 记录的本地源做 unified diff；不是已安装技能但为内置技能时，对比内置源与各会话工作区副本（或 `--workspace` 指定） |
| `agent3 skills pin\|unpin <name>` | 固定/取消固定：pinned 技能不会被 curator 标记 stale 或归档 |
| `agent3 skills curate [--apply] [--stale-days N] [--archive-days N] [--json]` | 按使用记录走生命周期（默认 dry-run；`--apply` 才把超期技能移到 `.archive/<name>-curator-<ts>/`，只归档不删除，写 `.curator.jsonl`） |
| `agent3 skills pending list\|show <id>\|approve <id>\|reject <id> [--json]` | 待审批技能改动（`skills.write_approval` 开启时 self-review/learn 暂存至 `.skills_pending.json`；approve 复用完整校验/锁/守卫，reject 丢弃） |
| `agent3 skills curator status [--json]` | 技能维护状态：计数/生命周期/pinned/locked/disabled/revoked/paused、阈值、自动策展配置、待审批数、备份数与最近备份时间 |
| `agent3 skills curator prune-builtins [--apply] [--json]` | 列出/禁用内置技能（保留 essential `self-modify`；`--apply` 需 `curator.prune_builtins` 开启，写入 `skills.disabled` 并记审计） |
| `agent3 skills curator status\|pause\|resume\|run\|usage\|ledger\|archive\|list-archived\|restore\|pin\|unpin\|lock\|unlock\|backup\|rollback\|list-unmanaged\|adopt\|prune\|purge [--json]` | 对齐 Hermes curator 运维面：状态统计/暂停恢复/生命周期/usage/ledger/归档/恢复/pin/lock（锁定技能拒绝 self-review 改动、安装重装、归档卸载与工作区文件写入）/备份/回滚（`--entry <ledger-id>` 可按审计条目恢复归档）/未纳管/纳管/批量归档/显式清理（purge 需 `--days N --apply`） |
| `agent3 skills revoke\|unrevoke <name> [--reason ...]` / `revoked` | 撤销名单（`.revoked.json`，0600）：撤销后安装/更新被拒绝、overlay 跳过并移除工作区 pristine 副本、self-review 拒绝创建、audit 告警 |
| `agent3 skills inspect <name-or-tap/name> [--json]` | 查看已安装技能；未安装时回退只读层，最后从已配置 tap 预览（`status=available`，不安装；registry tap 仅元数据、`preview` 为空）；输出含 SKILL.md 前 50 行 `preview` |
| `agent3 skills snapshot export\|import <file>` | 导出/导入技能配置快照（仅元数据：name/source/origin/digest/disabled/pinned/state；import 按记录的源重装，revoked 技能报错跳过；`--force` 可放行 caution，dangerous 永不覆盖） |
| `agent3 skills tap add\|list\|remove` | 管理技能源：本地目录、`owner/repo`（GitHub）、git URL（浅克隆缓存到 `$AGENT3_HOME/skill_hub/taps/<tap>/`）、HTTP(S) registry JSON URL（`.json`；须 HTTPS，仅 localhost 允许 HTTP；响应 ≤512KB/15s，缓存到同目录缓存） |
| `agent3 skills hub search [query] [--tap NAME] [--limit N] [--refresh] [--json]` | 在已配置 tap 中搜索技能（dir/git 匹配 name/description/tags/body；registry 匹配 name/description/tags；git/registry 首次/refresh 拉取缓存，错误按 tap 报告） |
| `agent3 skills hub install <tap>/<skill> [--tap NAME] [--force] [--refresh] [--json]` | 从 tap 安装（`memo`：`tap/skill` 或 `skill@tap`；manifest origin=`hub:<tap>`，source 记录本地路径/git URL#subdir/registry 条目 source；registry 条目带 `digest` 时先校验技能摘要，不匹配拒绝安装；`file://` 来源被 registry 过滤） |
| `agent3 skills publish <skill_dir> --tap <tap> [--force] [--push]` | 本地目录 tap 直接写入 `tap/<skill-name>/`；git tap 需显式 `--push`（`GIT_TERMINAL_PROMPT=0`，克隆→提交→推送，使用环境 git 凭据，不处理/存储 token；无变更不提交） |
| `agent3 skills uninstall\|restore [name]` | 卸载归档到 `.archive/<name>-<ts>/` / 从归档恢复（可回滚） |
| `agent3 skills update <name>\|--all` | 按 manifest 记录的源重新安装（`--all` 逐个更新并汇总成功/跳过/失败；无源或失效源明确报错） |
| `agent3 skills check [name]` | 技能库健康检查：invalid / modified / unmanaged / missing source / revoked（有 error 退出 1） |
| `agent3 skills duplicates [--name-threshold N] [--desc-threshold N] [--include-ignored] [--json]` | 只读：近似重复簇与同主题簇（默认隐藏已记录为“刻意保留”的簇；`--include-ignored` 展示全部；不自动合并/删除） |
| `agent3 skills ignore-duplicates <name...> [--note TEXT] [--json]` | 记录已人工确认“都保留”的重复簇到 `.duplicate_ignores.json`（0600），之后 `duplicates`/`consolidate` 默认不再提示该簇；不删除任何技能 |
| `agent3 skills unignore-duplicates <name...> [--json]` | 移除上述忽略记录，恢复提示该簇 |
| `agent3 skills consolidate [--llm] [--include-ignored] [--json]` | `--llm` 额外调用一次配置模型做语义复核（只读建议，返回 tokens 与费用；不修改技能库）；默认规则打分；`--include-ignored` 连同已记录保留的簇一起看 | 只读：对每个近似重复簇给出保留/归档建议（pinned/usage/状态/support files/正文大小打分；附各技能描述、大小、文件数、描述与正文相似度，`recommendation=keep_both` 表示相似度低疑似误判，`review_merge` 需人工核对；分数接近或多 pinned 标 `需人工确认`）；不执行任何变更 |
| `agent3 skills outdated [name] [--json]` | 只读：按 manifest 源（HTTP(S) SKILL.md / git，含 `#subdir=`）重新拉取上游并比较摘要，报告 outdated/current/local_modified/error；用 `skills update <name>` 修复（本地目录源报 unsupported） |
| `agent3 skills backup [--output DIR] [--json]` | 把技能库（技能目录 + 元数据，不含 `.archive`/密钥状态文件）打包为 0600 `tar.gz`，默认 `<home>/skill_backups/` |
| `agent3 skills backups [--dir DIR] [--json]` | 列出技能库备份归档 |
| `agent3 skills verify-backup <archive> [--json]` | 只读校验备份：拒绝路径穿越/隐藏路径/软硬链接/非普通文件、未知根文件、缺 SKILL.md；≤2000 文件/≤50MB；不解压不执行 |
| `agent3 skills restore-backup <archive> [--apply] [--metadata] [--json]` | 默认 dry-run 仅校验并列出将恢复技能；`--apply` 先自动备份当前库，再按备份恢复技能（现有同名目录移入 `.archive/pre-restore-<ts>/`，不删除备份外的新技能），合并恢复技能的 manifest 条目；`--metadata` 额外还原 disabled/revoked/usage/curator/ignores 等元数据（0600） |
| `agent3 skills report [--dir DIR] [--output FILE] [--json]` | 只读技能库报告（生命周期、标记、检查、重复簇、curator 状态、备份）；`--output` 写 markdown 0600 |
| `agent3 skills list-modified [--bundled]\|reset` | 查看 manifest 跟踪技能是否被改（`--bundled` 列出被改过的内置技能工作区副本）/ 清除基线 |
| `agent3 plugins install` | 安装插件到 `$AGENT3_HOME/plugins/`（默认 disabled，支持本地目录/`.py`/zip/tar.gz/http(s) 归档 URL/git，支持 `#subdir=path`） |
| `agent3 plugins enable/disable/uninstall/info/update/rollback/rehash` | 管理 installed 插件清单与状态；update 按记录源重装并保留 enabled 与旧版备份；rollback 恢复最近备份（或 --backup 指定备份）；rehash 重新信任改动后的文件摘要 |
| `agent3 plugins retry-evicted` | 重试被更新禁用的不兼容插件（本地恢复兼容直接启用，否则从源更新）；`--no-update` 只做本地恢复 |
| `agent3 plugins scaffold <name>` | 生成最小插件包（plugin.json + plugin.py + README） |
| `agent3 plugins list` | 静态列出 builtin / workspace / installed 插件 |
| `agent3 plugins check` | 检查 builtin 插件可加载（feature 全关，安全无网络）+ 可选校验 workspace；`--load-installed` 预执行已启用 installed 插件确认权限/入口 |
| `agent3 plugins validate` | 静态校验工作区 `plugin/*.py` + `hooks.json` |
| `agent3 prompt-check [PATH…] [--json]` | 零成本 prompt 回归门：harness 必备段落/条款 + 技能表卫生（重复技能名、`skills/skills` 影子库、description ≤ 60 字）。默认查 `self/` + `~/.agent3/skills`；会话工作区每次访问会按 `.agent3/seed.json` 跟随 `self/` 升级（改过的文件不覆盖） |
| `agent3 profile list\|current\|show [name]\|create <name> [--clone\|--clone-all\|--clone-from SRC] [--clone-channels] [--sync-imports] [--memory-bank BANK] [--env-file FILE]\|use <name>\|delete <name> [-y] [--purge-memory]\|purge-identity <name>\|migrate-identity OLD NEW\|rename OLD NEW\|describe <name> [--text TEXT]\|alias <name> [--name A] [--remove]\|export <name> [-o FILE] [--with-secrets]\|import FILE [--name NAME]\|install SOURCE [--name NAME] [--alias] [--force] [-y]\|update NAME [--force-config] [-y]\|info NAME [--json]` | 隔离 agent3 home；管理 profile 生命周期、描述、alias、导出/导入与 distribution 安装/更新 |
| `agent3 import-agent [claude-code\|codex\|cursor] [--source DIR] [--dry-run] [--overwrite] [--yes]\|--sync [--dry-run]\|--status` | 导入外部 agent 的 instructions/skills/MCP；`--sync` 按 `import-sync.json` digest 只同步变化的源 |
| `agent3 upgrade check\|apply` | 从 git origin fast-forward 升级（脏树/领先时拒绝） |
| `agent3 completion bash\|zsh\|fish` | shell 补全脚本 |

## 常用选项速查

- `-p/--profile <name>`：全局 profile 选择（等价于 `AGENT3_PROFILE=<name>`；`default` 回到默认 home；可放在子命令前后）
- `--model provider/model`：一次性覆盖模型（`ask/chat/gateway` 都接受）
- `--security off|standard|strict|system`：工具策略档位（见 [安全模型](security.md)）
- `--output <dir>`：会话/账本输出目录（默认 `runs/gateway`）
- `--config <yaml>`：网关配置文件，同时加载 `<yaml>.env`
- `--no-pairing`：关闭 IM 配对闸；`--auto-approve` / `--auto-approve-tools`：放开审批

实现位置：`src/agent3/cli/*.py`（`agent.py` 负责 ask/chat/gateway/… 的主体注册）。

## 外部 agent 导入与同步

```bash
agent3 import-agent claude-code --source ~/.claude --dry-run   # 预览计划，不写文件
agent3 import-agent claude-code --yes                          # 导入到当前 profile
agent3 import-agent codex --yes
agent3 import-agent cursor --yes
agent3 import-agent --status                                   # 查看已注册的外部源
agent3 import-agent --sync                                      # 只同步 digest 变化的源（无需确认）
agent3 -p demo import-agent --sync                              # 同步指定 profile 的外部源
```

每导入一个源，会在当前 profile 根目录写 `import-sync.json`：

```json
{"version": 1, "agents": {"claude-code": {
  "source": "/root/.claude", "digest": "...", "last_import": 1760000000,
  "imported_skills": ["foo"], "imported_mcp": ["local"], "skill_digests": {"foo": "..."},
  "instructions_digest": "..."
}}}
```

- **文件去向**：instructions（`CLAUDE.md`、`AGENTS.md`、Codex `memories/*.md`、Cursor `rules/*.md|*.mdc`，去 Cursor frontmatter）同时写入 `imports/<agent>/instructions.md`（0600 provenance）并 retain 到 Hindsight bank（`document_id=import-agent-<agent>-instructions`，`update_mode=replace`）；skills 复制到 `skills/<agent>-imports/<name>/`（跳过符号链接、`.env`、credential 文件）；MCP server 合并到 `mcp.json` 的 `servers`（Secret-looking env/headers 会被剥离并在预览列出，例如 `mcp.local.env.API_TOKEN`）。
- **同步规则**：`--sync` 先比较规范化 digest；未变化直接跳过，不调用 Hindsight、不重写文件。credential 文件（`.credentials.json`/`auth.json`/`cli-config.json`）从不读取也不参与 digest。已导入 skill 若被用户本地修改，sync 保留本地版本并记录 `pending_conflicts`，需手动 `--sync --overwrite` 才覆盖。MCP 冲突默认跳过，`--overwrite` 替换。
- **profile 传递**：`profile create <name> --clone --sync-imports` 复制 `import-sync.json`；`--clone-all` 本身也复制；`profile delete` 随 profile 删除。外部源目录是绝对路径指针，profile 之间不共享文件。
- `--dry-run` 永远不写文件；`--sync` 无交互确认；其他导入在非交互环境未传 `--yes` 时只打印预览。

## 多 profile

`agent3` 支持 Hermes 风格的多 profile：每个 profile 是一套独立 home（`~/.agent3/profiles/<name>`）。

```bash
agent3 -p work gateway        # 等价的全局选择：agent3 --profile work ... / AGENT3_PROFILE=work
agent3 profile list
agent3 profile use work       # 写 <base>/active_profile；只影响新进程
agent3 profile use default    # 清除 active_profile，回到默认 home
agent3 profile create work --clone-from default
agent3 profile create work --clone-channels --clone-from default   # 同时复制 gateway.yaml（注意 bot token 冲突）
agent3 profile create work --clone --sync-imports                  # 同时复制 import-sync.json（外部源注册表）
agent3 profile create work --env-file /data/agent3/agent3-gateway.env  # 复制部署 env 并改写 memory bank
agent3 profile show work
agent3 profile rename work work2      # keeps memory_bank (identity preserved; previous_names recorded)
agent3 profile export work2 -o /data/backups/work2.tar.gz   # 默认脱敏凭据/token
agent3 profile export work2 -o /data/backups/work2-raw.tar.gz --with-secrets  # 保留凭据（谨慎）
agent3 profile import /data/backups/work2.tar.gz --name restored
agent3 profile delete work2 -y        # retires memory bank; recreate with same name is refused
agent3 profile purge-identity work2   # delete the retired Hindsight bank after delete
agent3 profile migrate-identity oldname work2   # legacy rename: clone old bank -> new bank (idempotent)
agent3 profile describe work --text "coding helper"   # description 写入 profile.yaml
agent3 profile alias work                             # 生成 ~/.agent3/bin/work 包装脚本
agent3 profile alias work --name wk --remove          # 删除 alias
agent3 profile install https://github.com/user/profile-dist -y   # git URL 或本地目录
agent3 profile install ./dist-dir --name demo --alias -y
agent3 profile info demo                             # 查看 distribution.yaml 清单与 env 缺失
agent3 profile update demo -y                        # 重拉 distribution，覆盖 dist-owned 文件
agent3 profile update demo --force-config -y         # 连 config.yaml 一起覆盖
```

隔离面：

- 自动跟随 profile home：`skills/`、`cron.json`、`config.yaml`、`providers.yaml`、`gateway.env`、`gateway.yaml`（作为默认网关配置）、`a2a_token`/`a2a_peers.json`、`webhook_token`、`mcp.json`、`browser_profile/`、`switch.json`、`models/`。
- 默认 `--output` 在 profile 下解析为 `<profile>/runs/<kind>`（gateway/ask/chat/a2a/web/tui/serve/acp）；显式 `--output` 仍可覆盖。默认 profile 保持旧的 `runs/<kind>`。
- `--memory-bank` 未显式指定时，named profile 使用 `profile.yaml` 的 `memory_bank`（默认 `agent3-<name>`）；`AGENT3_MEMORY_BANK` 或显式 flag 优先。默认 profile 保持旧行为（未配置则不启用记忆）。
- `profile create --clone` 复制 `config.yaml`、`providers.yaml`、`gateway.env`、`skills/` 与身份 markdown；`--clone-all` 额外复制用户状态；两者都**不复制** `gateway.yaml`（消息渠道 token）、`paired.json`、`approval_whitelist.json`、A2A/webhook token、cron、浏览器态和运行历史。`--sync-imports`（需配合 `--clone/--clone-from`，或 `--clone-all` 本身已复制）额外复制 `import-sync.json`，让新 profile 的 `agent3 -p <name> import-agent --sync` 继续从同一批外部 Claude Code/Codex/Cursor 源同步；不复制源 profile 的 config。
- 运行进程不会热切换：`profile use` 后重启对应网关；多个 profile 同时运行应各自使用独立 systemd 实例。
- 凭据：每个 profile 的 `.env` / `gateway.env` 在 multiplex 路由下作为独立 secret scope 使用，不合并进 `os.environ`；multiplex 模式下缺失 scope 的凭据读取 fail-closed；profile 自身缺 key 时不回退到共享 Hermes 配置或 launch 环境。
- `profile.yaml` 可配置该 profile 的终端/沙箱策略：`sandbox`、`sandbox_net`、`sandbox_rw`、`allow_paths`；只作用于该 profile 的上下文，未配置沿用进程级环境。
- **Profile distribution**：`install` 支持本地目录或 git URL（含 `github.com/...`、`https://`、`git@`、`file://`），读取根目录 `distribution.yaml`（`name`/`version`/`agent3_requires`/`author`/`license`/`env_requires`/`distribution_owned`，可加 `source`/`installed_at`）。只复制 dist-owned 路径（默认 `SOUL.md`、`config.yaml`、`mcp.json`、`skills`、`cron/jobs.json`、`cron.json`、`distribution.yaml`，另可选 `.env.template`/`.env.EXAMPLE`）；**永不复制** `.env`/`gateway.env`/`gateway.yaml`/`paired.json`/tokens/运行历史/符号链接，不执行源内任何脚本或 hook。`update` 重拉记录的 `source`，保留用户自己的文件、skills、`.env` 与 `config.yaml`（除非 `--force-config`）；`info` 显示清单、source、installed_at 和缺失 env 键（只显示键名，不读值）。
- `export` 默认对文本文件 scrub 凭据/token/secret/password（含 `https://user:pass@`、Bearer、私钥等），跳过符号链接，输出 0600 `.tar.gz`；`--with-secrets` 才保留原始凭据。`import` 拒绝路径穿越/符号链接/多顶层目录，并保留 `profile.yaml` 的 description 等元数据。
- 历史迁移：旧版本（<0.107.0）`rename` 会把 bank 从 `agent3-<old>` 改成 `agent3-<new>` 并遗留旧数据；`profile migrate-identity <old> <new>` 把旧 bank 克隆（含 sessions）到新 bank 并删除旧 bank，可重试、旧 bank 不存在时幂等成功；当前版本 rename 已是保留 bank，命令会报告 already preserved。
- 身份生命周期：`profile rename` 保留原 `memory_bank` 并记录 `previous_names`，记忆/会话不迁移不丢；旧 profile 名不能再次 `create` 使用同一 bank（`create` 检查现有 profile 与 retired 记录，可用 `--memory-bank` 指定未占用 bank）。`profile delete` 把 bank 记为 retired（`retired_banks.json` 0600），同名重建会拒绝，直到 `profile purge-identity <old>` 或 `delete --purge-memory` 在 Hindsight 中真正删掉该 bank；purge 失败保留 tombstone 以便重试。`profile import` 若源 bank 已被占用/retired 会自动改用 `agent3-<new>`。
- Hindsight 服务进程/数据目录默认**共享**（`127.0.0.1:18899` / `/data/hindsight`），不按 profile 起独立进程；隔离按逻辑边界：每个 profile 独立 `memory_bank`（默认 `agent3-<name>`）、独立 `runs/` 输出与 skills 目录，routed turn 的 recall/retain 与 Hindsight sessions 都绑定该 bank，`session_search` 默认不扫全局历史目录。不要手工让两个 profile 共用同一个 `memory_bank`。`gateway.yaml` 默认位于 `<profile>/gateway.yaml`，其 `<config>.env` 位于 `<profile>/gateway.env`。
- 单网关多 profile：`gateway.yaml` 顶层 `profile_routes:` 可按 `channel_id` / `channel_type` / `subject_id` / `chat_type` 把消息路由到不同 profile（详见 [网关](gateway.md)）；未命中走基础 profile。
