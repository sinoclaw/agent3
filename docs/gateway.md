# IM 网关（QQ 等）

`agent3 gateway` 通过 octop-gateway 把 agent 接到 IM 上：每个聊天一个会话（session key =
`<channel_id>:<subject_id>`），回合引擎、聊天命令、审批、配对、心跳都在网关进程里。

## 启动

```bash
agent3 gateway \
  --config gateway.yaml \
  --model deepseek-flash \
  --memory-bank agent3 \
  --output gateway_runs \
  --security system \
  --self-review \
  --a2a-port 9910 --a2a-yes
```

常用参数（`src/agent3/cli/serve.py` 的 `cmd_gateway`）：

| 参数 | 说明 |
|---|---|
| `--config <yaml>` | 渠道定义（`channels: [{type, id, config, tenant_id}]`），同时加载同目录 `<file>.yaml.env`；profile 模式下默认取 `<profile>/gateway.yaml`（env 为 `<profile>/gateway.env`） |
| `--output` | 会话/ledger 输出；默认 profile 为 `runs/gateway`，named profile 默认 `<profile>/runs/gateway` |
| `--model` / `--memory-bank` | 默认模型、Hindsight bank（有 bank 时默认开启回合后自动 retain，`--no-save-memory` 关）；named profile 未指定时默认 `agent3-<profile>` |
| `AGENT3_STREAM=1` | 回答 token 流式输出；QQ C2C 用 replace stream 原地更新同一气泡（心跳仅在首个 token 前发） |
| `--security off\|standard\|strict\|system` | 工具策略档位，生产用 `system`（见 [安全模型](security.md)） |
| `--self-review` / `--no-self-review` | 回合后自改进复盘（默认读 `AGENT3_SELF_REVIEW`，关） |
| `--pairing` / `--no-pairing` | 未授权聊天的配对闸（默认开） |
| `--auto-approve-tools` | 免聊天审批的工具白名单（默认 `execute,execute_code,process_start`，`off` 全部走审批）；只作用于 `safe`/`local` 档，**不会跳过 `high` 高危档**；“始终同意”的持久白名单在 `<output>/approval_whitelist.json` |
| `--yes` | 直接批准所有需要审批的动作（慎用） |
| `--allow-path` | shell 可访问的额外目录（可重复；默认 agent3 仓库根） |
| `--a2a-port` / `--a2a-yes` | 同进程挂 A2A 服务；A2A 会话没聊天渠道，`--a2a-yes` 只自动批准 safe/local 审批；高风险操作（commit/push/restart/cron/delegate/改配置凭据）对 A2A 一律拒绝 |
| `--webhook-port` | 同进程挂 `POST /webhook`（bearer token，见下） |
| `--workspace` | 所有会话共享一个工作区（默认每会话独立） |
| `--dry-run "文本"` | 不连平台，模拟一条入站消息跑一轮 |

## 渠道配置

`gateway.example.yaml` 就是模板：`type` 可选 `qq / telegram / weixin / feishu / dingtalk /
wecom / slack / discord / whatsapp / xiaoyi / yuanbao / mqtt`；`config` 的键就是该渠道的 Config 字段
（QQ：`app_id` / `token` / `secret`；Telegram：`bot_token`）。生产只用 QQ，其余渠道代码在位但未做实测验收。

## 部署 env 文件

`agent3 gateway --config <yaml>` 会读基线文件旁边的 `<yaml>.env`（如 `agent3-gateway.env`；
没有 `--config` 时读 `$AGENT3_HOME/gateway.env`）：`KEY=VALUE` 一行一个，**进程里已存在的环境变量优先**。
这样部署旋钮不用改 systemd unit：

```bash
# agent3-gateway.env
AGENT3_FALLBACK_MODEL=deepseek-chat
AGENT3_TURN_TIMEOUT_SECONDS=1800          # 空闲看门狗（Hermes agent.gateway_timeout）
# AGENT3_TURN_TIMEOUT_WARNING_SECONDS=900 # 空闲提醒（默认 900，Hermes gateway_timeout_warning）
```

## systemd

```ini
[Unit]
Description=agent3 IM gateway
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/agent3
Environment=PYTHONPATH=/opt/agent3/third_party/harness2
Environment=PATH=/opt/agent3/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=/opt/agent3/.venv/bin/agent3 gateway --config /opt/agent3/gateway.yaml --model deepseek-flash --output /opt/agent3/gateway_runs --security system
Restart=on-failure
RestartSec=5
KillMode=process

[Install]
WantedBy=multi-user.target
```

需要临时加参数（例如 `--self-review`）用 drop-in，而不是改 unit：

```bash
systemctl edit agent3-gateway      # 写入 /etc/systemd/system/agent3-gateway.service.d/*.conf
# [Service]
# ExecStart=
# ExecStart=/opt/agent3/.venv/bin/agent3 gateway ... --self-review
```

**不要**在 shell 里 `systemctl restart agent3-gateway`：那会杀掉正在跑的这一轮、把回复一起吞掉。
用 `request_restart` 工具（或聊天 `/restart`）：重启是排队的，回复送出之后才执行。`security.py` 会直接拒绝
shell 里的网关自重启。

## 运行时的可靠性行为

| 行为 | 机制 | 旋钮 |
|---|---|---|
| 延后自重启 | 只排队，回复/推送写出后才 spawn | `AGENT3_RESTART_DELAY`（默认 1.5s） |
| 崩溃续跑 | 每回合写 `sessions/<id>/inflight.json` + 图状态 `graph_state.pkl`（`durability=sync`，每个 super-step 落盘后才进下一步）。进程被 `kill -9`/OOM/重启打断后，下次启动 `recover_interrupted()` 把该回合标 `resumable`，网关 `resume_turn` 从 checkpoint 续跑：**已完成的模型/工具步不重跑**，被杀那一刻正在执行的那一步会重跑（at-least-once，副作用可能重复一次）；没有 checkpoint 才退回「上一回合中断」通知 | `AGENT3_TURN_CHECKPOINT`（默认 1，0 关）；`MAX_RESUME_ATTEMPTS` 防崩溃循环 |
| 心跳 | 长回合每隔 N 秒推 `⏳ 正在处理——N 分钟，第 i/m 步，activity` | `AGENT3_HEARTBEAT_SECONDS`（默认 180，0 关） |
| 空闲警告 | 回合空闲越过阈值提醒一次（不中止） | `AGENT3_TURN_TIMEOUT_WARNING_SECONDS`（默认 900） |
| 空闲看门狗 | **没有活动**超过阈值才在下一个模型/工具边界协作式中止 | `AGENT3_TURN_TIMEOUT_SECONDS`（默认 1800，0 关） |
| 中途纠正 | 运行中的聊天直接发消息 → 作为纠正注入正在跑的回合 | `/busy steer\|queue` |
| 回退模型 | 主模型 invoke 直接失败时换备用模型一次，回复带 `🔄` 前缀 | `AGENT3_FALLBACK_MODEL` 等 |
| 停止开关 | `/stop` 中止回合并暂停；`/pause` `[分钟]`；`/unpause` `/status` | `agent3 pause` / `agent3 resume` |
| 重启/上线通知 | SIGTERM 时提示 `⚠️ 网关正在重启…`，起来后 `♻️ 已重新上线` | `channels/notices.py` |
| 后台复盘通知 | 复盘在后台线程跑，结果作为**独立消息**推送（不塞进回复） | `--self-review` |

## 准入（pairing）

未授权私聊会收到一次性配对码（8 位，600s 有效）；你在 `paired.json`（0600）里批准后该聊天才算接入。

```bash
agent3 pairing list                 # 已配对聊天 + 待批准配对码
agent3 pairing approve <code>       # 批准聊天里显示的码
agent3 pairing add qq-main:USER_ID  # 直接白名单一个聊天
agent3 pairing revoke qq-main:USER_ID
```

`AGENT3_PAIRING_ALLOW` 可以给一个逗号分隔的白名单；配对文件坏掉时 fail-closed。

## 审批

`security` 模式 `system`/`standard` 下需要审批的动作会发交互卡片：普通操作四档（同意一次 / 本会话同意 / 始终同意 / 拒绝），
高风险操作（commit/push、服务重启、cron、delegate、改配置/凭据）只给“仅本次同意 / 拒绝”，每次单独确认；`--auto-approve-tools`
里的工具只在 safe/local 档直接放行，**不会跳过高危档**；如需让 commit/push 这类常用动作免卡片，可显式设置 `AGENT3_APPROVED_HIGH_RISK=git commit,git push`（只作用于聊天会话，A2A 不继承）。细节语义见 [安全模型](security.md)。

## 多 profile 路由（单网关）

`gateway.yaml` 顶层可声明 `profile_routes:`，让一个 gateway 进程按消息来源路由到不同 profile（每个 profile 独立 skills / sessions / ledger / cron / memory bank）：

```yaml
channels:
  - type: qq
    id: qq-main
    config: { ... }
profile_routes:
  - name: owner
    profile: work
    channel_id: qq-main
    subject_id: "<owner openid>"
    chat_type: direct
  - name: group
    profile: personal
    channel_id: qq-main
    chat_type: group
```

- 匹配字段（至少填一个，全部声明字段必须匹配）：

| 字段 | 语义（octop-gateway 映射） |
|---|---|
| `channel_id` / `channel_type` | octop channel id / channel type |
| `subject_id` / `chat_type` | 会话主语 id / `direct`/`group` 等 |
| `platform` | 别名：匹配 `channel_type`（Hermes 兼容） |
| `user_id` | `subject.metadata.sender_id`；direct 会话无 sender 时回退 `subject_id` |
| `chat_id` | 会话主语 id（thread 时也匹配 `metadata.parent_chat_id`） |
| `thread_id` / `guild_id` | `subject.metadata.thread_id` / `guild_id` |
| `enabled` | 默认 `true`；`false` 跳过该路由 |
| `bot_profile` | 仅匹配该 profile 专属 bot（未设置 = 默认/共享 bot；对应 Hermes 语义） |

- 数字 ID 自动转字符串；bool/float 直接报配置错误
- 按 specificity 取最具体的路由（Hermes 风格叠加权重：`user_id`/`subject_id` 16、`thread_id`/`chat_type` 8、`chat_id`/`channel_id` 4、`guild_id`/`platform`/`channel_type` 2）；先按配置顺序
- 未命中任何路由的消息使用基础（启动时）profile
- 路由到的 profile 必须已存在（`agent3 profile create <name>`），否则 gateway 启动直接失败
- 每个 profile 使用自己的用户态：skills、`runs/gateway`、cron、memory bank；配对闸沿用基础 profile 的 `paired.json`；审批白名单按各 profile 输出目录独立
- **profile 级 bot/adapter**：每个被路由到的 profile 若存在 `<profile>/gateway.yaml`，其中的 `channels` 会合并进当前 gateway；profile channel 必须显式写 `id`，且 channel id / bot token / secret 不得与已有 channel 重复（启动直接报错）。gateway 启动时会自动发现所有带 `gateway.yaml` 的 profile 并为它们构建 profile router（无需写 `profile_routes`）；该 channel 收到的消息按 channel id 固定路由到所属 profile，优先于 `profile_routes`
- **凭据作用域**：每个 routed profile 的 `.env` 与 `gateway.env` 解析为独立 secret map，绑定到 contextvar；不写入 `os.environ`。multiplex 模式下无 scope 的 credential 读取抛 `UnscopedSecretError`（fail-closed），profile scope 缺 key 时不会回退到 launch 进程环境，也会跳过共享 Hermes 配置的凭据回退
- 每个 routed turn / pre-lock / cron / resume 绑定 `profile_scope`：`agent3_home()`、浏览器 profile、`switch.json`、MCP 配置等按 profile 上下文解析；LLM/provider/vision/STT/video/image 等凭据读取走 secret scope
- **profile 级终端/沙箱策略**：`<profile>/profile.yaml` 支持：

```yaml
sandbox: true              # AGENT3_SANDBOX
sandbox_net: false         # AGENT3_SANDBOX_NET
sandbox_rw:                # AGENT3_SANDBOX_RW（list 或冒号分隔字符串）
  - /data/work
  - /tmp
allow_paths:               # 该 profile 的文件访问 allow_paths
  - /data/work
```

  这些 key 会作为 context-local env override 绑定到该 profile 的 turn/cron/resume；`sandbox_rw` 禁止包含 `/`；未配置时沿用进程级环境。
- **记忆/对话隔离边界**：Hindsight 服务进程与数据目录在单机部署下**共享**（`127.0.0.1:18899` / `/data/hindsight`），不为每个 profile 起独立进程——同一台机器/同一运维账号下物理隔离没有收益。隔离靠逻辑边界：每个 profile 使用自己的 `memory_bank`（默认 `agent3-<name>`，来自 `profile.yaml`），routed turn 的 recall/retain、Hindsight session append/search 全部显式带该 bank；本地 `runs/<kind>/sessions` 输出目录与 skills 目录也按 profile home 分开，`session_search` 默认不再扫描仓库全局 gateway/a2a 历史目录。不要手工把两个 profile 配成同一个 `memory_bank`，否则记忆会混。

## Webhook / A2A / HTTP

- `--webhook-port PORT`：`POST /webhook`，必填 bearer token（`~/.agent3/webhook_token`，缺失自动生成，0600），
  默认只绑回环。
- `--a2a-port 9910`：同进程 A2A 服务，Agent Card + JSON-RPC。
- **A2A per-peer tokens**：可在 `<home>/a2a_peer_tokens.json`（0600）配置：

```json
{"alice": "token-a", "bob": {"token": "token-b"}, "carol": {"token": "token-c", "profile": "work"}}
```

  也可用 `AGENT3_A2A_PEER_TOKENS`（内联 JSON，或指向文件路径）、`AGENT3_A2A_PEER_TOKENS_FILE`、`--peer-token-file`（独立 `agent3 a2a`）或 `--a2a-peer-token-file`（gateway 挂载）。token 必须非空且不同 peer 不可复用；重复或格式错误启动时 fail-closed 拒绝。旧的 `--token` / `a2a_token` 仍保留为 legacy shared token（无 peer 名）。认证后请求按 peer 隔离：会话 key 为 `a2a:<peer>:<contextId>`，`tasks/get` 只能读自己 peer 的任务；Agent Card 仍只声明 bearer。文件缺失时保持旧的单 token/无 token 行为。可选 `"profile": "<name>"` 把该 peer 的 A2A turn 路由到指定 profile 的 processor（记忆 bank、skills、sandbox/env、`a2a:<peer>:<contextId>` 会话都按该 profile 隔离）；gateway 启动时会为 peer 配置中引用的 profile 自动构建 profile router（无需写 `profile_routes`）；profile 不存在时启动打印警告、该 peer 任务失败返回，不静默回落 base。
- `agent3 serve`：OpenAI 兼容 `/v1/chat/completions`（含 SSE）与 `/api/*`；非回环必须有 token。
- `agent3 web`：单页 Web 聊天 UI。

## 观测

- `<output>/sessions/<id>/events.jsonl`：每个工具决策、chat 命令、看门狗、复盘、记忆等事件
- `<output>/sessions/<id>/trace.jsonl`：call 级 span（模型/工具耗时、tokens、cost）
- `<output>/ledger.jsonl`：每回合 manifest
- `agent3 logs` / `agent3 status` / `agent3 usage` / `agent3 trace --calls N`
