"""Virtual-path aliases: ``/workspace/x`` must mean ``<workspace>/x``, not ``<workspace>/workspace/x``."""

from __future__ import annotations

from agent3.core.paths import (
    make_path_middleware,
    normalize_file_args,
    normalize_virtual_path,
)


def test_alias_is_folded_onto_the_virtual_root() -> None:
    assert normalize_virtual_path("/workspace/answer.txt") == "/answer.txt"
    assert normalize_virtual_path("/workspace") == "/"
    assert normalize_virtual_path("/workspace/") == "/"
    assert normalize_virtual_path("/workspace//a/b.txt") == "/a/b.txt"
    assert normalize_virtual_path("/workspacex/a") == "/workspacex/a"  # not an alias
    assert normalize_virtual_path("/answer.txt") == "/answer.txt"
    assert normalize_virtual_path("answer.txt") == "answer.txt"  # relative untouched
    assert normalize_virtual_path("workspace/answer.txt") == "workspace/answer.txt"
    assert normalize_virtual_path("") == ""


def test_normalize_file_args_touches_only_path_keys() -> None:
    args = {
        "file_path": "/workspace/out.txt",
        "content": "/workspace stays in the body",
        "offset": 0,
    }
    out = normalize_file_args(args)
    assert out["file_path"] == "/out.txt"
    assert out["content"] == "/workspace stays in the body"
    assert out["offset"] == 0
    # glob pattern and path aliases too
    assert normalize_file_args({"pattern": "/workspace/**/*.py", "path": "/workspace"}) == {
        "pattern": "/**/*.py",
        "path": "/",
    }
    assert normalize_file_args(None) == {}
    same = {"file_path": "/a.txt"}
    assert normalize_file_args(same) == same


class _Call:
    def __init__(self, name: str, args: dict) -> None:
        self.tool_call = {"name": name, "args": args, "id": "c1"}


class _Req:
    def __init__(self, name: str, args: dict) -> None:
        self.tool_call = {"name": name, "args": args, "id": "c1"}

    def override(self, *, tool_call=None) -> _Req:  # noqa: ANN001
        new = _Req(tool_call["name"], tool_call["args"])
        return new


def test_middleware_rewrites_file_tools_and_leaves_others_alone() -> None:
    mw = make_path_middleware()
    seen: list[dict] = []

    def handler(request):  # noqa: ANN001, ANN202
        seen.append(dict(request.tool_call["args"]))
        return "ok"

    mw.wrap_tool_call(
        _Req("write_file", {"file_path": "/workspace/answer.txt", "content": "x"}), handler
    )
    assert seen[-1]["file_path"] == "/answer.txt"

    # execute commands are NOT rewritten (that is the real shell, not the virtual root)
    mw.wrap_tool_call(_Req("execute", {"command": "cat /workspace/answer.txt"}), handler)
    assert seen[-1]["command"] == "cat /workspace/answer.txt"

    # already-normal paths pass through untouched
    mw.wrap_tool_call(_Req("read_file", {"file_path": "/answer.txt"}), handler)
    assert seen[-1]["file_path"] == "/answer.txt"


def test_write_to_workspace_alias_lands_in_the_workspace_root(tmp_path) -> None:
    from deepagents.backends import FilesystemBackend

    from agent3.core.paths import normalize_file_args

    backend = FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True)
    # what the model sends → normalised → written where the grader looks
    args = normalize_file_args({"file_path": "/workspace/answer.txt", "content": "FYS=1"})
    backend.write(args["file_path"], "FYS=1")
    assert (tmp_path / "answer.txt").read_text(encoding="utf-8") == "FYS=1"
    assert not (tmp_path / "workspace").exists()


def test_host_workspace_paths_fold_back_onto_the_virtual_root() -> None:
    """A model that ran ``pwd`` in the shell and then writes that absolute path."""
    ws = "/data/agent3/runs/probe/sessions/abc/workspace"
    assert normalize_virtual_path(f"{ws}/answer.txt", ws) == "/answer.txt"
    assert normalize_virtual_path(ws, ws) == "/"
    assert normalize_virtual_path(ws + "2/answer.txt", ws) == ws + "2/answer.txt"  # not inside
    assert normalize_virtual_path("/etc/passwd", ws) == "/etc/passwd"
    out = normalize_file_args({"file_path": f"{ws}/answer.txt"}, ws)
    assert out["file_path"] == "/answer.txt"


def test_middleware_carries_the_workspace_root() -> None:
    mw = make_path_middleware("/tmp/ws/root")
    seen: list[dict] = []

    def handler(request):  # noqa: ANN001, ANN202
        seen.append(dict(request.tool_call["args"]))
        return "ok"

    mw.wrap_tool_call(
        _Req("write_file", {"file_path": "/tmp/ws/root/answer.txt", "content": "x"}), handler
    )
    assert seen[-1]["file_path"] == "/answer.txt"
