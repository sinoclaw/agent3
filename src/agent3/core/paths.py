"""Virtual-path normalisation for file tools.

File tools work in *virtual mode*: ``/answer.txt`` means ``<workspace>/answer.txt``.
Models however often assume the container convention and write ``/workspace/answer.txt``,
which the virtual backend faithfully maps to ``<workspace>/workspace/answer.txt`` — the
file is written, the grader looks in ``<workspace>/answer.txt``, and the task scores 0
(observed on eval task ``fy-label``: the answer landed one directory too deep).

This module rewrites that alias away before the tool executes, so ``/workspace/x`` and
``/workspace`` mean ``/x`` and ``/`` in the virtual root.

A second real-machine finding: ``execute`` runs a real shell whose ``pwd`` is the host
workspace path (``/data/agent3/.../sessions/<id>/workspace``), so a model that runs ``pwd``
and then calls ``write_file`` with that absolute path writes into
``<workspace>/data/agent3/.../workspace/x`` — again one (very deep) level too deep.  When
the workspace root is known, leading host paths are folded back onto the virtual root too.

Only absolute paths are touched; relative paths, ``..`` escapes and real shell commands
are left alone.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from langchain_core.messages import ToolCall

#: leading virtual paths models use for "the workspace root"
ALIASES = ("/workspace",)

#: arguments of the file tools that carry a virtual path
PATH_KEYS = ("file_path", "path", "pattern")
FILE_TOOL_NAMES = frozenset(
    {"ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep"}
)


def normalize_virtual_path(path: str, workspace: str | Path | None = None) -> str:
    """``/workspace/a.txt`` → ``/a.txt``; ``/workspace`` → ``/``; anything else unchanged.

    With ``workspace`` given, an absolute host path inside the workspace root
    (``<workspace>/a.txt``) is folded onto the virtual root as well.
    """
    if not isinstance(path, str) or not path.startswith("/"):
        return path
    if workspace is not None:
        root = str(Path(workspace)).rstrip("/")
        if root and (path == root or path.startswith(root + "/")):
            rest = path[len(root) :]
            if not rest:
                return "/"
            return rest if rest.startswith("/") else "/" + rest
    for alias in ALIASES:
        if path == alias:
            return "/"
        if path.startswith(alias + "/"):
            rest = path[len(alias) :]
            while rest.startswith("//"):
                rest = rest[1:]
            return rest
    return path


def normalize_file_args(
    args: dict[str, Any] | None, workspace: str | Path | None = None
) -> dict[str, Any]:
    """Return the args with ``/workspace…`` / host-workspace paths folded onto the virtual root."""
    if not isinstance(args, dict):
        return dict(args or {})
    out = dict(args)
    for key in PATH_KEYS:
        value = out.get(key)
        if isinstance(value, str):
            new = normalize_virtual_path(value, workspace)
            if new != value:
                out[key] = new
    return out


def make_path_middleware(workspace: str | Path | None = None):
    """Middleware rewriting ``/workspace/…`` and host-workspace paths in file-tool arguments."""
    from langchain.agents.middleware.types import AgentMiddleware

    class PathAliasMiddleware(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__()
            self.tools = []

        def wrap_tool_call(self, request, handler):
            call = getattr(request, "tool_call", None) or {}
            if str(call.get("name") or "") in FILE_TOOL_NAMES:
                args = normalize_file_args(call.get("args") or {}, workspace)
                if args != (call.get("args") or {}):
                    request = request.override(tool_call=cast("ToolCall", {**call, "args": args}))
            return handler(request)

    return PathAliasMiddleware()
