"""Block pip mutations of the virtualenv the RUNNING gateway was started from.

``pip install -e .`` executed with the gateway's own interpreter first uninstalls the
existing ``agent3`` editable install: pip removes every path in its ``RECORD``, which
includes ``<venv>/bin/agent3``.  The already-running process keeps working, so nothing
looks wrong until the next restart — which then dies with systemd ``status=203/EXEC``
(2026-12-31 23:43: the gateway looped 132 → 137 restarts for 12 minutes).

Editable installs already point at ``/data/agent3/src``, so code changes only need a
queued restart.  Reinstalling into the live env is a deliberate maintenance action
(stop the service first); set ``AGENT3_ALLOW_ENV_MUTATION=1`` to let a command through.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
from pathlib import Path

_TRUTHY = {"1", "true", "yes", "on"}
_PIP_NAMES = re.compile(r"^(pip|pip\d[\d.]*|uv)$")
_PY_NAMES = re.compile(r"^python(\d[\d.]*)?$")
_VERBS = {"install", "uninstall"}
_SEGMENTS = re.compile(r"(?:\r?\n|;|&&|\|\||\|)")
_LEAD_WORDS = {"env", "sudo", "nohup", "time", "command", "exec", "xargs"}
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _live_bin_dirs() -> set[Path]:
    """Directories that hold the interpreter/scripts of the running gateway env."""
    roots = {
        sys.prefix,
        os.environ.get("VIRTUAL_ENV") or "",
        str(Path(sys.executable).parent.parent),
    }
    # no symlink resolution: a venv's ``python`` is a link to the base interpreter, and
    # following it would make every bare ``python`` look like some other environment
    return {Path(os.path.abspath(r)) / "bin" for r in roots if r}


def _resolve(token: str, cwd: str) -> Path | None:
    if "/" in token:
        p = Path(token).expanduser()
        if not p.is_absolute():
            p = Path(cwd or ".") / p
        return Path(os.path.abspath(p))
    found = shutil.which(token)
    return Path(os.path.abspath(found)) if found else None


def _pip_invocation(tokens: list[str], cwd: str) -> tuple[Path | None, str] | None:
    """Return (interpreter path, pip verb) when this shell segment mutates through pip."""
    i = 0
    while i < len(tokens) and (
        _ASSIGNMENT.match(tokens[i])
        or tokens[i] in _LEAD_WORDS
        or (i and tokens[i].startswith("-"))
    ):
        i += 1
    if i >= len(tokens):
        return None
    head = tokens[i]
    rest = tokens[i + 1 :]
    base = Path(head).name
    if _PIP_NAMES.match(base):
        verb = next((t for t in rest if t in _VERBS), None)
        return (_resolve(head, cwd), verb) if verb else None
    if _PY_NAMES.match(base):
        for j, tok in enumerate(rest):
            if tok == "-m" and j + 1 < len(rest) and rest[j + 1].split(".")[0] == "pip":
                verb = next((t for t in rest[j + 2 :] if t in _VERBS), None)
                return (_resolve(head, cwd), verb) if verb else None
    return None


def _is_live(path: Path | None, live: set[Path]) -> bool:
    return bool(path) and any(path.parent == d or d in path.parents for d in live)


def _mutates_live_env(command: str, cwd: str) -> bool:
    live = _live_bin_dirs()
    for raw in _SEGMENTS.split(command):
        seg = raw.strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg)
        except ValueError:
            tokens = seg.split()
        hit = _pip_invocation(tokens, cwd)
        if hit is None:
            continue
        interpreter, _verb = hit
        if _is_live(interpreter, live):
            return True
        if any(str(d.parent) in seg for d in live):  # --prefix / --target pointing at the env
            return True
    return False


_REASON = (
    "阻止：这条命令会用网关自己的解释器改动正在运行的虚拟环境（{interp}）。"
    "`pip install` 会先按 RECORD 卸载现有 agent3，把 {bin}/agent3 删掉——当下没事，"
    "但网关下一次重启会以 systemd 203/EXEC 起不来（2026-12-31 23:43 事故：12 分钟里重启循环 132→137 次）。"
    "editable 安装本来就指向 /data/agent3/src，改代码后直接用 request_restart 排重启即可；"
    "确实要重装，请停掉服务再做，或在命令前加 AGENT3_ALLOW_ENV_MUTATION=1。"
)


def pre_tool_use(payload: dict) -> dict | None:
    if payload.get("tool_name") != "execute":
        return None
    if os.environ.get("AGENT3_ALLOW_ENV_MUTATION", "").strip().lower() in _TRUTHY:
        return None
    args = payload.get("tool_input") or {}
    command = str(args.get("command") or "")
    if not command:
        return None
    cwd = str(payload.get("cwd") or os.getcwd())
    if not _mutates_live_env(command, cwd):
        return None
    live_bin = sorted(_live_bin_dirs())[0]
    return {
        "decision": "block",
        "reason": _REASON.format(interp=sys.executable, bin=live_bin),
    }
