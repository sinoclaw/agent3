# agent³ — Harness² × deepagents

**定位**：比 Hermes 更强的智能体内核 = deepagents（LangChain 官方的 agent harness 库）
  作为运行时 + Harness²（Google 的递归 harness 优化器）自动优化它的 harness 文件
  （system prompt / skills / subagents / scripts / guardrails）。

命名：Harness²（平方）× 一个 agent = **agent³**（三次方）。

## 现状（2026-12-30）
- **评测 v1（简版，auto-graded）**：`evals/tasks/` 5 题（ledger-rules / rates-bugfix / intervals-bugfix /
  log-report / email-extract）+ `agent3 eval`；base(deepseek-flash) 实测 **5/5 全过**（258,762 tokens ≈ ¥0.29）
  → 现在是回归集，不是区分集（要 headroom 得再加難题）。
- **Hindsight 已接上**：本机 127.0.0.1:18899（systemd `agent3-hindsight.service`，PG16+pgvector 0.6.0 库
  `hindsight`，LLM=deepseek-flash，embeddings=ONNX multilingual-e5-small，reranker=rrf）；retain→recall
  实测通过（4 条中文记忆），deepagents agent 调 memory_recall 工具成功；`agent3 memory` CLI 可用。
- harness2 demo 已跑通：`harness2-demo --k 2` → 2 tasks, 0 failed, 28 executions, 32 editor calls。
  产出结构见 `/data/agent3/demo/`（base/systemprompt.md、LongTermMEMORY.md、guardrails.md、
  tool_descriptions/tool_guidance.md、scripts/summarize.py；runs 下有 selection.json 带
  experience{cue, lesson, evidence}）。
- deepagents 0.7.58 已装（`/data/envs/agent3` venv，**python3.14**；记忆服务用 `/data/envs/hindsight` 仍为独立 3.12 环境），`create_deep_agent(...)` 签名关键面：
  `system_prompt`, `tools`, `middleware`, `subagents`, `skills: list[str]`, `memory: list[str]`,
  `permissions`, `backend`, `interrupt_on`。
  → 这些正好映射成 Harness² 的 `SurfaceSpec`（always_on / skill_dir / subagent / scripts / plugin）。

## 网关产品层进度（2026-12-31，v0.22 – v0.24）
和 Hermes 对齐「IM 里的使用体验/可靠性」，这几版都在网关（不是 Harness² 主线）上做：

| 版本 | commit | 内容 | 验证状态 |
|---|---|---|---|
| v0.22.0 | `9fe2e08` | `--auto-approve-tools` 白名单（默认 `execute,process_start`）：白名单工具不再走聊天审批 | 线上实测（每轮 execute 均 allow） |
| v0.23.0 | `8f8d76b` | 延后自重启：`request_restart` 工具只排队，回复送出 / cron 推送 / A2A 响应写出后才 spawn 重启；`security.py` 拒绝 shell 里的网关自重启（`_is_self_restart`），引导用工具 | 线上实测（04:36 一次重启；`systemctl restart agent3-gateway` 被 DENY） |
| v0.24.0 | `0e6e34b` | live turn feedback：`core/progress.py` 心跳（`⏳ 正在处理——N 分钟，第 i/m 步，activity`，`AGENT3_HEARTBEAT_SECONDS` 默认 180，0 关闭）、`core/steering.py` 中途纠正（模型调用边界注入 `HumanMessage`，不杀回合）、`channels/notices.py` 停机/上线通知（`gateway_runs/lifecycle_chats.json` 3 天窗口最多 20 条 + `restart_pending.json` 标记）、SIGTERM/SIGINT 优雅停机 | 单测 11 项通过；心跳/steering 真机未触发（心跳需 >180s 的回合）；通知链路见下方 TODO |
| v0.25.0 | `15b30fa` | 稳定性补课：inflight write-ahead + 启动恢复被中断回合（transcript 行 + 聊天通知）、`AGENT3_TURN_TIMEOUT_SECONDS` 回合看门狗（模型/工具边界协作式中止）、回退模型带自己的凭据（env → Hermes `fallback_model` 块）、网关 `<config>.env` 文件 | 单测 18 项通过；回退模型 `deepseek-chat` 实测可用；崩溃恢复/看门狗待真机验证 |
| v0.26.0 | `f49cb29` | `agent3 doctor`（只读自诊断，`--live` 三个有界探针；`--config` 加载 `<yaml>.env`）；回退模型 env 覆盖不再继承 Hermes 块的端点/凭据 | `tests/test_doctor.py` 23 项 + `test_recovery.py` 20 项；本机 15 项检查 12 ok / 3 warn / 0 fail |
| v0.27.0 | `4bc617b` | 停止开关 `core/switch.py`（pause/resume + 熔断器）、聊天命令 `/pause /resume /status /stop`（pre-lock）、`TurnProgress.request_abort`/`TurnAborted` 协作式中止、`agent3 pause|resume` CLI、`doctor` 的 switch 检查 | `tests/test_switch.py` 44 项 + `test_doctor.py` 24 项；全套 471 → 472 项全绿；冒烟：CLI 暂停/doctor 显示/恢复 |
| v0.28.0 | `599a709` | 身份层：可选 SOUL.md / USER.md / MEMORY.md 身份块前插 system prompt（`core/identity.py`） | `tests/test_identity.py` |
| v0.28.1 | `bf0cb0a` | 回退模型提示：主模型失败、备用模型答完时，回复开头加 `🔄 主模型（…）调用失败，本轮由备用模型 … 回答。` 并写入 transcript | 单测 2 项；真机探针实测 |
| v0.28.2 | `1604dd1` | `gateway._fallback_substrate_for` 透传 `fallback_base_url/fallback_api_key`（此前丢掉 → 备用模型永远用主凭据，换 provider 或主 key 失效时根本救不了） | 单测 1 项；真机探针（主 key 故意错 + 回退 key 真）= `深层回退成功 + 🔄 前缀 + session.json model=deepseek-chat` |

已闭环（2026-12-31 04:56）：通知链路 `request_restart` → SIGTERM → 「网关正在重启」→ `restart_pending.json` → 起来 2s 后「已重新上线」→ 清除标记（journalctl `shutdown notice sent to 1 chat(s)` / `online notice sent to 1 chat(s)`）。

尚未验证 / 待办（网关侧）：
- ~~崩溃恢复真机~~ ✅ 05:34:39 `recovered 1 interrupted turn(s) from the previous run` + `interrupted-turn notice sent to 1 chat(s)`（探针在 `sessions/crashprobe01/inflight.json`，独立目录才不会被当回合 own 的 inflight 清掉）
- ~~回合看门狗真机~~ ✅ 05:39:07 / 05:40:48 `turn watchdog fired … timeout=90.0s`，聊天回 `⏱ 本回合已运行超过 1 分钟上限（AGENT3_TURN_TIMEOUT_SECONDS），我中止了这一轮。`
- ~~回退模型链线上触发~~ ✅ 进程内探针（bad primary key + real fallback key）`falling back to model deepseek-chat` + `🔄` 前缀
- ~~心跳真机触发~~ ✅ 05:32:51 等 `heartbeat session=… iteration=… activity=…`（临时 `AGENT3_HEARTBEAT_SECONDS=45`）
- ~~真机 steering~~ ✅ 05:36:17 / 05:40:00 `steering inbound session=… chars=13/5`
- 阈值已恢复默认：`AGENT3_TURN_TIMEOUT_SECONDS=1800`，`AGENT3_HEARTBEAT_SECONDS` 行已删（心跳 180s）
- `ruff format --check src tests` 有 112 个文件未格式化（非门禁；`ruff check` 全清）—— 待做
- 安装 metadata 版本滞后（`importlib.metadata.version("agent3")` = 0.16.0，editable 安装未重装；运行期 `agent3 --version` 读 `__init__.__version__` 已同步）—— 待做

## Harness² 需要补的三样东西（它的 SUBSTRATES 只有 oc/cx）

**状态（2026-12-31）**：1 已做（`core/substrate.py::DeepAgentsSubstrate`：surface/materialise/execute/read_trajectory/preflight，
`core/surface.py::DEEPAGENTS_SURFACE`）；2 部分（`bench/bench.py::Agent3LedgerAdapter` 3 题 demo，
`bench/evals.py::Agent3EvalAdapter` + `evals/tasks/` 5 题 auto-graded）；3 已做（v0.29.0 + v0.29.1：harness2 `CHANNELS` 加 `openai`，`resolve_channel_model` 接受裸模型 id；
`Proposer` 新增 `inprocess_runner` 注入点，`_openai` 直接委托它，缓存/重试/审计/并发/workspace 收割
全走 harness2 公共流程；`LlmProposer` 删掉 `call()` 覆写，只管在 `__post_init__` 里挂 runner；
`agent3 run` 传 `ChannelSpec("openai", <model>)`）。
阶段 0 全链路实测：`agent3 demo` → 3 tasks / 0 failed / 21 executions / 24 editor calls（零成本）。
1. `DeepAgentsSubstrate`（实现 `substrate/base.py` 协议）
   - `surface()` → SurfaceSpec（systemprompt.md、skills/、subagents/、scripts/、guardrails.md）
   - `materialise()` → 落成 deepagents 能读的 workspace（AGENTS.md/skills 目录）
   - `execute()` → `create_deep_agent(...)` 跑一个任务（sandbox 目录、限制工具）
   - `read_trajectory()` → 把 messages 渲染成 shared grammar
   - `preflight()` → 检查模型 key / 环境
2. `BenchmarkAdapter` + 评测集（20–30 题，含自动判分：pytest / 文件产物 / 状态断言；
   少量 LLM 判分题双模型交叉）
3. proposer channel：`harness2/core/spec.py` 的 `CHANNELS = ("claude_cli","opencode")` 写死了；
   加一个 OpenAI-compatible channel（指向 aimeld 的 /v1 或 deepseek key）

## 记忆层：Hindsight（2026-12-30 定）
- 仓库 `hindsightai/hindsight`（原 vectorize-io/hindsight），MIT，77,191 star / 9,332 fork，
  2025-10-30 建，2026-12-30 仍更新，324 open issues，论文 arXiv:2512.12818。
- 形态：`hindsight-api` 服务（Docker `images.hindsight.ai/hindsight:latest`，API 8888 / UI 9999；
  或 `pip install hindsight-api`；embedded `pg0` 不需外部 DB）+ `hindsight-client` SDK + MCP
  （`http://localhost:8888/mcp/{bank_id}/`）+ 70+ 集成。
- 与 agent³ 的接法：`pip install hindsight-langgraph` → `create_hindsight_tools(bank_id=...)`
  直接塞进 deepagents 的 `tools=`；或 graph nodes 自动注入/存储；或 "Memory Instructions" 预取。
  deepagents 是 LangChain/LangGraph 栈，正好对口。
- 与 Hermes 的接法：Hindsight 官方出了 Hermes memory-provider 插件
  （`hermes plugins install hindsight` + `hermes memory setup`）——同一套记忆后端可同时喂
  Hermes 与 agent³，做公平对比。
- 模型：`HINDSIGHT_API_LLM_PROVIDER` 支持 deepseek 与任意 OpenAI 兼容端点（可指 aimeld）；
  另有小模型（决策 0.8B / 重排 114M / 嵌入 112M）。
- 待验：真实抽取成本（每次 retain 调 LLM）、小模型下载/资源、benchmark 自报 vs 自测。
- 已验（v0.30.0）：bench 侧召回对比跑通 —— `agent3 memory-eval` 两臂同题（base 无 bank / memory 有 bank），
  3 题 0/3 → 3/3；seed 走 `tools/memory.seed_path`（每文件一个 memory item），实测每次 retain ≈3.8–4k tokens
  （Hindsight 自己的 LLM 抽取成本）。eval rollout 默认 hermetic（只给文件工具 + 记忆工具）。

## 分阶段
- **阶段 0（0 成本）**：demo ✅、deepagents ✅、写 DeepAgentsSubstrate 骨架 + 3 题 demo benchmark
  + deterministic proposer 跑通全链路（不调真模型）
- **阶段 1（需批预算）**：k=1，10 题，真模型（deepseek-v4.1-flash / kimi-k3.2-flash）。
  先跑 1 题测单题成本，再报预算（k=1 ≈ 1 base + 2 probe + 1 compose + judge ≈ 4–5× 单题）
- **阶段 2**：30 题三方对比：base deepagents vs Hermes(sinoclaw) vs agent³(refined harness)
  验收：agent³ 的 pass rate ≥ Hermes + X 点，且不回退；记录 manifest（code commit / model snapshot /
  dataset revision / prompt hash）
- **阶段 3**：若达标 → 固化 refined harness，打 `agent3` CLI（`agent3 -z <prompt>`），
  再考虑 gateway/记忆/多平台等产品层

## 风险 / 诚实边界
- deepagents 是 LangChain/LangGraph 栈，pin `<0.8`；体积与依赖不轻（`pip show` 已验证 0.7.58 可装）。
- Harness² 0 CI、2026-11-02 后无 commit；我们 fork 固定版本，不跟上游漂。
- "更强悍"只在选定任务集与选定模型上可测；Hermes 已有的 gateway/记忆/多平台等产品能力，
  agent³ 短期内没有，需要另做。
- 评测卫生：judge 用双模型 + 自动判分兜底，数据集与模型快照写 manifest。

## 全方位碾压验收矩阵（2026-12-30 草案，待逐项填实值）
| 维度 | 判据（怎么算赢） | agent³ 手段 | 现状 |
|---|---|---|---|
| 任务能力 | 固定 30 题评测集 pass rate > Hermes，且不回退 | Harness² 递归优化 harness（per-domain）+ 自建评测 | 未测（现 5 题回归集 base 5/5）；工具面：web_search/web_extract ✅、cron ✅、MCP(百度) ✅、browser(Playwright 10 个工具) ✅、A2A ✅、vision(收图/vision_analyze/回图) ✅、TTS(edge-tts) ✅、session_search/session_read ✅、generate_image(sensenova) ✅、system 安全模式 + QQ 聊天审批 ✅ |
| 成本效率 | 同题同模型 token/$ 更低 | Harness² 精简提示、decision 式延迟工具加载、缓存命中友好 | 未测 |
| 可复现/可审计 | 每次运行有 manifest（commit/模型快照/数据 revision/prompt hash）+ ledger | 自建（Harness² 缺，我们补） | 设计完毕 |
| 可靠性 | 失败重试/恢复/断点续跑 ≥ Hermes | deepagents middleware + 自建 ledger | 未测 |
| 记忆 | 长期记忆会话召回准确率 ≥ Hermes | **Hindsight**（hindsight-langgraph） | **召回对比已实测（v0.30.0，2026-12-31，deepseek-flash）**：`evals/tasks-memory/` 3 题（财年定义 / 退款结算规则 / 差旅餐补标准，规则只在记忆里、不在工作区）→ 无记忆 **0/3**、有记忆 **3/3**；prompt tokens 144,096→137,295（召回让 agent 不再瞎找）、wall 62.0s→18.1s，¥0.17 vs ¥0.15。一条命令复现：`agent3 memory-eval`（`--seed` 默认 `<tasks-dir>/_seed`）。与 Hermes 的横向对比未做 |
| 多平台 | 平台覆盖 ≥ Hermes | **octop-gateway**（MIT，10+ 平台） | **已接上**：gateway.py + `agent3 gateway`（dry-run + FakeChannel 实测）；真平台凭据未配 ；**重启不丢回复**（v0.23.0 延后自重启 + shell 自重启 DENY，线上实测）
| 扩展性 | skills/subagents/scripts/plugin 都能加 | Harness² 文件式 harness + 照 octop plugin.yaml 写 loader | **A2A v1.0 服务端已通**（Hermes a2a_call ↔ agent3，agent 经 A2A 自改源码+跑测试实测）； **skills 已通**：workspace `skills/<n>/SKILL.md` → deepagents SkillsMiddleware（实测模型列出 self-modify）；self harness 可被 agent 自改并下一轮 hot reload |
| 安全 | 沙箱默认开 + 权限/审批 + egress 限制 + PII/密钥防护 | deepagents permissions/interrupt_on/PII middleware + 参考 octop SecurityPolicy | **部分**：security.py 四档 + 逐段 shell 判定 + 聊天审批（fail-closed）已实测；**guard.py：工具输出/日志/事件/审批弹窗/记忆入库脱敏**（105 passed 单测 + 线上实测）；**egress.py：元数据地址永远拒 + AGENT3_EGRESS_ALLOW 主机白名单 + http.py/browser 接入 + system 模式网络命令需审批**；边界：真内核级 egress（nftables/namespace）未做、模型客户端直连不经 http.py |
| 观测 | 每次调用都有 trace/成本明细 | 自建 ledger + 与 Harness² 的 judge 分离 | **已做（v0.31.0）**：call 级 span trace（`infra/trace.py` + `core/tracing.py` middleware，最外层，每次模型调用/工具调用一行：耗时、tokens、cost、状态；压缩/wrap-up/恢复这三类旁路调用也记），外加 turn span、ledger `model_calls`、`agent3 trace --calls / --spans N`。实测 `agent3 ask` 3 llm + 3 tool spans ¥0.0230；eval 13 llm + 15 tool spans，`memory_save` 单次 1589ms 可见。未做：OpenTelemetry 导出、跨会话聚合看板 |
| 体验 | CLI/TUI/ACP/Web、会话管理、cron | 自建 CLI + Textual TUI / ACP / Web | **部分**：`ask`/`chat`/`cron`/`trace`/`tui`/`web` 全部实测（TUI 3.2s ¥0.0067、Web 真实浏览器 3s ¥0.0070 带截图）；Web 标准库零依赖（`/api/chat`+轮询状态+审批按钮+session 下拉，带 token 鉴权）；ACP 未做 ；**IM 体验（v0.24.0）**：长回合心跳 / 中途纠正 / 重启与上线通知（单测通过，真机待验）
| 生态 | 第三方插件/skill 可复用 | Hermes 技能（MIT?）兼容 + MCP 生态 | 后续 |

> 说明：能力/成本/可复现是**必须自己赢**的 3 层；平台/记忆/生态/体验是**可以借**的层
> （octop-gateway / Hindsight / MCP / Textual），不自己重写。
> Hermes 现有 CLI 命令 74 个（`hermes --help` 实测），产品功能面宽；"全方位"= 矩阵每行都要有
> 实测读数，不允许用"感觉"填。
