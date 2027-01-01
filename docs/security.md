# 安全模型

## 四档 `security` 模式（`core/security.py`）

| 档位 | 行为 |
|---|---|
| `off` | 不拦任何东西（本地实验用） |
| `standard` | shell 逐段判定；可疑命令 `ask`（走聊天审批）；工作区外路径受限 |
| `strict` | 可疑 / 写类命令直接 `DENY`；`execute_code` 等不注册 |
| `system` | 生产档：`systemctl` 等系统命令走专门的白/黑名单判定；网关自重启在 shell 里被拒（`_is_self_restart`，引导用 `request_restart`） |

判定在**每条 shell 分段**上做（`;` `&&` `|` 各自校验），不是只看第一个词。

## 执行档确认机制（safe / local / high）

`core/security.py::action_tier()` 把每次工具调用分成三档：

| 档位 | 例子 | 确认规则 |
|---|---|---|
| `safe` | `read_file` / `ls` / `grep` / `web_search` / `browser_navigate` | 直接放行（不触发审批） |
| `local` | `write_file` / `edit_file` / `execute` 普通命令 / `process_start` 普通后台命令 | 沿用现有审批；`execute`、`execute_code`、`process_start` 在白名单里可跳过聊天确认 |
| `high` | `git commit` / `git push`、`systemctl restart|stop|start|...`、`crontab` / `cron_add` / `cron_remove`、`delegate_task`、`request_restart`、`claude_code`、`computer_use`、写入配置/凭据文件（`*.env`、`agent3-gateway.yaml`、`config.yaml`、`.ssh/`、`/etc/` 等） | **每次单独确认**：不纳入 `--auto-approve-tools` 白名单，不提供“本会话同意 / 始终同意”，也不写入 `approval_whitelist.json` |

- 高风险卡片的标题是 `🔐 高风险操作需要你确认`，按钮只有 `仅本次同意` / `拒绝`
- 即使旧白名单、持久白名单或会话白名单里有 `execute`，高风险命令仍会弹卡片；即使回复 `/allow_all`，也只按“一次”处理且不记住
- **A2A 策略更严**：`--a2a-yes` 只自动批准 `safe` / `local` 的 `ask`；高风险操作一律拒绝，避免远端 peer 触发提交、推送、重启、定时任务或 delegate
- `--yes` 是操作员显式全自动模式（`auto_approve=True`）的最终开关；日常网关不要传 `--yes`，依赖默认白名单即可
- 高风险的判定覆盖 shell 分段、`bash -c` / `python -c` 嵌套命令，以及 `execute_code` 代码文本；`execute` 收到 `code` 而非 `command` 时会直接报错并提示改用 `execute_code(code=...)` 或 `execute(command=...)`
- **可选的仓库级预批准**：环境变量 `AGENT3_APPROVED_HIGH_RISK=git commit,git push` 把列出的高危 detail（精确或正则匹配，如 `git commit` / `git push`）在**聊天会话**里自动放行并记 `approval … auto=True`；默认留空 = 每次单独确认。A2A peer 永不继承这份预批准，其它高危动作（`systemctl`、`cron_add`、`delegate_task`、配置写入）也不在名单里就照旧弹卡
- **只读探查不发卡**：`grep` / `rg` / `cat` / `tail` / `head` / `journalctl` / `ps` / `ls` / `find`（无 `-exec`/`-delete`）/ `sed -n` / 只读 `git` / 只读 `systemctl` 等纯读命令，即使参数里提到 `systemctl restart`、`agent3-gateway.service` 也是数据不是动作，直接放行；含 `$(...)`、反引号、重定向、`-exec`、`xargs` 的仍然照旧判定。shell 分段现在按引号感知切分（`grep -E "a | b"` 不再被 `|` 切碎成假段）

## 审批

- 需要审批的工具调用发 QQ 交互卡片（普通操作四档：同意一次 / 本会话同意 / 始终同意 / 拒绝；高风险操作两档：仅本次同意 / 拒绝），也能回复 `/approve`、`/allow_tools`、`/allow_all`、`/deny`；pre-lock 应答，运行中也能答；超时 `AGENT3_APPROVAL_TIMEOUT` 自动拒绝
- “本会话同意”只在内存生效；“始终同意”持久化到 `<output>/approval_whitelist.json`（0600），重启后仍生效；高风险的“本会话 / 始终”请求会被降级为“仅本次”且不落盘
- `--auto-approve-tools`：默认 `execute,execute_code,process_start` 免审批（策略仍只跳过 `ask`，`deny` 不受影响；**高风险档永远不走白名单**）；`off` 则全部走审批
- 无通道的会话（A2A / cron）默认 **fail-closed**，除非显式 `--a2a-yes`（仅 safe/local）/ `--yes`（全自动）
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
