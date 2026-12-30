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
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

DEFAULT_FILE = "~/.agent3/processes.json"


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


def start_process(command: str, name: str = "", cwd: str | None = None) -> str:
    """Start ``command`` detached; returns ``pid=… log=…`` (or an error notice)."""
    cmd = str(command or "").strip()
    if not cmd:
        return "process_start: empty command"
    log_path = _log_dir() / f"proc-{int(time.time())}-{os.getpid()}.log"
    try:
        proc = subprocess.Popen(  # noqa: S602  (a shell command is the point of the tool)
            cmd,
            shell=True,
            cwd=cwd or None,
            stdin=subprocess.DEVNULL,
            stdout=open(log_path, "wb"),  # noqa: SIM115  (the child owns the fd)
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except Exception as exc:  # noqa: BLE001
        return f"process_start failed: {type(exc).__name__}: {exc}"
    rows = _load()
    rows.append(
        {
            "pid": proc.pid,
            "name": name or cmd[:60],
            "command": cmd,
            "log": str(log_path),
            "started_at": time.time(),
        }
    )
    _save(rows)
    return f"started pid={proc.pid} name={name or cmd[:60]} log={log_path}"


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
            f"pid={pid} [{state}] name={r.get('name', '')} cmd={str(r.get('command', ''))[:120]}"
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


def kill_process(pid: int) -> str:
    """Terminate a process this store started."""
    pid = int(pid)
    row = _find(pid)
    if row is None:
        return f"(unknown pid {pid})"
    if not _alive(pid):
        return f"pid={pid} is not running"
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        return f"kill failed for pid={pid}: {exc}"
    return f"terminated pid={pid}"


def make_process_tools() -> list[Any]:
    """LangChain tools ``process_start`` / ``process_list`` / ``process_output`` / ``process_kill``."""
    from langchain_core.tools import tool

    @tool
    def process_start(command: str, name: str = "") -> str:
        """Start a long-running command in the background; returns its pid and log path."""
        return start_process(command, name=name)

    @tool
    def process_list() -> str:
        """List background processes started with process_start and whether they are running."""
        return list_processes()

    @tool
    def process_output(pid: int, lines: int = 50) -> str:
        """Show the last lines of a background process' output."""
        return process_output(pid, lines=int(lines))

    @tool
    def process_kill(pid: int) -> str:
        """Terminate a background process started with process_start."""
        return kill_process(pid)

    return [process_start, process_list, process_output, process_kill]
