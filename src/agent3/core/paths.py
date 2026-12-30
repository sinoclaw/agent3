"""Virtual-path normalisation for file tools.

File tools work in *virtual mode*: ``/answer.txt`` means ``<workspace>/answer.txt``.
Models however often assume the container convention and write ``/workspace/answer.txt``,
which the virtual backend faithfully maps to ``<workspace>/workspace/answer.txt`` — the
file is written, the grader looks in ``<workspace>/answer.txt``, and the task scores 0
(observed on eval task ``fy-label``: the answer landed one directory too deep).

This module rewrites that alias away before the tool executes, so ``/workspace/x`` and
``/workspace`` mean ``/x`` and ``/`` in the virtual root.  Only absolute virtual paths
are touched; relative paths, ``..`` escapes and real shell commands are left alone.
"""

from __future__ import annotations

from typing import Any

#: leading virtual paths models use for "the workspace root"
ALIASES = ("/workspace",)

#: arguments of the file tools that carry a virtual path
PATH_KEYS = ("file_path", "path", "pattern")
FILE_TOOL_NAMES = frozenset(
    {"ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep"}
)


def normalize_virtual_path(path: str) -> str:
    """``/workspace/a.txt`` → ``/a.txt``; ``/workspace`` → ``/``; anything else unchanged."""
    if not isinstance(path, str) or not path.startswith("/"):
        return path
    for alias in ALIASES:
        if path == alias:
            return "/"
        if path.startswith(alias + "/"):
            rest = path[len(alias) :]
            while rest.startswith("//"):
                rest = rest[1:]
            return rest
    return path


def normalize_file_args(args: dict[str, Any] | None) -> dict[str, Any]:
    """Return the args with ``/workspace…`` virtual paths folded onto the virtual root."""
    if not isinstance(args, dict):
        return dict(args or {})
    out = dict(args)
    for key in PATH_KEYS:
        value = out.get(key)
        if isinstance(value, str):
            new = normalize_virtual_path(value)
            if new != value:
                out[key] = new
    return out


def make_path_middleware():
    """Middleware rewriting ``/workspace/…`` aliases in file-tool arguments."""
    from langchain.agents.middleware.types import AgentMiddleware

    class PathAliasMiddleware(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__()
            self.tools: list[Any] = []

        def wrap_tool_call(self, request, handler):  # noqa: ANN001, ANN202
            call = getattr(request, "tool_call", None) or {}
            if str(call.get("name") or "") in FILE_TOOL_NAMES:
                args = normalize_file_args(call.get("args") or {})
                if args != (call.get("args") or {}):
                    request = request.override(tool_call={**call, "args": args})
            return handler(request)

    return PathAliasMiddleware()
