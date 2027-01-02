# plugin/ + hooks.json — extensions that act INSIDE the tool loop

Prompts can be ignored; these cannot. Both are read from your workspace on every tool call and
work immediately (no restart).

## hooks.json (command hooks)

```json
{"hooks": {"PreToolUse": [
  {"matcher": "execute|write_file",
   "hooks": [{"type": "command", "command": "python3 scripts/guard.py", "timeout": 30}]}
]}}
```

- Events: `PreToolUse`, `PostToolUse`, `UserPromptSubmit`.
- `matcher` is a regex on the tool name (`.*` / omitted = all tools).
- The hook process gets the event payload as JSON on **stdin**
  (`hook_event_name`, `tool_name`, `tool_input`, `cwd`, …).
- Exit **2** blocks the call (stderr is the reason shown to the model).
- Exit 0 + stdout JSON: `{"decision": "block", "reason": "..."}` blocks,
  `{"tool_input": {...}}` rewrites the arguments, `{"systemMessage": "..."}` adds context.
- Plain stdout text is appended to the tool result as `[hook] ...`.

## plugin/<name>.py (Python plugins)

```python
def register(api):
    def pre(payload):
        if payload["tool_name"] == "execute" and "rm -rf" in payload["tool_input"].get("command", ""):
            return {"decision": "block", "reason": "no recursive deletes"}
        return None

    api.on("PreToolUse", pre)          # optional matcher="execute"
    api.on("PostToolUse", lambda p: {"systemMessage": "audited " + p["tool_name"]})
```

- `register(api)` with `api.on(event, fn, matcher=None)`, or define `HOOKS = {"PreToolUse": fn}`,
  or plain functions `pre_tool_use(payload)` / `post_tool_use(payload)` / `user_prompt_submit(payload)`.
- `fn(payload)` returns `None`, or a dict like the hook JSON above.
- Plugins run in the agent process; a raising plugin is logged and skipped (never breaks the turn).

## 注册 middleware

插件可以注册 LangChain middleware（`api.register_middleware`），永远位于核心 `SecurityMiddleware` 内侧，不能放宽安全策略：

```python
def register(api):
    api.register_middleware(my_mw, default_on=True, feature="my_feature", anchor="after_security")
```

- `anchor`: `after_security`（默认）/ `after_budget` / `after_steering`；
- 装配顺序：`trace > security > coding_assist > budget > progress > steering > loopguard > hooks > path > tool_search`；
- 可用的 `default_on` / `feature` 过滤与其他注册项一致。

## 注册系统提示说明

`api.register_prompt("...")` 会在插件加载时把一段说明注入系统提示的 `## Plugin instructions`（单插件 ≤4000 字；所有插件合计封顶 12000 字，超出部分截断/丢弃；installed 插件需声明 `prompt` 权限）：

```python
def register(api):
    api.register_prompt("Use my_tool for narrow tasks; do not use it for X.")
```

## 注册 shell 后端（`execute` 的执行后端）

插件可实现 `api.register_shell_backend(name, factory)`，提供 SWE-ReX / microsandbox / 容器等候选后端：

```python
def register(api):
    def factory(ctx):  # ctx: workspace, root_dir, env, virtual_mode, extra_rw, security
        return make_my_backend(ctx)  # 实现 deepagents backend 协议（至少 execute()）
    api.register_shell_backend("swe-rex", factory)
```

- 设 `AGENT3_SHELL_BACKEND=swe-rex` 启用；内置 `local` / `sandbox` 不可覆盖。
- 未注册的名字或 factory 失败会 fail-closed，不会悄悄回退到 host shell。
- `factory` 返回的对象必须是 deepagents 兼容 backend；SDK 依赖要预装在运行环境，不要由插件 `pip install`。

## 注册工具（默认关）

```python
from langchain_core.tools import tool

@tool
def my_tool(text: str) -> str:
    """Do one narrow thing."""
    return text.upper()

def register(api):
    api.register_tool(my_tool)
```

- 需要 `AGENT3_PLUGIN_TOOLS=1` 才加载；默认关闭。
- tool 必须有 `name`（`@tool` 或 `.name`）；与内置工具重名会被跳过并告警。
- deepagents 内置名（`execute`/`read_file`/`write_file`/`edit_file`/`delete`/`ls`/`glob`/`grep`/`task`/`compact_conversation` 等）不可被插件覆盖。
- 插件工具仍在 security middleware 之内执行；依赖预装，不要自己 `pip install`。
- 工具族较大时用 `api.register_tool(tool, deferred=True)` 让它默认藏在 `tool_search` 之后，模型搜索后再 `call_tool`，避免每次调用都发送全部 schema。

## 插件分层

1. **内置插件**：`src/agent3/builtin_plugins/*.py`（随包发布、只读、`kind="builtin"`、`trusted=True`，优先级最高；清单用 `agent3 plugins list` 查看）
2. **工作区插件**：本目录 `plugin/<name>.py`（属于 Harness² editable surface，`kind="workspace"`，不能 shadow 内置插件）
3. **已安装插件**：`$AGENT3_HOME/plugins/<name>/`（manifest `plugin.json` + entry；`kind="installed"`、`trusted=False`；需 `AGENT3_INSTALLED_PLUGINS=1` 且 `enabled=true`；manifest `permissions` 强制声明 tools/hooks/middleware/shell_backends；用 `agent3 plugins scaffold/install/update/check` 管理）
4. **外部插件**：独立安装包，entry point group `agent3.plugins` 暴露 `register(api)`；`kind="external"`、`trusted=False`；默认关，需 `AGENT3_EXTERNAL_PLUGINS=1` + `AGENT3_EXTERNAL_PLUGIN_ALLOWLIST=name1,name2`

合并顺序 `builtin > workspace > installed > external`；同名会告警并跳过低层。外部插件不接受通配符白名单。
