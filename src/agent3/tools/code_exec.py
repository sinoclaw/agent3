"""``execute_code`` — run a Python script that can call tools (programmatic tool calling).

One model step writes a script; the script runs in a **persistent kernel** process
for the workspace (variables survive between calls) and calls agent tools as plain
Python functions — ``web_search(query="…")``, ``read_file(file_path="…")`` — instead
of one tool round-trip per call.  Only the script's stdout/stderr come back.

The kernel is a child process (``_code_kernel.py``) talking JSON lines over two
pipes: the script runs on its own thread of control, and each tool call is a
request to this process, which invokes the *real* tool object and returns the
result.  RPC tools are a fixed allowlist (file + web + memory, **no shell**): the
kernel bypasses the per-call middleware, so it must never reach ``execute`` or
anything approval-gated.  The ``execute_code`` call itself is checked by the
security policy like a shell command (see ``core/security.py``).
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import select
import shlex
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain.tools import ToolRuntime

log = logging.getLogger("agent3.code_exec")

#: Tools a script may call back into.  Deliberately excludes the shell / approval-gated ones.
RPC_TOOLS: tuple[str, ...] = (
    "read_file",
    "write_file",
    "edit_file",
    "patch",
    "ls",
    "glob",
    "grep",
    "web_search",
    "web_extract",
    "memory_recall",
    "memory_save",
)

MAX_STDOUT_CHARS = 50_000
MAX_STDERR_CHARS = 10_000
MAX_TOOL_CALLS = 50
DEFAULT_TIMEOUT = 120.0
KERNEL_PATH = Path(__file__).with_name("_code_kernel.py")


def _env() -> dict[str, str]:
    """Environment for the kernel: the agent3 interpreter first on PATH, no inherited secrets."""
    from ..core.substrate import shell_env

    return shell_env()


class _LineReader:
    """Read one JSON line at a time from a pipe fd, with a deadline."""

    def __init__(self, fd: int) -> None:
        self.fd = fd
        self._buf = b""

    def readline(self, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + max(timeout, 0.0)
        while b"\n" not in self._buf:
            remain = deadline - time.monotonic()
            if remain <= 0:
                raise TimeoutError
            ready, _, _ = select.select([self.fd], [], [], remain)
            if not ready:
                raise TimeoutError
            chunk = os.read(self.fd, 65536)
            if not chunk:
                raise EOFError("kernel closed its output")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return json.loads(line.decode("utf-8", "replace"))


@dataclass
class Kernel:
    """One live kernel process for a workspace."""

    workspace: Path
    log_path: Path
    proc: subprocess.Popen
    req_fd: int
    reader: _LineReader
    calls: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def send(self, msg: dict[str, Any]) -> None:
        os.write(self.req_fd, (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))

    def alive(self) -> bool:
        return self.proc.poll() is None

    def close(self) -> None:
        try:
            self.send({"type": "shutdown"})
        except Exception:
            pass
        try:
            self.proc.wait(timeout=2)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        for fd in (self.req_fd, self.reader.fd):
            try:
                os.close(fd)
            except OSError:
                pass

    def log_tail(self, limit: int = 800) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return text[-limit:].strip()


_KERNELS: dict[str, Kernel] = {}
_KERNELS_LOCK = threading.Lock()


def _start_kernel(workspace: Path) -> Kernel:
    req_r, req_w = os.pipe()
    resp_r, resp_w = os.pipe()
    log_path = workspace / ".agent3" / "exec_kernel.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(log_path, "wb")  # noqa: SIM115  (kept open by the child for its lifetime)
    argv = [sys.executable, "-u", "-B", str(KERNEL_PATH), str(req_r), str(resp_w)]
    try:
        from ..core.sandbox import (
            ensure_sandbox_supported,
            extra_rw_paths,
            sandbox_enabled,
            sandbox_net_isolated,
            wrap_command,
        )

        if sandbox_enabled():
            ensure_sandbox_supported()
            wrapped = wrap_command(
                shlex.join(argv),
                workspace,
                extra_rw=extra_rw_paths(),
                net=sandbox_net_isolated(),
            )
            argv = ["sh", "-c", wrapped]
    except Exception as exc:
        for fd in (req_r, req_w, resp_r, resp_w):
            try:
                os.close(fd)
            except OSError:
                pass
        log_file.close()
        raise RuntimeError(f"sandboxed execute_code kernel unavailable: {exc}") from exc
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=log_file,
            cwd=str(workspace),
            env=_env(),
            pass_fds=(req_r, resp_w),
        )
    finally:
        os.close(req_r)
        os.close(resp_w)
        log_file.close()
    return Kernel(
        workspace=workspace, log_path=log_path, proc=proc, req_fd=req_w, reader=_LineReader(resp_r)
    )


def kernel_for(workspace: Path | str) -> Kernel:
    """The live kernel for ``workspace`` (started on first use)."""
    key = str(Path(workspace).resolve())
    with _KERNELS_LOCK:
        ker = _KERNELS.get(key)
        if ker is not None and ker.alive():
            return ker
        if ker is not None:
            ker.close()
        ker = _start_kernel(Path(key))
        _KERNELS[key] = ker
        return ker


def shutdown_kernels() -> None:
    """Stop every kernel started in this process (tests / gateway shutdown)."""
    with _KERNELS_LOCK:
        for ker in _KERNELS.values():
            ker.close()
        _KERNELS.clear()


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    head = limit // 2
    tail = limit - head
    omitted = len(text) - limit
    return (
        text[:head] + f"\n…[{omitted} chars omitted]…\n" + text[-tail:],
        True,
    )


def _tool_result(
    runtime: Any, name: str, args: dict[str, Any], policy: Any = None
) -> tuple[str, bool]:
    """Invoke one allowlisted tool from ``runtime.tools``; returns (content, is_error)."""
    if name not in RPC_TOOLS:
        return f"tool `{name}` is not available inside execute_code", True
    if policy is not None:
        from ..core.security import ALLOW

        decision, reason = policy.check(name, args)
        if decision != ALLOW:
            return f"blocked by security policy: {reason or decision}", True
    tools = {getattr(t, "name", ""): t for t in (getattr(runtime, "tools", None) or [])}
    tool = tools.get(name)
    if tool is None:
        return f"tool `{name}` is not available in this session", True
    try:
        out = _invoke(tool, args, runtime)
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}", True
    content = getattr(out, "content", out)
    return str(content), False


def _invoke(tool: Any, args: dict[str, Any], runtime: Any) -> Any:
    """Call ``tool`` with ``args``; deepagents' file tools want the graph runtime injected."""
    fn = getattr(tool, "func", None)
    if fn is not None:
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            params = {}
        if "runtime" in params:
            return fn(runtime=runtime, **args)
    return tool.invoke(args)


def run_code(
    workspace: Path | str,
    code: str,
    runtime: Any = None,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    rpc_tools: tuple[str, ...] = RPC_TOOLS,
    max_tool_calls: int = MAX_TOOL_CALLS,
    policy_holder: dict[str, Any] | None = None,
) -> str:
    """Run ``code`` in the workspace kernel; return the model-visible transcript."""
    ker = kernel_for(workspace)
    with ker.lock:
        if not ker.alive():
            ker = kernel_for(workspace)
        ker.calls = 0
        try:
            ker.send(
                {
                    "id": "1",
                    "code": code,
                    "tools": [
                        n
                        for n in rpc_tools
                        if any(
                            getattr(t, "name", "") == n
                            for t in (getattr(runtime, "tools", None) or [])
                        )
                    ],
                }
            )
            deadline = time.monotonic() + timeout
            while True:
                msg = ker.reader.readline(deadline - time.monotonic())
                if msg.get("type") == "tool_call":
                    ker.calls += 1
                    if ker.calls > max_tool_calls:
                        content, is_error = (
                            f"execute_code tool-call budget exhausted ({max_tool_calls} calls)",
                            True,
                        )
                    else:
                        policy = (
                            policy_holder.get("policy") if isinstance(policy_holder, dict) else None
                        )
                        content, is_error = _tool_result(
                            runtime,
                            str(msg.get("name")),
                            dict(msg.get("args") or {}),
                            policy=policy,
                        )
                    ker.send(
                        {
                            "type": "tool_result",
                            "call_id": msg.get("call_id"),
                            "content": content,
                            "is_error": is_error,
                        }
                    )
                    continue
                break
        except TimeoutError:
            ker.close()
            with _KERNELS_LOCK:
                _KERNELS.pop(str(Path(workspace).resolve()), None)
            return f"⏱ execute_code timed out after {timeout:.0f}s — the kernel was restarted (state lost)."
        except EOFError:
            tail = ker.log_tail()
            ker.close()
            with _KERNELS_LOCK:
                _KERNELS.pop(str(Path(workspace).resolve()), None)
            return "💥 execute_code kernel crashed and was restarted (state lost)." + (
                f"\n--- kernel log ---\n{tail}" if tail else ""
            )
        return _format(msg)


def _format(msg: dict[str, Any]) -> str:
    out = str(msg.get("stdout") or "")
    err = str(msg.get("stderr") or "")
    error = msg.get("error")
    parts: list[str] = []
    if out:
        text, cut = _truncate(out, MAX_STDOUT_CHARS)
        parts.append(text + ("\n…[stdout truncated]" if cut else ""))
    if err:
        text, cut = _truncate(err, MAX_STDERR_CHARS)
        parts.append("--- stderr ---\n" + text + ("\n…[stderr truncated]" if cut else ""))
    if error:
        parts.append("--- error ---\n" + str(error))
    if not parts:
        return "(no output)"
    return "\n".join(parts)


def make_code_exec_tools(
    workspace: Path | str, policy_holder: dict[str, Any] | None = None
) -> list[Any]:
    """Build the ``execute_code`` tool bound to ``workspace``'s persistent kernel."""
    from langchain_core.tools import tool

    timeout = float(os.environ.get("AGENT3_EXEC_TIMEOUT_SECONDS") or DEFAULT_TIMEOUT)

    @tool
    def execute_code(code: str, runtime: ToolRuntime) -> str:
        """Run Python that calls agent3 tools programmatically; stdout/stderr come back.

        Preferred default for file and search work: reading/writing/editing files,
        grep/glob/ls, JSON/YAML/text processing, and any task needing 2+ tool calls
        with logic between them.  Put several operations in one script (read_file,
        write_file, edit_file, patch, grep, glob, ls, web_search, web_extract,
        memory_recall, memory_save) instead of one shell command per step.

        Calls run in a persistent kernel: variables, imports and loaded data survive
        across execute_code calls, so build on earlier work instead of reloading it.
        A timed-out or interrupted call loses that state.  There is no shell here:
        use the `execute` tool for real shell commands (pytest, git, pip, systemctl,
        curl), and combine multiple shell steps into one command with && or a script.
        End the script with an expression to print its repr; use print() otherwise.
        """
        return run_code(workspace, code, runtime, timeout=timeout, policy_holder=policy_holder)

    return [execute_code]
