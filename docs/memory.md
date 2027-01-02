# 长期记忆与认知层

## Hindsight 长期记忆

`agent3` 用 Hindsight 做跨会话长期记忆和会话记录，内嵌部署（无独立 systemd 服务）：
`src/agent3/infra/hindsight_embed.py` 按需拉起官方 `hindsight-api`，数据库是 Hindsight 自带的
`pg0` 内嵌 PostgreSQL（数据 `/data/hindsight/pg0`），进程以系统用户 `hindsight` 运行
（`pg0`/`initdb` 不允许 root），监听 `http://127.0.0.1:18899`。`AGENT3_HINDSIGHT_URL`
可显式指定外部 Hindsight；`AGENT3_HINDSIGHT_EMBEDDED=0` 关闭内嵌拉起。

```bash
agent3 memory recall "差旅餐补标准"  --bank agent3
agent3 memory save   "退款结算规则：…" --bank agent3
agent3 memory reflect "我们之前定过什么规则" --bank agent3
```

- 网关/对话启动时给 `--memory-bank <bank>`：回合前按用户输入 recall 并注入上下文，
  回合后**自动 retain** 本回合摘要（`--no-save-memory` 关），并把本回合 user/assistant 追加到
  Hindsight 的 **sessions**（`sessions.append_session`）。
- agent 侧工具：`memory_recall(query, budget, types, tags, include_entities, …)`、
  `memory_save(content, context, tags, document_id, …)`、`memory_reflect(query, budget, tags, …)`、
  `memory_list(query, limit, type, state, tags, …)`；页面工具 `memory_search_pages(query)`、
  `memory_list_pages()`、`memory_read_page(page_id)`、`memory_export_pages(path)`。
  高级 Hindsight 参数（`tag_groups` / `temporal_window` / `rerank` / `metadata` / `entities` /
  `response_schema` 等）用 JSON 字符串透传。
- 文件与备份：`memory_ingest_file(path, context)`（`retain_files`，含目录）、
  `memory_ingest_knowledge_file(path, knowledge_bank_id)`（默认 `<bank>-kb`，可用
  `AGENT3_HINDSIGHT_KNOWLEDGE_BANK` 覆盖默认库）、`memory_search_knowledge(query, …)`
  （检索知识库并返回带 filename/document_id 引用的片段）、`memory_list_knowledge_files()`
  （列出知识库文档与状态）、`memory_export_bank(path)` / `memory_import_bank(path, target_bank_id)`；
  路径限制在会话 workspace 内。
- 页面写入默认关闭；设 `AGENT3_HINDSIGHT_PAGE_WRITE=1`（或旧 `AGENT3_HINDSIGHT_PAGE_CREATE=1`）
  启用 `memory_create_page`、`memory_update_page`、`memory_delete_page`、`memory_create_page_folder`。
  `session_search` / `session_read` 优先走 Hindsight `sessions.search_sessions` /
  `list_session_turns`，本地 JSONL 仅作 fallback。
- 召回对照评测：`agent3 memory-eval`（`evals/tasks-memory/` 3 题，规则只在记忆里；历史实测无记忆 0/3、有记忆 3/3）。
- 记忆是**长期**事实；当前任务的临时状态用 `world_*`（下）。
- 旧版本的 `conversations.db` SQLite 镜像已停止写入（仅保留读取/`agent3 sessions reindex` 迁移用）；新会话不再生成该文件。

## 会话检索

- `session_search(query)` / `session_read(session, limit)`：优先查 Hindsight sessions（有 `--memory-bank` 时），失败/无命中再回落本地 JSONL。
- 本地 JSONL：`transcript.jsonl`（`{v, turn, user, assistant, ts}`）和 `messages.jsonl`（完整 LangChain 消息）仍是每会话的追加式原始日志。
- CLI：`agent3 sessions search <词>`、`agent3 sessions reindex`、`agent3 sessions stats`。

## 确定性认知层

这些工具不走「让模型自由发挥」，而是用确定性算法给结构：

| 工具族 | 用途 |
|---|---|
| `cognition_classify` / `cognition_extract` | 受约束的分类 / 抽取（schema 驱动） |
| `cognition_plan_tasks` / `cognition_graph_search` | 有序多步计划 / 显式图搜索 |
| `world_read` / `world_upsert` / `world_relate` / `world_clear` | 每会话的类型化工作记忆（WorldGraph），不是长期记忆 |
| `workflow_define` / `workflow_advance` / `workflow_status` | 分阶段流程：跳阶段会被确定性拒绝 |

相关技能见 `skills/cognition-planning`、`working-memory`、`staged-workflow`。
