# 长期记忆与认知层

## Hindsight 长期记忆

`agent3` 用 Hindsight（Postgres + pgvector，本地 `127.0.0.1:18899`，启动脚本 `scripts/hindsight_up.sh`，
systemd `agent3-hindsight.service`）做跨会话长期记忆。

```bash
agent3 memory recall "差旅餐补标准"  --bank agent3
agent3 memory save   "退款结算规则：…" --bank agent3
agent3 memory reflect "我们之前定过什么规则" --bank agent3
```

- 网关/对话启动时给 `--memory-bank <bank>`：回合前按用户输入 recall 并注入上下文，
  回合后**自动 retain** 本回合摘要（`--no-save-memory` 关）。
- agent 侧工具：`memory_recall(query)`、`memory_save(content)`、`memory_reflect(query)`、`memory_list(query, limit)`。
- 召回对照评测：`agent3 memory-eval`（`evals/tasks-memory/` 3 题，规则只在记忆里；历史实测无记忆 0/3、有记忆 3/3）。
- 记忆是**长期**事实；当前任务的临时状态用 `world_*`（下）。

## 会话检索

- `session_search(query)` / `session_read(session, limit)`：跨会话/当前会话检索历史对话。
- 存储：JSONL（`messages.jsonl`）+ SQLite 镜像 `conversations.db`（`infra/convdb.py`，WAL，0600；
  `turns` + `turns_fts` trigram 全文索引）。
- CLI：`agent3 sessions search <词>`、`agent3 sessions reindex`、`agent3 sessions stats`。

## 确定性认知层

这些工具不走「让模型自由发挥」，而是用确定性算法给结构：

| 工具族 | 用途 |
|---|---|
| `cognition_classify` / `cognition_extract` | 受约束的分类 / 抽取（schema 驱动） |
| `cognition_plan_tasks` / `cognition_graph_search` | 有序多步计划 / 显式图搜索 |
| `world_read` / `world_upsert` / `world_relate` / `world_clear` | 每会话的类型化工作记忆（WorldGraph），不是长期记忆 |
| `workflow_define` / `workflow_advance` / `workflow_status` | 分阶段流程：跳阶段会被确定性拒绝 |

相关技能见 `self/skills/cognition-planning`、`working-memory`、`staged-workflow`。
