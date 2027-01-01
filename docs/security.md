# 安全模型

## 四档 `security` 模式（`core/security.py`）

| 档位 | 行为 |
|---|---|
| `off` | 不拦任何东西（本地实验用） |
| `standard` | shell 逐段判定；可疑命令 `ask`（走聊天审批）；工作区外路径受限 |
| `strict` | 可疑 / 写类命令直接 `DENY`；`execute_code` 等不注册 |
| `system` | 生产档：`systemctl` 等系统命令走专门的白/黑名单判定；网关自重启在 shell 里被拒（`_is_self_restart`，引导用 `request_restart`） |

判定在**每条 shell 分段**上做（`;` `&&` `|` 各自校验），不是只看第一个词。

## 审批

- 需要审批的工具调用发 QQ 交互卡片（四档：同意一次 / 本会话同意 / 始终同意 / 拒绝），也能回复 `/approve`、`/allow_tools`、`/allow_all`、`/deny`；pre-lock 应答，运行中也能答；超时 `AGENT3_APPROVAL_TIMEOUT` 自动拒绝
- “本会话同意”只在内存生效；“始终同意”持久化到 `<output>/approval_whitelist.json`（0600），重启后仍生效
- `--auto-approve-tools`：默认 `execute,execute_code,process_start` 免审批（策略仍只跳过 `ask`，`deny` 不受影响）；`off` 则全部走审批
- 无通道的会话（A2A / cron）默认 **fail-closed**，除非显式 `--a2a-yes` / `--yes`
- `agent3 approvals review`：只读聚合审批历史并给白名单建议（有拒绝/超时/无通道时不建议）

## 沙箱

`AGENT3_SANDBOX=1`：每条 `execute` 进 `unshare` 的用户/挂载/网络/pid/uts/ipc 命名空间；
`/` remount 只读，workspace 与 `AGENT3_SANDBOX_RW` 可写，HOME/TMPDIR 指向 workspace；
无 egress；userns 不可用则 **fail-closed**。限制：只读仍可见宿主文件系统、`/dev` 未屏蔽、
不改 nftables、生产默认关闭。

## 出站与内容护栏

- `core/egress.py`：拒绝对元数据地址/内网等不该去的目标，`AGENT3_EGRESS_ALLOW` 可放行
- `core/guard.py`：密钥/PII 脱敏（`redact_secrets` 用于 transcript、inflight 写前日志等），`AGENT3_GUARD_OUTPUT`
- 局限：模型客户端直连不经统一 http 层，没有内核级 egress 防火墙

## 准入与 HTTP 面

- IM 配对闸（`channels/pairing.py`）：未授权聊天回一次性码，`paired.json` 0600 原子写、每次入站重读；
  `AGENT3_PAIRING_ALLOW` 白名单；坏文件 fail-closed
- Webhook（`channels/webhook.py`）：`POST /webhook` 必填 bearer token（`~/.agent3/webhook_token`，0600，缺失自动生成）
- `agent3 serve`（`channels/serve.py`）：token 鉴权（`AGENT3_SERVE_TOKEN`），非回环无 token 拒绝启动；审批默认 fail-closed

## 供应链与凭据卫生

- `agent3 security scan --requirements requirements.lock.txt --fail-on high`：OSV 漏洞扫描（online + 本地缓存 0600）
- 密钥文件一律 0600；`.githooks/pre-commit` 跑 secret scan；`git remote write` 需要审批
- CI：ruff / basedpyright / pytest（覆盖率门槛 90%）/ OSV 扫描

## 威胁 → 控制 → 边界

| 威胁 | 现有控制 | 边界 / 未做 |
|---|---|---|
| 模型下危险 shell 命令 | 四档策略 + 分段判定 + 聊天审批 | 无内核级沙箱（除非 `AGENT3_SANDBOX=1`） |
| 提示注入让 agent 逃逸工作区 | `allow_paths` 限制、`security` 档 | 硬链接/软链接等边缘场景依赖 Python 层检查 |
| 数据外泄 | egress 目标拒绝、护栏脱敏 | 无统一出站代理（iron-proxy 后置） |
| 未授权的人连上机器人 | pairing 配对闸 | 群聊需人工 `pairing add` |
| 凭据泄漏进 transcript/日志 | `redact_secrets`、文件 0600、pre-commit 扫描 | 无 vault/外部密钥管理器集成 |
| 依赖漏洞 | OSV 扫描 + lockfile 校验 | 不做自动升级 PR |
