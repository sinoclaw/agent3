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

## Bundled: `env_guard.py`

Blocks `pip install` / `pip uninstall` that would touch the virtualenv the gateway runs from.
Such an install uninstalls the existing `agent3` editable distribution first and deletes
`<venv>/bin/agent3`; the running process keeps going, but the next systemd restart fails with
`203/EXEC`.  Editable installs already point at `/data/agent3/src`, so a code change only needs
a queued restart.  Deliberate maintenance: stop the service first, or prefix the command with
`AGENT3_ALLOW_ENV_MUTATION=1`.
