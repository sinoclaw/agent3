# 编码能力

## 写入后反馈链（`core/coding_assist.py`）

每写一次文件，中间件按顺序回注诊断到工具结果里：

1. **进程内 lint**：`.py/.json/.yaml/.toml` 的语法检查 → `[agent3 lint] …`
2. **外部 shell linter**（`shell_lint_file`）：ruff / go vet / eslint / shellcheck / ruby -c / cargo check
   （只跑 PATH 上存在的二进制，15 行上限，默认 10s 超时）→ `[agent3 shell lint] …`
3. **LSP 诊断**（`core/lsp_client.py`，basedpyright，stdio JSON-RPC）→ `[agent3 lsp] ERROR …`
   （默认只回 ERROR，`AGENT3_LSP_WARNINGS=1` 才回 WARN）
4. **读写防护**：`read_file` 记录 mtime+size；`edit_file` 未读过的文件拒绝、过期写入拒绝（`AGENT3_CODE_GUARDS`）
5. `patch` 工具三级模糊匹配（exact / whitespace / indent，`tools/patch.py`）

开关：`AGENT3_CODE_LINT`、`AGENT3_SHELL_LINT`、`AGENT3_LSP`、`AGENT3_CODE_GUARDS`。

## 编码上下文（`core/coding_context.py`）

检测到代码工作区时，把 `AGENTS.md` / `CLAUDE.md` / `.cursorrules`（截断 6k/12k）、包管理器、
verify 命令（package.json / Makefile / pytest / ruff / go / cargo，最多 8 条）、`git status`
渲染成 `## Coding workspace context` 注入系统提示。**只有工作区里有这些文件时才有内容**。

## 工具面

- 文件：`read_file` `write_file` `edit_file` `patch` `ls` `glob` `grep`
- Shell：`execute`（每段命令分别过 security 判定；`AGENT3_SANDBOX=1` 时进 unshare 命名空间）
- 进程：`process_start(cmd, cwd?, pty?)` `process_send` `process_output` `process_wait` `process_kill`
  `process_list`（`tools/processes.py`；`process_wait` 拿退出码，重启后退化为存活性轮询）
- `execute_code(code)`：常驻 Python 内核 + 工具 RPC（白名单：`read_file/write_file/edit_file/ls/glob/grep/
  web_search/web_extract/memory_*`，**没有 shell**）；变量跨调用存活，超时 `AGENT3_EXEC_TIMEOUT_SECONDS`（默认 120）
- `delegate_task(goal, context?, role?, output_schema?)` / `tasks=[…]`：批量最多 5、并发默认 3（`AGENT3_DELEGATE_MAX_CONCURRENT`）、
  嵌套深度 `AGENT3_DELEGATE_MAX_DEPTH`（默认 2）、子代理递归上限 `AGENT3_DELEGATE_RECURSION_LIMIT`（默认 200 ticks）；
  子代理 tokens 会记进父回合的 usage（`usage_sink` → `_account_usage`）
- `kanban_add/list/show/update/comment`：工作区任务板（`.agent3/kanban.json`）

## 自修改

这个 agent 的 harness（`systemprompt.md`、`skills/`、`hooks.json`、`plugin/`）就是它的工作区文件；
改完在下一回合重建生效（网关对工作区做指纹，变了就重建）。
改**内核源码**（`/data/agent3/src/agent3/*.py`）需要重启网关才生效——用 `request_restart` 工具，不要 shell 重启。
