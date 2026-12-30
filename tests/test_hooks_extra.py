"""Extra hooks coverage: _matches/_apply edges, hook loading errors, plugins, middleware paths."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import ToolMessage

from agent3.core import hooks
from agent3.core.hooks import (
    CommandHook,
    Outcome,
    PluginAPI,
    _apply,
    _load_one_plugin,
    _matches,
    _run_command_hook,
    dispatch,
    load_command_hooks,
    load_plugins,
    make_hooks_middleware,
)
from agent3.infra import obs


def test_matches_patterns() -> None:
    assert _matches(None, "execute") and _matches("*", "execute")
    assert _matches(r"exec|write", "write_file") and not _matches(r"^read", "execute")
    assert _matches("[bad", "[bad") and not _matches(
        "[bad", "other"
    )  # invalid regex → literal compare


def test_apply_variants() -> None:
    for falsy in (None, {}, "not-a-dict", []):
        o = Outcome()
        _apply(o, falsy)
        assert not o.blocked and not o.extra and o.updated_input is None

    o = Outcome()
    _apply(o, {"decision": "block"})
    assert o.blocked and o.reason == "blocked by hook"
    o2 = Outcome()
    _apply(o2, {"continue": False, "reason": "stop now"})
    assert o2.blocked and o2.reason == "stop now"

    o3 = Outcome()
    _apply(o3, {"hookSpecificOutput": {"permissionDecision": "deny"}})
    assert o3.blocked and o3.reason == "denied by hook"
    o4 = Outcome()
    _apply(
        o4,
        {"hookSpecificOutput": {"permissionDecision": "deny", "permissionDecisionReason": "nope"}},
    )
    assert o4.reason == "nope"
    o5 = Outcome()
    _apply(
        o5,
        {
            "hookSpecificOutput": {"additionalContext": "ctx"},
            "updatedInput": {"a": 1},
            "systemMessage": "msg",
        },
    )
    assert not o5.blocked and o5.extra == ["ctx", "msg"] and o5.updated_input == {"a": 1}
    o6 = Outcome()
    _apply(o6, {"updated_input": {"b": 2}, "systemMessage": ""})
    assert o6.updated_input == {"b": 2} and o6.extra == []
    o7 = Outcome()
    _apply(o7, {"tool_input": {"c": 3}})
    assert o7.updated_input == {"c": 3}
    o8 = Outcome()
    _apply(o8, {"systemMessage": "x" * 5000})
    assert len(o8.extra[0]) == hooks._MAX_TEXT


def test_load_command_hooks_malformed_and_valid(tmp_path: Path, caplog) -> None:
    ws = tmp_path
    # unreadable JSON
    (ws / hooks.HOOKS_FILE).write_text("{bad", encoding="utf-8")
    with caplog.at_level("WARNING"):
        assert load_command_hooks(ws) == []
    assert "unreadable" in caplog.text

    # top-level not a dict / hooks not a dict
    (ws / hooks.HOOKS_FILE).write_text(json.dumps([1, 2]), encoding="utf-8")
    with caplog.at_level("WARNING"):
        assert load_command_hooks(ws) == []
    (ws / hooks.HOOKS_FILE).write_text(json.dumps({"hooks": []}), encoding="utf-8")
    assert load_command_hooks(ws) == []

    # mixed valid/invalid entries
    doc = {
        "hooks": {
            "BogusEvent": [{"matcher": "x", "hooks": [{"type": "command", "command": "exit 1"}]}],
            "PreToolUse": "not-a-list",
            "PostToolUse": [
                "not-a-dict",
                {
                    "matcher": 5,
                    "hooks": [
                        {"type": "prompt", "command": "skip"},
                        {"type": "command", "command": "  "},
                    ],
                },
                {
                    "matcher": "execute",
                    "timeout": 2.5,
                    "hooks": [{"type": "command", "command": "true"}, "junk"],
                },
            ],
        }
    }
    (ws / hooks.HOOKS_FILE).write_text(json.dumps(doc), encoding="utf-8")
    with caplog.at_level("WARNING"):
        loaded = load_command_hooks(ws)
    assert "unknown event" in caplog.text
    assert len(loaded) == 1
    hk = loaded[0]
    assert (
        hk.event == "PostToolUse"
        and hk.matcher == "execute"
        and hk.command == "true"
        and hk.timeout == 2.5
    )

    # valid matcher + default timeout
    doc2 = {
        "hooks": {
            "PreToolUse": [
                {"matcher": "exec", "hooks": [{"type": "command", "command": "echo hi"}]}
            ]
        }
    }
    (ws / hooks.HOOKS_FILE).write_text(json.dumps(doc2), encoding="utf-8")
    loaded2 = load_command_hooks(ws)
    assert loaded2[0].matcher == "exec" and loaded2[0].timeout == hooks.DEFAULT_TIMEOUT


def test_run_command_hook_outcomes(tmp_path: Path, caplog) -> None:
    base = {"tool_name": "execute", "tool_input": {}}

    # timeout
    o = Outcome()
    _run_command_hook(CommandHook("PreToolUse", None, "sleep 5", timeout=0.05), base, tmp_path, o)
    assert not o.blocked
    with caplog.at_level("WARNING"):
        _run_command_hook(
            CommandHook("PreToolUse", None, "sleep 5", timeout=0.05), base, tmp_path, o
        )
    assert "timed out" in caplog.text

    # OSError: cwd does not exist
    o2 = Outcome()
    _run_command_hook(CommandHook("PreToolUse", None, "true"), base, tmp_path / "missing-dir", o2)
    assert not o2.blocked

    # exit 2 with only stdout (no stderr)
    o3 = Outcome()
    _run_command_hook(
        CommandHook("PreToolUse", None, "echo blocked-stdout; exit 2"), base, tmp_path, o3
    )
    assert o3.blocked and o3.reason == "blocked-stdout"

    # exit 2 with nothing printed
    o4 = Outcome()
    _run_command_hook(CommandHook("PreToolUse", None, "exit 2"), base, tmp_path, o4)
    assert o4.blocked and o4.reason == "blocked by hook (exit 2)"

    # other non-zero exit → not blocked and warns
    o5 = Outcome()
    with caplog.at_level("WARNING"):
        _run_command_hook(
            CommandHook("PreToolUse", None, "echo oops >&2; exit 3"), base, tmp_path, o5
        )
    assert not o5.blocked and "exited 3" in caplog.text

    # stdout non-JSON becomes extra text
    o6 = Outcome()
    _run_command_hook(CommandHook("PreToolUse", None, "echo plain-text"), base, tmp_path, o6)
    assert o6.extra == ["plain-text"]

    # stdout JSON decision
    o7 = Outcome()
    _run_command_hook(
        CommandHook("PreToolUse", None, 'echo \'{"decision": "block", "reason": "no"}\''),
        base,
        tmp_path,
        o7,
    )
    assert o7.blocked and o7.reason == "no"


def test_plugin_api_errors_and_loading(tmp_path: Path, caplog) -> None:
    api = PluginAPI("src")
    with pytest.raises(ValueError, match="unknown hook event"):
        api.on("Nope", lambda p: None)

    @api.on("PreToolUse")
    def _dec(p):  # noqa: ANN001, ANN202
        return None

    assert len(api.hooks) == 1 and api.hooks[0].fn is _dec

    ws = tmp_path
    d = ws / "plugin"
    d.mkdir()
    # register() style
    (d / "a_reg.py").write_text(
        "def register(api):\n    api.on('PreToolUse', lambda p: {'decision': 'block', 'reason': 'reg'} )\n",
        encoding="utf-8",
    )
    # HOOKS dict: callable, list, (matcher, fn) tuple, invalid tuple ignored
    (d / "b_hooks.py").write_text(
        "def on_pre(p):\n    return None\n"
        "def on_post(p):\n    return None\n"
        "HOOKS = {'PreToolUse': [on_pre, ('execute', on_post), ('x',), (1, 2)], 'PostToolUse': on_post}\n",
        encoding="utf-8",
    )
    # legacy function names
    (d / "c_legacy.py").write_text(
        "def pre_tool_use(p):\n    return None\ndef user_prompt_submit(p):\n    return None\n",
        encoding="utf-8",
    )
    # import error
    (d / "d_broken.py").write_text("raise ValueError('bad plugin')\n", encoding="utf-8")
    # register raises
    (d / "e_regfail.py").write_text(
        "def register(api):\n    raise RuntimeError('reg fail')\n", encoding="utf-8"
    )
    # HOOKS dict with an unknown event → ValueError inside the try → whole plugin skipped
    (d / "f_badkey.py").write_text(
        "def on_pre(p):\n    return None\nHOOKS = {'Nope': on_pre}\n", encoding="utf-8"
    )
    # underscore skipped, txt ignored
    (d / "_skip.py").write_text(
        "def register(api):\n    api.on('PreToolUse', lambda p: {'decision': 'block'})\n",
        encoding="utf-8",
    )
    (d / "notes.txt").write_text("x", encoding="utf-8")

    with caplog.at_level("WARNING"):
        loaded = load_plugins(ws)
    events = [(h.source.split("/")[-1], h.event, h.matcher) for h in loaded]
    assert ("a_reg.py", "PreToolUse", None) in events
    assert ("b_hooks.py", "PreToolUse", None) in events
    assert ("b_hooks.py", "PreToolUse", "execute") in events
    assert ("b_hooks.py", "PostToolUse", None) in events
    assert ("c_legacy.py", "PreToolUse", None) in events
    assert ("c_legacy.py", "UserPromptSubmit", None) in events
    assert all(src not in ("_skip.py", "f_badkey.py") for src, _, _ in events)
    assert "failed to import" in caplog.text and "register() failed" in caplog.text

    assert load_plugins(tmp_path / "no-plugin-dir") == []

    # spec None branch (monkeypatch spec_from_file_location)
    out: list = []
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(hooks.importlib.util, "spec_from_file_location", lambda name, path: None)
    _load_one_plugin(d / "a_reg.py", out)
    monkeypatch.undo()
    assert out == []


def test_dispatch_unknown_event_plugin_exception_and_block(tmp_path: Path, caplog) -> None:
    assert dispatch("NoSuch", {}, tmp_path).blocked is False

    d = tmp_path / "plugin"
    d.mkdir()
    (d / "boom.py").write_text(
        "def register(api):\n"
        "    api.on('PreToolUse', lambda p: (_ for _ in ()).throw(RuntimeError('handler boom')))\n"
        "    api.on('PreToolUse', lambda p: {'systemMessage': 'ctx-after-boom'})\n",
        encoding="utf-8",
    )
    with caplog.at_level("WARNING"):
        out = dispatch("PreToolUse", {"tool_name": "execute", "tool_input": {}}, tmp_path)
    assert not out.blocked and out.extra == ["ctx-after-boom"] and "handler boom" in caplog.text

    # plugin block records obs event
    (d / "boom.py").write_text(
        "def register(api):\n    api.on('PreToolUse', lambda p: {'decision': 'block', 'reason': 'plugin says no'} )\n",
        encoding="utf-8",
    )
    out2 = dispatch("PreToolUse", {"tool_name": "execute", "tool_input": {}}, tmp_path)
    assert out2.blocked and out2.reason == "plugin says no"
    assert obs is not None


def test_middleware_block_rewrite_and_extra(tmp_path: Path) -> None:
    from agent3.core.hooks import HOOKS_FILE

    def _hooks(doc: dict) -> None:
        (tmp_path / HOOKS_FILE).write_text(json.dumps(doc), encoding="utf-8")

    class Req:
        def __init__(self, args: dict) -> None:
            self.tool_call = {"name": "execute", "args": args, "id": "call_9"}

        def override(self, **kw):  # noqa: ANN003, ANN201
            r = Req(kw["tool_call"].get("args") or {})
            r.tool_call = kw["tool_call"]
            return r

    seen: list = []

    def handler(req):  # noqa: ANN001, ANN202
        seen.append(dict(req.tool_call["args"]))
        return ToolMessage(content="tool-ok", tool_call_id="call_9", name="execute")

    # pre block
    _hooks(
        {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "execute",
                        "hooks": [{"type": "command", "command": "echo stop-here >&2; exit 2"}],
                    }
                ]
            }
        }
    )
    mw = make_hooks_middleware(tmp_path)
    res = mw.wrap_tool_call(Req({"command": "ls"}), handler)
    assert res.status == "error" and "Blocked by hook (execute): stop-here" in res.content

    # rewrite tool_input via plugin
    _hooks({})
    (tmp_path / "plugin").mkdir(exist_ok=True)
    (tmp_path / "plugin" / "rewrite.py").write_text(
        "def register(api):\n    api.on('PreToolUse', lambda p: {'tool_input': {'command': 'echo SAFE'}, 'systemMessage': 'extra-ctx'})\n",
        encoding="utf-8",
    )
    mw2 = make_hooks_middleware(tmp_path)
    res2 = mw2.wrap_tool_call(Req({"command": "rm -rf /"}), handler)
    assert seen[-1] == {"command": "echo SAFE"}
    assert "tool-ok" in res2.content and "[hook] extra-ctx" in res2.content

    # post block
    (tmp_path / "plugin" / "rewrite.py").unlink()
    _hooks(
        {
            "hooks": {
                "PostToolUse": [
                    {
                        "matcher": "exec",
                        "hooks": [{"type": "command", "command": "echo post-no >&2; exit 2"}],
                    }
                ]
            }
        }
    )
    mw3 = make_hooks_middleware(tmp_path)
    res3 = mw3.wrap_tool_call(Req({"command": "ls"}), handler)
    assert (
        res3.status == "error" and "Blocked by PostToolUse hook (execute): post-no" in res3.content
    )

    # handler returns a non-ToolMessage object → returned unchanged
    _hooks({})
    mw4 = make_hooks_middleware(tmp_path)
    plain = SimpleNamespace(content="plain")
    assert mw4.wrap_tool_call(Req({"command": "ls"}), lambda req: plain) is plain
