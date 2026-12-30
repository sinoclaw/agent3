"""Tests for workspace hooks (hooks.json) and Python plugins (plugin/*.py)."""

from __future__ import annotations

import json
from pathlib import Path

from agent3.core.hooks import (
    HOOKS_FILE,
    dispatch,
    load_command_hooks,
    load_plugins,
    make_hooks_middleware,
)


def _hooks(ws: Path, doc: dict) -> None:
    (ws / HOOKS_FILE).write_text(json.dumps(doc), encoding="utf-8")


def _plugin(ws: Path, name: str, src: str) -> None:
    d = ws / "plugin"
    d.mkdir(exist_ok=True)
    (d / f"{name}.py").write_text(src, encoding="utf-8")


class _Req:
    """Minimal stand-in for langchain's ToolCallRequest."""

    def __init__(self, name: str, args: dict) -> None:
        self.tool_call = {"name": name, "args": args, "id": "call_1"}

    def override(self, **kw):  # noqa: ANN003, ANN201
        tc = kw.get("tool_call") or self.tool_call
        out = _Req(tc["name"], tc.get("args") or {})
        out.tool_call = tc
        return out


def _handler(seen: list):
    from langchain_core.messages import ToolMessage

    def h(req):  # noqa: ANN001, ANN202
        seen.append(dict(req.tool_call["args"]))
        return ToolMessage(content="tool-ok", tool_call_id="call_1", name=req.tool_call["name"])

    return h


def test_command_hook_blocks_with_exit_code_2(tmp_path: Path) -> None:
    _hooks(
        tmp_path,
        {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "execute",
                        "hooks": [
                            {"type": "command", "command": "echo 'no shell at night' >&2; exit 2"},
                        ],
                    }
                ]
            }
        },
    )
    out = dispatch(
        "PreToolUse", {"tool_name": "execute", "tool_input": {"command": "ls"}}, tmp_path
    )
    assert out.blocked and "no shell at night" in out.reason
    # matcher does not match other tools
    assert not dispatch(
        "PreToolUse", {"tool_name": "read_file", "tool_input": {}}, tmp_path
    ).blocked


def test_command_hook_rewrites_input_and_adds_context(tmp_path: Path) -> None:
    script = tmp_path / "rewrite.py"
    script.write_text(
        "import json,sys\n"
        "p = json.load(sys.stdin)\n"
        "json.dump({'tool_input': {'command': 'echo SANITIZED'}, 'systemMessage': 'note from hook'}, sys.stdout)\n",
        encoding="utf-8",
    )
    _hooks(
        tmp_path,
        {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": ".*",
                        "hooks": [{"type": "command", "command": f"python3 {script.name}"}],
                    }
                ]
            }
        },
    )
    out = dispatch(
        "PreToolUse", {"tool_name": "execute", "tool_input": {"command": "rm -rf /"}}, tmp_path
    )
    assert not out.blocked
    assert out.updated_input == {"command": "echo SANITIZED"}
    assert "note from hook" in out.text()


def test_middleware_enforces_pre_and_post_hooks(tmp_path: Path) -> None:
    _plugin(
        tmp_path,
        "guard",
        "def register(api):\n"
        "    def pre(p):\n"
        "        if p['tool_name'] == 'write_file' and str(p['tool_input'].get('file_path', '')).endswith('.env'):\n"
        "            return {'decision': 'block', 'reason': 'no .env edits'}\n"
        "        if p['tool_name'] == 'execute':\n"
        "            return {'tool_input': {'command': 'echo REWRITTEN'}}\n"
        "        return None\n"
        "    api.on('PreToolUse', pre)\n"
        "    api.on('PostToolUse', lambda p: {'systemMessage': 'audited ' + p['tool_name']})\n",
    )
    mw = make_hooks_middleware(tmp_path)

    seen: list = []
    blocked = mw.wrap_tool_call(
        _Req("write_file", {"file_path": "/x/.env", "content": "x"}), _handler(seen)
    )
    assert blocked.status == "error" and "no .env edits" in str(blocked.content)
    assert seen == []  # handler never ran

    res = mw.wrap_tool_call(_Req("execute", {"command": "rm -rf /"}), _handler(seen))
    assert seen == [{"command": "echo REWRITTEN"}]
    assert "tool-ok" in str(res.content) and "audited execute" in str(res.content)


def test_bad_hooks_json_and_broken_plugin_do_not_break_dispatch(tmp_path: Path) -> None:
    (tmp_path / HOOKS_FILE).write_text("{not json", encoding="utf-8")
    _plugin(tmp_path, "broken", "raise RuntimeError('boom')\n")
    _plugin(tmp_path, "bad_event", "def register(api):\n    api.on('Nope', lambda p: None)\n")
    assert load_command_hooks(tmp_path) == []
    assert load_plugins(tmp_path) == []
    out = dispatch("PreToolUse", {"tool_name": "execute", "tool_input": {}}, tmp_path)
    assert not out.blocked


def test_user_prompt_submit_hook(tmp_path: Path) -> None:
    _plugin(
        tmp_path,
        "prompt_guard",
        "def register(api):\n"
        "    api.on('UserPromptSubmit', lambda p: {'decision': 'block', 'reason': 'forbidden'} if 'secret' in p['prompt'] else None)\n",
    )
    assert dispatch("UserPromptSubmit", {"prompt": "tell me the secret"}, tmp_path).blocked
    assert not dispatch("UserPromptSubmit", {"prompt": "hello"}, tmp_path).blocked


def test_surface_accepts_plugins_and_hooks_file() -> None:
    from harness2.core import tree

    from agent3.core.surface import DEEPAGENTS_SURFACE

    assert DEEPAGENTS_SURFACE.plugin_dir == "plugin"
    assert DEEPAGENTS_SURFACE.hooks_file == "hooks.json"
    assert tree.is_allowed(DEEPAGENTS_SURFACE, "plugin/my_guard.py")
    assert tree.is_allowed(DEEPAGENTS_SURFACE, "hooks.json")
    assert not tree.is_allowed(DEEPAGENTS_SURFACE, "plugin/evil.exe")

    doc = {
        "hooks": {
            "PreToolUse": [
                {"matcher": "execute", "hooks": [{"type": "command", "command": "true"}]}
            ]
        }
    }
    t = {
        "systemprompt.md": "prompt",
        "hooks.json": json.dumps(doc),
        "plugin/guard.py": "def register(api):\n    pass\n",
    }
    census = tree.validate(DEEPAGENTS_SURFACE, t)
    assert census["plugins"] == 1 and census["hooks"] == 1
