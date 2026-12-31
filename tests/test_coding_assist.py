from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from langchain_core.messages import ToolMessage

from agent3.core.coding_assist import (
    lint_file,
    lint_text,
    make_coding_assist_middleware,
    shell_lint_file,
)
from agent3.tools.patch import patch_file, patch_text


def _req(name: str, args: dict):
    return SimpleNamespace(tool_call={"name": name, "args": args, "id": "call-1"})


def _ok(content: str = "ok") -> ToolMessage:
    return ToolMessage(content=content, tool_call_id="call-1", name="tool")


def test_lint_text_formats() -> None:
    assert lint_text("a.py", "x = 1\n") == []
    assert lint_text("a.py", "def x(:\n") and "line 1" in lint_text("a.py", "def x(:\n")[0]
    assert lint_text("a.json", '{"a": 1}') == []
    assert lint_text("a.json", "{bad") and "syntax error" in lint_text("a.json", "{bad")[0]
    assert lint_text("a.toml", "a = 1\n") == []
    assert lint_text("a.toml", "a == = 1\n")
    assert lint_text("a.md", "anything") == []
    # yaml optional: must not raise either way
    assert isinstance(lint_text("a.yml", "a: [1, 2]\n"), list)


def test_middleware_read_tracking_and_stale_guard(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_CODE_GUARDS", raising=False)
    monkeypatch.delenv("AGENT3_CODE_LINT", raising=False)
    ws = tmp_path / "ws"
    ws.mkdir()
    f = ws / "a.py"
    f.write_text("x = 1\n", encoding="utf-8")
    mw = make_coding_assist_middleware(ws)
    calls = []

    def handler(req):
        calls.append(req.tool_call["name"])
        return _ok("done")

    # edit existing file before reading -> blocked
    blocked = mw.wrap_tool_call(
        _req("edit_file", {"file_path": "/a.py", "old_string": "x", "new_string": "y"}), handler
    )
    assert isinstance(blocked, ToolMessage) and blocked.status == "error"
    assert "read_file first" in blocked.content and not calls
    # read records the snapshot
    mw.wrap_tool_call(_req("read_file", {"file_path": "/a.py"}), handler)
    res = mw.wrap_tool_call(
        _req("edit_file", {"file_path": "/a.py", "old_string": "x", "new_string": "y"}), handler
    )
    assert res.status == "success"
    # external modification after last read/write -> stale block
    f.write_text("x = 2\n", encoding="utf-8")
    stale = mw.wrap_tool_call(
        _req("edit_file", {"file_path": "/a.py", "old_string": "x", "new_string": "z"}), handler
    )
    assert stale.status == "error" and "changed on disk" in stale.content
    # re-read then patch allowed and tracked
    mw.wrap_tool_call(_req("read_file", {"file_path": "/a.py"}), handler)
    ok = mw.wrap_tool_call(
        _req("patch", {"file_path": "/a.py", "old_string": "x = 2", "new_string": "x = 3"}), handler
    )
    assert ok.status == "success"
    # brand-new file: write_file allowed without read
    new = mw.wrap_tool_call(
        _req("write_file", {"file_path": "/new.py", "content": "a = 1\n"}), handler
    )
    assert new.status == "success"


def test_middleware_appends_lint_feedback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_CODE_LINT", raising=False)
    ws = tmp_path / "ws"
    ws.mkdir()
    mw = make_coding_assist_middleware(ws)

    def handler(req):
        args = req.tool_call["args"]
        (ws / str(args["file_path"]).lstrip("/")).write_text(
            args.get("content", ""), encoding="utf-8"
        )
        return _ok("written")

    res = mw.wrap_tool_call(
        _req("write_file", {"file_path": "/bad.py", "content": "def broken(:\n"}), handler
    )
    assert res.status == "success"
    assert "[agent3 lint]" in res.content and "syntax error" in res.content
    good = mw.wrap_tool_call(
        _req("write_file", {"file_path": "/good.py", "content": "a = 1\n"}), handler
    )
    assert "[agent3 lint]" not in good.content
    assert lint_file(ws / "good.py") == []


def test_patch_fuzzy_strategies(tmp_path: Path) -> None:
    assert patch_text("a\nb\nc", "b", "B") == ("a\nB\nc", "exact")
    # trailing whitespace tolerance
    content = "def f():\n    x = 1   \n    return x\n"
    out, strategy = patch_text(content, "    x = 1\n    return x", "    x = 2\n    return x")
    assert strategy == "fuzzy-whitespace" and "x = 2" in out
    # indentation tolerance
    out2, strategy2 = patch_text(
        "def f():\n        x = 1\n", "def f():\n    x = 1", "def f():\n    x = 9"
    )
    assert strategy2 == "fuzzy-indent" and "x = 9" in out2
    # duplicate protection
    try:
        patch_text("a\na\n", "a", "b")
        raise AssertionError("should raise")
    except ValueError as exc:
        assert "matches 2 times" in str(exc)
    assert patch_text("a\na\n", "a", "b", replace_all=True)[0] == "b\nb\n"
    assert "not found" in str(_raises(lambda: patch_text("a", "zzz", "b")))

    ws = tmp_path / "ws"
    ws.mkdir()
    f = ws / "m.py"
    f.write_text("x = 1\n", encoding="utf-8")
    f.chmod(0o640)
    res = patch_file(ws, "m.py", "x = 1", "x = 2")
    assert res["strategy"] == "exact" and f.read_text(encoding="utf-8") == "x = 2\n"
    assert oct(f.stat().st_mode)[-3:] == "640"
    try:
        patch_file(ws, "../escape.py", "a", "b")
        raise AssertionError("should raise")
    except ValueError as exc:
        assert "escapes" in str(exc)


def _raises(fn):
    try:
        fn()
    except ValueError as exc:
        return exc
    return ""


def _fake_linter(tmp_path: Path, monkeypatch, name: str, body: str) -> Path:
    import os

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    exe = bin_dir / name
    exe.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    return exe


def test_shell_lint_file_fake_ruff(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_SHELL_LINT", raising=False)
    monkeypatch.delenv("AGENT3_SHELL_LINT_TIMEOUT", raising=False)
    _fake_linter(tmp_path, monkeypatch, "ruff", 'echo "$1:1:1: F401 fake issue" >&2\nexit 1\n')
    f = tmp_path / "a.py"
    f.write_text("a = 1\n", encoding="utf-8")
    issues = shell_lint_file(f)
    assert issues and "F401 fake issue" in issues[0]
    assert shell_lint_file(tmp_path / "a.txt") == []
    monkeypatch.setenv("AGENT3_SHELL_LINT", "off")
    assert shell_lint_file(f) == []


def test_shell_lint_timeout_and_missing_linter(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_SHELL_LINT", raising=False)
    monkeypatch.setenv("AGENT3_SHELL_LINT_TIMEOUT", "0.2")
    _fake_linter(tmp_path, monkeypatch, "ruff", "sleep 2\necho late\n")
    f = tmp_path / "a.py"
    f.write_text("a = 1\n", encoding="utf-8")
    issues = shell_lint_file(f)
    assert issues and "timed out" in issues[0]
    # no linter on PATH for a shell file -> empty without raising
    monkeypatch.delenv("AGENT3_SHELL_LINT_TIMEOUT", raising=False)
    sh = tmp_path / "x.sh"
    sh.write_text("echo hi\n", encoding="utf-8")
    assert isinstance(shell_lint_file(sh), list)


def test_middleware_appends_shell_lint_feedback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_CODE_LINT", raising=False)
    monkeypatch.delenv("AGENT3_SHELL_LINT", raising=False)
    _fake_linter(
        tmp_path, monkeypatch, "ruff", 'echo "fake.py:1:1: E999 shell issue" >&2\nexit 1\n'
    )
    ws = tmp_path / "ws"
    ws.mkdir()
    mw = make_coding_assist_middleware(ws)

    def handler(req):
        args = req.tool_call["args"]
        (ws / str(args["file_path"]).lstrip("/")).write_text(
            args.get("content", ""), encoding="utf-8"
        )
        return _ok("written")

    res = mw.wrap_tool_call(
        _req("write_file", {"file_path": "/good.py", "content": "a = 1\n"}), handler
    )
    assert res.status == "success"
    assert "[agent3 shell lint]" in res.content and "E999 shell issue" in res.content


def test_shell_lint_ignores_success_lines(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENT3_SHELL_LINT", raising=False)
    _fake_linter(tmp_path, monkeypatch, "ruff", 'echo "All checks passed!"\nexit 0\n')
    f = tmp_path / "ok.py"
    f.write_text("a = 1\n", encoding="utf-8")
    assert shell_lint_file(f) == []


def test_patch_fuzzy_keeps_trailing_newline(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    f = ws / "m.py"
    f.write_text("def f(x):\n    if x:\n        return 1\n    return 0\n", encoding="utf-8")
    res = patch_file(
        ws, "m.py", "  if x:\n    return 1\n  return 0", "  if x:\n    return 2\n  return 0"
    )
    assert res["strategy"] == "fuzzy-indent"
    assert f.read_text(encoding="utf-8").endswith("return 0\n")
