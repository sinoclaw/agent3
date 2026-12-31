"""Child-process kernel for ``execute_code`` (JSON lines over two pipes).

Started by :mod:`agent3.tools.code_exec`.  Reads exec requests from ``argv[1]``
(a pipe fd), writes messages to ``argv[2]`` (another pipe fd):

    parent → kernel   {"id": "1", "code": "...", "tools": ["web_search", ...]}
    kernel → parent   {"id": "1", "type": "tool_call", "call_id": "c1", "name": "web_search", "args": {...}}
    parent → kernel   {"type": "tool_result", "call_id": "c1", "content": "...", "is_error": false}
    kernel → parent   {"id": "1", "type": "result", "stdout": "...", "stderr": "...", "error": "..."}

The namespace persists between requests (variables survive), like a REPL.  Each
allowed tool is exposed as a plain function taking keyword arguments.
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import sys
import traceback

_MAX_ERROR_CHARS = 4000


class _Link:
    """Line protocol with the parent process."""

    def __init__(self, req_path: str, resp_path: str) -> None:
        import os

        self.req = os.fdopen(int(req_path), "r", encoding="utf-8")
        self.resp = os.fdopen(int(resp_path), "w", encoding="utf-8")
        self.seq = 0

    def send(self, msg: dict) -> None:
        self.resp.write(json.dumps(msg, ensure_ascii=False, default=str) + "\n")
        self.resp.flush()

    def recv(self) -> dict | None:
        for line in iter(self.req.readline, ""):
            line = line.strip()
            if line:
                return json.loads(line)
        return None

    def call_tool(self, name: str, args: dict) -> str:
        self.seq += 1
        call_id = f"c{self.seq}"
        self.send({"type": "tool_call", "call_id": call_id, "name": name, "args": args})
        while True:
            msg = self.recv()
            if msg is None:
                raise RuntimeError("parent closed the connection")
            if msg.get("type") == "tool_result" and msg.get("call_id") == call_id:
                out = str(msg.get("content", ""))
                if msg.get("is_error"):
                    raise RuntimeError(out)
                return out


def _stub(link: _Link, name: str):
    def call(**kwargs):  # noqa: ANN003, ANN202
        return link.call_tool(name, kwargs)

    call.__name__ = name
    call.__doc__ = f"Call the agent tool `{name}` with keyword arguments."
    return call


def _install_tools(link: _Link, ns: dict, names: list[str]) -> None:
    for name in names:
        if name.isidentifier():
            ns[name] = _stub(link, name)


def _run(code: str, ns: dict) -> tuple[str, str, str | None]:
    out, err = io.StringIO(), io.StringIO()
    error: str | None = None
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            tree = ast.parse(code, mode="exec")
            last = None
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                last = tree.body.pop()
            if tree.body:
                exec(compile(tree, "<execute_code>", "exec"), ns)  # noqa: S102
            if last is not None:
                value = eval(  # noqa: S307
                    compile(ast.Expression(last.value), "<execute_code>", "eval"), ns
                )
                if value is not None:
                    print(repr(value))
        except SystemExit as exc:  # a script calling exit() must not kill the kernel
            error = f"SystemExit({exc.code!r})"
        except BaseException:  # noqa: BLE001  (a script's failure is data, not a crash)
            error = traceback.format_exc(limit=12)[-_MAX_ERROR_CHARS:]
    return out.getvalue(), err.getvalue(), error


def main() -> None:
    if len(sys.argv) < 3:  # noqa: PLR2004
        raise SystemExit("usage: _code_kernel.py <req_fd> <resp_fd>")
    link = _Link(sys.argv[1], sys.argv[2])
    ns: dict = {"__name__": "__main__"}
    ns["__builtins__"] = __builtins__
    while True:
        msg = link.recv()
        if msg is None:
            return
        if msg.get("type") == "shutdown":
            return
        ns["__builtins__"] = __builtins__
        _install_tools(link, ns, list(msg.get("tools") or []))
        stdout, stderr, error = _run(str(msg.get("code", "")), ns)
        link.send(
            {
                "id": msg.get("id"),
                "type": "result",
                "stdout": stdout,
                "stderr": stderr,
                "error": error,
            }
        )


if __name__ == "__main__":
    main()
