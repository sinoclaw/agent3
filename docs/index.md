# agent³

**agent³ = deepagents 运行时 × Harness² 递归 harness 优化器。**

deepagents 提供 agent 运行时（LangGraph 图、工具循环、middleware、subagents、skills）；
`third_party/harness2`（vendored Harness²） 负责**递归地优化这个 agent 自己的 harness 文件**
（system prompt / skills / subagents / scripts / guardrails）：提出改动 → 打分 → 选中 → 采纳。
两者相乘得到 `agent3` 一个内核，也就是名字里的「三次方」。

## 这个仓库里有什么

| 层 | 内容 | 代码 |
|---|---|---|
| agent 运行时 | deepagents agent：工具、middleware 栈、子代理、技能、记忆、压缩 | `src/agent3/core/substrate.py` |
| 会话引擎 | 一轮 = 一次 invoke + 预算/看门狗/持久化/账本；`agent3 ask / chat` | `src/agent3/core/turn_engine.py` |
| 模型接入 | provider/model 解析、凭据、原生 LangChain provider、回退模型 | `src/agent3/core/providers.py`、`core/llm.py` |
| 工具面 | 文件/shell/进程、web、browser、vision/TTS/STT/视频、MCP、A2A、cron、kanban、cognition、code exec | `src/agent3/tools/` |
| 安全 | 四档 `security` 模式、聊天审批、沙箱 unshare、egress、密钥/PII 护栏 | `src/agent3/core/security.py`、`guard.py`、`sandbox.py` |
| IM 网关 | octop-gateway 多平台（生产用 QQ）、聊天命令 40+、心跳/纠正/审批/配对 | `src/agent3/channels/` |
| 记忆 | Hindsight 长期记忆 + 回合后自动 retain + Hindsight sessions 会话记录 | `core/memory.py`、`infra/hindsight_sessions.py` |
| 编码能力 | 写入后 lint + shell linter + LSP 诊断、编码上下文、fuzzy patch、`delegate_task` | `core/coding_assist.py`、`coding_context.py`、`lsp_client.py` |
| 可观测 | call 级 trace span、ledger manifest、`agent3 trace/logs/usage/status` | `infra/trace.py`、`infra/ledger.py` |
| 工程门禁 | ruff + basedpyright + 依赖锁 + GitHub Actions CI/发布流水线 | `pyproject.toml`、`.github/workflows/` |

## 文档导航

- [快速开始](getting-started.md) — 装好、跑通 `ask` / `demo` / `doctor`
- [CLI 参考](cli.md) — 全部子命令
- [IM 网关](gateway.md) — QQ 接入、systemd 部署、可靠性行为
- [聊天命令](chat-commands.md) — 网关里能用的 40+ 条命令
- [Harness² 闭环与评测](harness2.md) — demo / run / eval / 自改进复盘
- [长期记忆与认知层](memory.md) — Hindsight、会话检索、cognition/world/workflow
- [编码能力](coding.md) — 反馈链、上下文、进程、`execute_code`、`delegate_task`
- [安全模型](security.md) — 四档模式、审批、沙箱、egress、凭据卫生
- [配置与环境变量](config.md) — 全部 `AGENT3_*` 旋钮
- [开发与发布](development.md) — 测试、类型门禁、依赖锁、tag 发布

## 状态

当前版本 **0.73.5**。详细进度、验收读数与路线见仓库根的 `PLAN.md`（能力矩阵逐项带实测读数）与 `CHANGELOG.md`。
