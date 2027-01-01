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
- 插件工具仍在 security middleware 之内执行；依赖预装，不要自己 `pip install`。

## Bundled: `browser.py`

Registers the 10 Playwright `browser_*` tools (navigate/snapshot/click/type/press/links/eval/screenshot/back/close) with `default_on=True, feature="browser"`; the substrate keeps the `browser` flag and skips them when `browser=False`. Implementation lives here (not in core); Playwright SDK is the runtime dependency (`browser` extra).

## Bundled: `computer_use.py`

Registers the `computer_use` tool when `AGENT3_PLUGIN_TOOLS=1` and `AGENT3_COMPUTER_USE=1`; prefers the `cua-driver` Python SDK (`cua_driver.CuaDriver.create()` + `call_tool`) and falls back to the CLI when the SDK is not installed; keeps screenshots inside the plugin API workspace. Security policy stays in agent³ core.

## Bundled: `swe_rex.py`

Registers shell backend `swe-rex` (`AGENT3_SHELL_BACKEND=swe-rex`): `execute` runs in a persistent SWE-ReX `LocalRuntime` bash session while file tools stay on `LocalShellBackend`. Requires `swe-rex` installed in the runtime env.

## Bundled: `env_guard.py`

Blocks `pip install` / `pip uninstall` that would touch the virtualenv the gateway runs from.
Such an install uninstalls the existing `agent3` editable distribution first and deletes
`<venv>/bin/agent3`; the running process keeps going, but the next systemd restart fails with
`203/EXEC`.  Editable installs already point at `/data/agent3/src`, so a code change only needs
a queued restart.  Deliberate maintenance: stop the service first, or prefix the command with
`AGENT3_ALLOW_ENV_MUTATION=1`.
