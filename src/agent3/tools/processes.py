"""Background processes for agent³ (Hermes: ``terminal`` / ``process_manage``).

A chat assistant often needs to start something long-running (a dev server, a
build, a watcher) and look at it later.  The ``execute`` tool is synchronous and
bound by a timeout, so this module adds three small tools backed by detached
``subprocess.Popen`` calls:

* ``process_start(command, name="")`` → start it, return the pid + log path
* ``process_list()``                 → every process this store knows about
* ``process_output(pid, lines=50)``  → tail its log
* ``process_kill(pid)``              → terminate it

State lives in ``$AGENT3_PROCESS_FILE`` (default ``~/.agent3/processes.json``)
and logs in a sibling ``proc/`` directory, so a restart of the gateway does not
forget what is running.  The command string goes through the same security
policy as ``execute`` (see ``core/security.py``): a process is judged on the
shell command it runs, not on the tool name.
"""

from __future__ import annotations

import json
import os
import pty as pty_mod
import shlex
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

DEFAULT_FILE = "~/.agent3/processes.json"
# live handles for this process lifetime (PTY masters / stdin pipes are not serialisable)
_LIVE: dict[int, dict[str, Any]] = {}
_WAIT_POLL = 0.05


def store_path() -> Path:
    return Path(os.environ.get("AGENT3_PROCESS_FILE") or DEFAULT_FILE).expanduser()


def _log_dir() -> Path:
    d = store_path().parent / "proc"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load() -> list[dict[str, Any]]:
    path = store_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _save(rows: list[dict[str, Any]]) -> None:
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _pump_pty(master_fd: int, log_path: Path) -> None:
    """Copy bytes from the PTY master into the log file until EOF/OSError."""
    try:
        with log_path.open("ab") as fh:
            while True:
                try:
                    chunk = os.read(master_fd, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                fh.write(chunk)
                fh.flush()
    except OSError:
        pass
    finally:
        try:
            os.close(master_fd)
        except OSError:
            pass


def start_process(
    command: str,
    name: str = "",
    cwd: str | None = None,
    pty: bool = False,
    workspace: Path | None = None,
) -> str:
    """Start ``command`` detached; returns ``pid=… log=…`` (or an error notice).

    ``pty=True`` allocates a pseudo-terminal so interactive programs see a TTY
    (use :func:`process_send` to type into it); otherwise stdin is a pipe.
    When ``AGENT3_SANDBOX=1`` the background command is run in the same namespace
    sandbox as ``execute`` (workspace = the session workspace, else ``cwd``).
    """
    cmd = str(command or "").strip()
    if not cmd:
        return "process_start: empty command"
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
            base = workspace or (Path(cwd).resolve() if cwd else Path.cwd())
            inner = cmd if not cwd else f"cd {shlex.quote(str(cwd))} && ({cmd})"
            cmd = wrap_command(inner, base, extra_rw=extra_rw_paths(), net=sandbox_net_isolated())
    except Exception as exc:
        return f"process_start failed (sandbox): {type(exc).__name__}: {exc}"
    log_path = _log_dir() / f"proc-{int(time.time())}-{os.getpid()}-{os.urandom(3).hex()}.log"
    master_fd: int | None = None
    try:
        if pty:
            master_fd, slave_fd = pty_mod.openpty()
            proc = subprocess.Popen(  # noqa: S602  (a shell command is the point of the tool)
                cmd,
                shell=True,
                cwd=cwd or None,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                start_new_session=True,
                close_fds=True,
            )
            os.close(slave_fd)
            threading.Thread(target=_pump_pty, args=(master_fd, log_path), daemon=True).start()
        else:
            with log_path.open("wb") as log_fh:
                proc = subprocess.Popen(  # noqa: S602
                    cmd,
                    shell=True,
                    cwd=cwd or None,
                    stdin=subprocess.PIPE,
                    stdout=log_fh,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
    except Exception as exc:
        if master_fd is not None:
            try:
                os.close(master_fd)
            except OSError:
                pass
        return f"process_start failed: {type(exc).__name__}: {exc}"
    _LIVE[int(proc.pid)] = {"proc": proc, "master": master_fd}
    rows = _load()
    rows.append(
        {
            "pid": proc.pid,
            "name": name or cmd[:60],
            "command": cmd,
            "log": str(log_path),
            "started_at": time.time(),
            "pty": bool(pty),
        }
    )
    _save(rows)
    tag = " (pty)" if pty else ""
    return f"started pid={proc.pid} name={name or cmd[:60]} log={log_path}{tag}"


def list_processes() -> str:
    """One line per known process; dead ones are marked and their details kept."""
    rows = _load()
    if not rows:
        return "(no processes started yet)"
    lines = []
    for r in rows:
        pid = int(r.get("pid") or 0)
        state = "running" if _alive(pid) else "exited"
        lines.append(
            f"pid={pid} [{state}]{' (pty)' if r.get('pty') else ''} name={r.get('name', '')} "
            f"cmd={str(r.get('command', ''))[:120]}"
        )
    return "\n".join(lines)


def _find(pid: int) -> dict[str, Any] | None:
    for r in _load():
        if int(r.get("pid") or 0) == int(pid):
            return r
    return None


def process_output(pid: int, lines: int = 50) -> str:
    """Tail of the process' log file."""
    row = _find(int(pid))
    if row is None:
        return f"(unknown pid {pid})"
    log = Path(str(row.get("log") or ""))
    if not log.is_file():
        return f"(pid {pid} has no log file yet)"
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"(cannot read log of pid {pid}: {exc})"
    tail = text.splitlines()[-max(1, int(lines)) :]
    state = "running" if _alive(int(pid)) else "exited"
    return f"pid={pid} [{state}] last {len(tail)} line(s):\n" + "\n".join(tail)


def _exited_code(pid: int) -> int | None:
    """Return exit code if this process object is alive in memory and exited, else None."""
    live = _LIVE.get(int(pid))
    if not live:
        return None
    proc = live.get("proc")
    if proc is None:
        return None
    rc = proc.poll()
    return rc


def process_send(pid: int, text: str, newline: bool = True) -> str:
    """Write ``text`` to a running background process (PTY master or stdin pipe)."""
    pid = int(pid)
    row = _find(pid)
    if row is None:
        return f"(unknown pid {pid})"
    live = _LIVE.get(pid)
    if not live:
        return (
            f"pid={pid} has no live stdin handle (started before gateway restart or already exited); "
            "restart it with process_start"
        )
    proc = live.get("proc")
    if proc is not None and proc.poll() is not None:
        return f"pid={pid} is not running (exit code {proc.poll()})"
    master = live.get("master")
    try:
        payload = str(text or "") + (
            "\r" if newline and master is not None else "\n" if newline else ""
        )
        if master is not None:
            os.write(master, payload.encode("utf-8"))
        else:
            if proc is None or proc.stdin is None:
                return f"pid={pid} stdin is closed"
            proc.stdin.write(payload.encode("utf-8"))
            proc.stdin.flush()
    except OSError as exc:
        return f"process_send failed for pid={pid}: {exc}"
    return f"sent {len(str(text or ''))} char(s) to pid={pid}"


def process_wait(pid: int, timeout: float = 10.0) -> str:
    """Wait up to ``timeout`` seconds for a background process to exit; report exit code."""
    pid = int(pid)
    row = _find(pid)
    if row is None:
        return f"(unknown pid {pid})"
    timeout = max(0.0, min(float(timeout or 0.0), 60.0))
    deadline = time.monotonic() + timeout
    live = _LIVE.get(pid)
    if live and live.get("proc") is not None:
        proc = live["proc"]
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return f"pid={pid} still running after {timeout:g}s"
        return f"pid={pid} exited code={rc}"
    # no live process object (e.g. after restart): poll liveness only
    while time.monotonic() < deadline:
        if not _alive(pid):
            return f"pid={pid} exited (exit code unknown; no live process handle)"
        time.sleep(_WAIT_POLL)
    return f"pid={pid} still running after {timeout:g}s"


def kill_process(pid: int) -> str:
    """Terminate a process this store started."""
    pid = int(pid)
    row = _find(pid)
    if row is None:
        return f"(unknown pid {pid})"
    if not _alive(pid):
        return f"pid={pid} is not running"
    try:
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        return f"kill failed for pid={pid}: {exc}"
    return f"terminated pid={pid}"


def make_process_tools(workspace: Path | None = None) -> list[Any]:
    """LangChain tools for background processes (start/list/output/send/wait/kill)."""
    from langchain_core.tools import tool

    # Note: the tool functions are named *_tool and carry explicit tool names, because a
    # ``def process_output`` here would shadow this module's ``process_output`` inside the
    # factory body and the wrapper would call the BaseTool instead of the function.

    @tool("process_start")
    def process_start_tool(command: str, name: str = "", cwd: str = "", pty: bool = False) -> str:
        """Start a long-running command in the background; returns its pid and log path. Set pty=True for interactive programs that need a terminal (TUI/REPL/prompts); use process_send to type into it."""
        return start_process(
            command, name=name, cwd=cwd or None, pty=bool(pty), workspace=workspace
        )

    @tool("process_list")
    def process_list_tool() -> str:
        """List background processes started with process_start and whether they are running."""
        return list_processes()

    @tool("process_output")
    def process_output_tool(pid: int, lines: int = 50) -> str:
        """Show the last lines of a background process' output."""
        return process_output(pid, lines=int(lines))

    @tool("process_send")
    def process_send_tool(pid: int, text: str, newline: bool = True) -> str:
        """Send text to a running background process (stdin pipe or PTY); newline=True appends Enter."""
        return process_send(pid, text, newline=bool(newline))

    @tool("process_wait")
    def process_wait_tool(pid: int, timeout: float = 10.0) -> str:
        """Wait up to `timeout` seconds for a background process to exit and return its exit code."""
        return process_wait(pid, timeout=float(timeout))

    @tool("process_kill")
    def process_kill_tool(pid: int) -> str:
        """Terminate a background process started with process_start (and its process group)."""
        return kill_process(pid)

    return [
        process_start_tool,
        process_list_tool,
        process_output_tool,
        process_send_tool,
        process_wait_tool,
        process_kill_tool,
    ]
