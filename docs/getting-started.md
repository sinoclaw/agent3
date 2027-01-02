# 快速开始

## 环境要求

- Python **≥ 3.13**（生产与 CI 都在 3.14 上跑）
- 记忆：Hindsight 内嵌部署（`agent3` 进程按需拉起 `hindsight-api` + pg0，默认 `127.0.0.1:18899`，无独立 systemd 服务）；octop-gateway（IM 网关，随 `gateway` extra 安装）

## 安装

### 一键安装

```bash
git clone <repo> && cd agent3
./scripts/install.sh            # 默认 extras + Chromium +（root 时）Hindsight runtime
./scripts/install.sh --minimal  # gateway + core provider extras
./scripts/install.sh --full     # 追加 claude/lsp/shell/cua
```

支持 `--no-browser`、`--no-hindsight`、`--service`（root 写 systemd unit）、`--dry-run`、
`--venv PATH`、`--home PATH`、`--python PATH`。脚本会创建 `<repo>/.venv`、准备
`~/.agent3`（0700，providers.yaml 模板 0600）并在结尾执行 `agent3 --version`。

### 手动安装

```bash
git clone <repo> && cd agent3
python -m venv .venv && . .venv/bin/activate
pip install -e ".[gateway,openai,providers,browser,vision,tts,tui,acp,cognition]"
agent3 --version
```

`hindsight-client` 属于核心依赖（长期记忆唯一权威是 Hindsight，不作为 optional extra）；`memory` extra 仅为旧安装命令保留空别名。
Hindsight 服务端运行时（`hindsight-api` + `pg0-embedded` + 本地 embedding/reranker 模型）不是 agent3 的 Python 包依赖，而是独立 runtime（当前 `/data/envs/hindsight` + `/data/hindsight`），安装/初始化时必须一并准备。

各 extra 的作用见 `pyproject.toml`：`gateway`(octop-gateway)、
`openai`(langchain-openai)、`providers`(langchain-openai/anthropic/google-genai 原生后端)、`claude`(claude-agent-sdk，自带 Claude Code CLI)、`browser`(playwright)、`vision`(pillow)、
`tts`(edge-tts)、`tui`(textual+rich)、`acp`、`cognition`(polycog-cognition)、`lsp`(basedpyright)。

## 模型与凭据

解析顺序（每个字段分别生效）：

1. 环境变量覆盖（`AGENT3_PROVIDER_<NAME>_BASE_URL|API_KEY|API_MODE`）
2. `~/.agent3/providers.yaml`（或 `$AGENT3_PROVIDERS_FILE`）
3. 共享 Hermes 配置 `~/.hermes/config.yaml` 的 `providers.<name>` 块
4. 内置默认（deepseek / openai / anthropic / gemini / openrouter / moonshot / groq / mistral / xai / zai）

```bash
agent3 model list            # 有哪些 provider / 模型
agent3 model show            # 当前默认模型与凭据来源
agent3 model set deepseek/deepseek-flash
```

模型规格写成 `provider/model`（如 `deepseek/deepseek-flash`、`openrouter/newspeed/ox-alpha`）。

## 跑三条命令

```bash
# 1) 零成本 Harness² 闭环（确定性 proposer，不花 API）
agent3 demo

# 2) 真实模型单轮
agent3 ask "用一句话解释 deepagents 是什么"

# 3) 只读自诊断（配置 / harness / 会话 / cron）
agent3 doctor
```

`agent3 demo` 会产出 base 与 refine 后的 harness、选中者与判分（`demo.json` 的 `score` 字段），
是验证「propose → edit → select → adopt → library → 判分」这条链路的最便宜方式。

## 家目录与状态

| 路径 | 内容 |
|---|---|
| `~/.agent3/`（`$AGENT3_HOME`） | 配置与状态：`providers.yaml`、`config.yaml`、`skills/`、`cron.json`、`mcp.json`、`webhook_token` |
| `<output>/sessions/<id>/` | 会话目录：`transcript.jsonl`、`messages.jsonl`、`events.jsonl`、`trace.jsonl`、`session.json`、checkpoints |
| `<output>/ledger.jsonl` | 每回合 manifest（模型/用量/费用/工具调用） |
| Hindsight sessions | 会话 user/assistant 记录与全文检索（`--memory-bank` 配置时；旧 `conversations.db` 已停写） |

`agent3 profile` 可以把一套隔离的 home 指到别处（`agent3 profile create work` 之类，见 `cli.md`）。

## 身份层

工作区里的 `SOUL.md` / `PERSONALITY.md` / `USER.md` 会在 system prompt 前面注入一个身份块（`core/identity.py`）；长期记忆走 Hindsight，没有 `MEMORY.md` 身份文件。
本仓库默认 harness 在 `self/`：`self/systemprompt.md`；仓库级内置技能源在 Hermes 风格的 `skills/<name>/SKILL.md`（`config.DEFAULT_BUNDLED_SKILLS_DIR`，wheel 安装后在 `share/agent3/skills`）。

## 下一步

- 想在 QQ / Telegram 等 IM 里用 → [IM 网关](gateway.md)、[聊天命令](chat-commands.md)
- 想调参数 → [配置与环境变量](config.md)
- 想改代码 → [开发与发布](development.md)
