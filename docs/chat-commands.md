# 聊天命令参考

在 IM 里发 `/命令` 即可。命令分两类：

- **pre-lock 命令**（`/stop` `/pause` `/new` `/model` …）：在会话锁之前处理，**回合运行中也能用**；
- **普通消息**：拿会话锁，等上一个回合结束后再跑。

命令名大小写不敏感，多数带中文别名（如 `/新会话`）。权威表是 `src/agent3/channels/chatops.py` 的
`_COMMAND_WORDS`；下面的表按用途分组。

## 控制命令（kill switch，pre-lock）

| 命令 | 别名 | 说明 |
|---|---|---|
| `/stop [原因]` | `/停止` | 暂停（kill switch）+ 中止正在跑的回合 |
| `/pause [分钟] [原因]` | `/暂停` | 暂停网关工作（chat / cron / A2A），可带时长 |
| `/pause off` | — | 解除暂停（同 `/unpause`） |
| `/unpause` | `/恢复` | 解除暂停 |
| `/status` | `/状态` | 暂停状态、运行中回合、cron 等 |
| `/restart` | `/重启` | 回复送达后延后重启网关 |

## 会话与上下文

| 命令 | 别名 | 说明 |
|---|---|---|
| `/new` | `/新会话` | 归档当前对话并清空上下文、轮次计数归零 |
| `/compact` | `/compress` `/压缩` | 立即压缩历史（忽略阈值） |
| `/context` | `/ctx` `/上下文` | 看当前上下文构成（消息数 / 字节 / 摘要） |
| `/title <文本>` | `/标题` | 设置会话标题（`title.txt`） |
| `/save [文件]` | `/导出` | 导出会话到 `exports/`（0600） |
| `/undo [轮数]` | `/撤销` | 回退最近 N 轮（轮次计数同步） |
| `/discard` | `/丢弃` | 丢弃最近中断回合写进 transcript 的那一行 |
| `/branch [save 名\|list\|use 名\|delete 名]` | `/分支` | 会话分支快照：保存 / 列出 / 切换 / 删除 |
| `/resume [list\|search 词\|use 名]` | `/召回` | 召回历史会话（分支快照 + 归档对话）——注意：解除暂停用 `/pause off` |
| `/voice [on\|off\|tts\|status]` | `/语音` | 语音回复模式（on=仅语音、tts=文字+语音、off=纯文字） |
| `/footer [on\|off\|status]` | `/页脚` | 回复末尾追加 `🧭 模型 · 耗时 · tokens · 费用 · turn · tools` |
| `/personality [名字\|文本\|none]` | `/人格` | PERSONALITY.md 覆盖层 |

## 消息流

| 命令 | 别名 | 说明 |
|---|---|---|
| `/queue <文本>` | `/q` `/队列` | 忙时排队（最多 10 条，回合结束自动顺序执行） |
| `/steer <文本>` | `/s` `/纠正` | 显式把一条纠正注入当前回合 |
| `/btw <问题>` | `/旁问` | 绕开历史的单次模型调用（不进上下文） |
| `/retry` | `/重试` | 空闲时重发上一条用户消息；忙时拒绝 |
| `/busy [steer\|queue]` | `/忙时` | 忙时普通消息的处理方式（默认 steer=当纠正注入） |
| `/bg <提示词>` | `/后台` | 开独立会话 `<key>:bg-N` 后台跑一次，完成后推结果回本聊天 |
| `/agents` | `/tasks` `/任务` | 只读：运行中回合、cron、待审批、待回答 |

## 模型与费用

| 命令 | 别名 | 说明 |
|---|---|---|
| `/model [名字\|reset]` | `/模型` | 本会话覆盖模型（重建 substrate）；`reset` 回默认 |
| `/usage` | `/用量` | 本会话：模型 / 轮次 / tokens / 费用 / 记忆 bank |
| `/reasoning [off\|low\|medium\|high]` | `/推理` | 透传 `reasoning_effort`（需上游支持） |
| `/fast [on\|off]` | `/加速` | 透传 `service_tier=priority`（需上游支持） |
| `/moa <问题>` | `/集成` | 多模型提议 + 汇总（至少两个模型，多次计费） |

## 记忆与自改进

| 命令 | 别名 | 说明 |
|---|---|---|
| `/memory [查询词]` | `/记忆` | 只读查询 Hindsight 长期记忆 |
| `/refine` | `/提炼` | 立即触发一次自改进复盘（复用 self_review；后台线程执行） |
| `/learn <描述>` | `/学习` | 把描述变成一条技能（复用 self_review 的校验与审计） |
| `/plan <任务>` | `/计划` | 让模型生成 markdown 计划存 `.agent3/plans/`（不执行，计 tokens） |
| `/blueprint <任务>` | `/蓝图` | 生成自动化蓝图存 `.agent3/blueprints/`（不执行） |
| `/curator [status\|list\|check\|duplicates\|usage\|unmanaged\|inspect <name>\|archive <name>\|adopt [name...] [apply]\|prune [days] [apply]\|purge <days> [apply]\|curate [apply]\|pin\|unpin\|lock\|unlock\|pause\|resume\|restore\|list-archived\|pending\|approve <id>\|reject <id>\|ledger [N]\|audit-log [N] [ACTION] [--limit N] [--action X] [--skill NAME] [--verdict V] [--since ISO] [--until ISO]\|backup\|rollback [apply] [--entry <id>]\|run]` | `/技能维护` | 技能清单、单技能详情（`inspect`，预览前 8 行并指向 CLI 看完整）、生命周期统计（含 locked、最近 curate 时间、写入/创建闸门与安全审计计数）、检查/重复报告、用量/未纳管视图、单技能归档、adopt/prune/purge（默认 dry-run，加 apply 才写入）、curate 生命周期 sweep（默认 dry-run，阈值读配置）、pin/lock/restore、待审批改动与批准/拒绝、curator 台账、技能安全审计流水（`audit-log`）、备份与回滚（默认 dry-run；可用 ledger 条目）、暂停/恢复自动策展、归档列表；`run` 触发自改进复盘 |
| `/suggestions [list\|adopt N\|ignore N\|clear]` | `/建议` | 建议目录：采纳（建 cron）/ 忽略 / 清理 |
| `/init [说明]` | `/初始化` | 扫描工作区生成 AGENTS.md（一次模型调用） |
| `/autoprune [on [天数]\|off\|status]` | `/自动清理` | 下次启动清理旧会话 |
| `/reload skills` | `/重载` | 重新读取技能列表并让本会话下一回合重建 agent |

## 工作区与任务

| 命令 | 别名 | 说明 |
|---|---|---|
| `/goal [文本\|clear]` | `/目标` | 持久目标（`goal.json`，每轮注入并累计轮次） |
| `/loop <schedule> <提示词>` | `/循环` | 用 cron 建周期任务并绑定本会话/渠道 |
| `/kanban [list\|add\|show\|move\|done\|comment]` | `/看板` | 工作区任务板（`kanban.json`，零模型调用） |
| `/rollback [--all]` | `/回滚` | 回到本会话上一个检查点（默认保留疑似手改） |
| `/review [说明]` | `/审查` | 一次独立无上下文模型调用，审查最近对话 |
| `/approvals [N]` | `/审批` | 只读：最近的审批记录 |

## 其它

| 命令 | 别名 | 说明 |
|---|---|---|
| `/help` | `/帮助` | 命令列表 |
| `/version` | `/v` `/版本` | 版本信息 |

## 处理顺序（precedence）

入站处理顺序（`channels/gateway.py`）：

1. pairing 闸（未授权 → 回配对码）
2. 控制命令（`/stop` `/pause` `/unpause` `/status` `/restart`）
3. 聊天命令（`/new` `/model` `/usage` `/compact` …；需要模型的如 `/review` `/plan` `/moa` `/bg` `/learn` `/refine`
   由网关的 `_CHATOP_HANDLERS` 处理，其余走 `chatops.run_chat_op`）
4. clarify 应答、审批应答
5. steering（忙时的普通消息作为纠正） / 队列
6. 普通回合

忙时（会话锁被回合持有）第 1–5 步仍然生效，第 6 步等回合结束。
