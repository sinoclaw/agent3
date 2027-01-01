"""Security layer for agent³: tool policy, shell guard, workspace confinement.

deepagents' ``LocalShellBackend`` runs shell commands directly on the host with
no sandboxing, and filesystem permissions do not cover the ``execute`` tool
(``FilesystemMiddleware`` raises when both are combined).  So the guard lives in
a LangChain agent middleware that classifies every tool call before it runs:

* ``off``      — no checks (old behaviour)
* ``standard`` — shell commands allowed only when they look safe; anything
  suspicious (network, privilege escalation, recursive delete, secret paths,
  absolute paths outside the workspace) is denied or sent to an approver
* ``strict``   — no shell at all (plain ``FilesystemBackend``, no ``execute``
  tool) plus the same path checks for file tools
* ``system``   — Hermes-like: the shell is unrestricted (any command, any path,
  no path jail); only catastrophic commands are denied, risky ones go to the
  approver (in the IM gateway that is a chat reply ``/approve`` or ``/deny``)

The approver callback gets ``(tool_name, args, reason)`` and returns a bool.
Without an approver every ``ask`` decision becomes a denial.
"""

from __future__ import annotations

import ast
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ALLOW = "allow"
ASK = "ask"
DENY = "deny"

#: Shell commands that are never allowed, whatever the mode.
DENY_SHELL: tuple[tuple[str, str], ...] = (
    (r"\brm\s+(-\w+\s+)*-\w*r", "recursive/force delete"),
    (r"\b(mkfs|fdisk|parted|wipefs)\b", "disk formatting"),
    (r"\b(dd)\s+if=", "raw disk copy"),
    (r"\b(shutdown|reboot|halt|poweroff)\b", "system power"),
    (r"\b(sudo|su|doas)\b", "privilege escalation"),
    (r"\b(chmod|chown|chattr)\b", "permission/ownership change"),
    (r"\b(ssh|scp|sftp|rsync|telnet|nc|ncat|socat)\b", "remote access / exfil"),
    (r"\b(curl|wget|http|xh)\b", "network download"),
    (r"\b(systemctl|service|crontab)\b", "system service / scheduler"),
    (r"(?:^|[;&|]\s*)at\s+\S", "system scheduler"),
    (r"\b(git\s+push|git\s+remote\s+(add|set-url))\b", "git remote write"),
    (r"\b(kill|pkill|killall)\b", "process kill"),
    (r"\b(printenv|env)\s*($|\|)", "environment dump"),
    (r"(\.ssh|id_rsa|id_ed25519|authorized_keys)", "ssh key path"),
    (r"(/etc/shadow|/etc/passwd|/root/\.hermes|\.git-credentials|\.netrc)", "secret path"),
    (r"(api[_-]?key|secret[_-]?key|access[_-]?token)", "secret-looking argument"),
    (r"\b(mount|umount|fdisk|losetup)\b", "filesystem mount"),
    (r">\s*/(etc|root|usr|bin|sbin|var|boot)", "redirect into a system path"),
)

#: "system" mode: catastrophic commands that stay denied even with full access.
SYSTEM_DENY_SHELL: tuple[tuple[str, str], ...] = (
    (r"\brm\s+(?:-\w+\s+)*-?\w*r\w*\s+(?:/|/\*|~|~/\*)\s*$", "recursive delete of root/home"),
    (r"\brm\s+.*--no-preserve-root", "rm --no-preserve-root"),
    (r"\b(mkfs|fdisk|parted|wipefs)\b", "disk formatting"),
    (r"\bdd\s+.*of=/dev/", "raw disk write"),
    (r"\b(shutdown|reboot|halt|poweroff)\b", "system power"),
    (r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "fork bomb"),
    (r">\s*/dev/(sd|hd|nvme|vd)", "write to block device"),
)

#: "system" mode: risky commands that need approval (everything else runs).
SYSTEM_ASK_SHELL: tuple[tuple[str, str], ...] = (
    (r"\brm\s+-\w*r", "recursive delete"),
    (r"\b(sudo|su|doas)\b", "privilege escalation"),
    (r"\b(chmod|chown|chattr)\b", "permission/ownership change"),
    (r"\b(systemctl|service|crontab)\b", "system service / scheduler"),
    (r"(?:^|[;&|]\s*)at\s+\S", "system scheduler"),
    (r"\b(ssh|scp|sftp|rsync|telnet|nc|ncat|socat)\b", "remote access / exfil"),
    (r"\b(curl|wget)\b.*\|\s*(ba)?sh", "pipe a download into a shell"),
    (r"\b(curl|wget|http|xh|aria2c|ftp|lftp)\b", "network egress"),
    (r"\b(kill|pkill|killall)\b", "process kill"),
    (r"\b(mount|umount|losetup)\b", "filesystem mount"),
    (r"\b(git\s+push|git\s+remote\s+(add|set-url))\b", "git remote write"),
    (r"(\.ssh|id_rsa|id_ed25519|authorized_keys)", "ssh key path"),
    (r"(/etc/shadow|/etc/passwd)", "credential file"),
    (r">\s*/(etc|boot|usr/lib/systemd)", "redirect into a system config path"),
)

#: "system" mode: read-only forms of a risky command that run WITHOUT asking.
#: Checked per shell segment, after the DENY pass, so an exempt segment inside a
#: compound command (``systemctl is-active x && echo ok``) is allowed on its own.
SYSTEM_READONLY_SYSTEMD = re.compile(
    r"\bsystemctl\s+(?:-\S+\s+)*(?:is-active|is-enabled|is-failed|is-system-running|status|show|cat|"
    r"list-units|list-unit-files|list-timers|list-sockets|list-dependencies|show-environment|--version)\b"
)
#: a request whose host is loopback — that is not egress
LOOPBACK_URL = re.compile(r"(?:https?://)?(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(?:/|\s|$)")
#: the risky ``rm -r`` pattern (kept identical to SYSTEM_ASK_SHELL's entry)
RM_RECURSIVE = re.compile(r"\brm\s+-\w*r")
#: a quoted heredoc (``<<'EOF'``) disables shell expansion: its body is data for the
#: program on the left, never shell words, so it is stripped before classification
_HEREDOC_OPEN = re.compile(r"<<-?\s*(?:'([A-Za-z_]\w*)'|\"([A-Za-z_]\w*)\"|\\?([A-Za-z_]\w*))")
#: interpreters that EXECUTE stdin — a quoted heredoc fed to one of these is shell code,
#: not data, so its body must stay in the scanned text.
SHELL_INTERPRETERS = re.compile(r"\b(?:bash|sh|zsh|dash|ksh|fish|csh|tcsh|busybox)\b")
#: curl/wget proxy flags (-x, -xURL, --proxy URL, --proxy=URL): a loopback proxy can relay
#: to a remote host, so any proxy flag disqualifies the loopback-egress exemption.
_PROXY_FLAG = re.compile(r"(?:^|\s)(?:-x|-x\S|--proxy)(?:\s|=|$)")
#: explicit URL tokens in a segment (scheme://...)
_URL_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^\s'\"<>|;]+")


#: foreground ``sleep N`` (N >= 15s) is a blocking wait, not useful work
_BLOCKING_SLEEP = re.compile(r"(?:^|[;&|]\s*)sleep\s+(\d+(?:\.\d+)?)s?(?=$|[;&|\s])")
MIN_BLOCKING_SLEEP_SECONDS = 15.0


def _foreground_sleep_seconds(command: str) -> float:
    """Largest plain ``sleep N`` duration in a foreground shell command, if any."""
    vals = [float(m.group(1)) for m in _BLOCKING_SLEEP.finditer(command)]
    return max(vals, default=0.0)


#: verbs that stop the running service (``systemctl status`` is not one of them)
_SERVICE_STOP_VERB = re.compile(r"\b(?:restart|stop|kill|try-restart|reload|force-reload)\b")
#: programs that drive the service manager
_SERVICE_DRIVERS = frozenset({"systemctl", "service", "systemd-run"})


def _is_self_restart(seg: str) -> bool:
    """True when one shell segment would stop/restart the gateway that is running it.

    Matched on the *leading* program so prose or grep arguments that merely mention
    ``systemctl restart agent3-gateway`` keep their normal classification.
    """
    tokens = seg.split()
    while tokens and "=" in tokens[0] and not tokens[0].startswith("-"):
        tokens = tokens[1:]  # drop leading VAR=value prefixes
    if not tokens or Path(tokens[0]).name not in _SERVICE_DRIVERS:
        return False
    if not _SERVICE_STOP_VERB.search(seg):
        return False
    unit = (os.environ.get("AGENT3_RESTART_UNIT") or "agent3-gateway").strip() or "agent3-gateway"
    return unit in seg


def _is_loopback_host(host: str) -> bool:
    """True for localhost / loopback IP literals only."""
    import ipaddress

    h = str(host or "").strip().lower().strip("[]")
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _segment_egress_hosts(seg: str) -> list[str] | None:
    """Every host a network client in ``seg`` talks to, or None when unsafe/undeterminable."""
    from urllib.parse import urlparse

    if _PROXY_FLAG.search(seg):
        return None
    hosts: list[str] = []
    for m in _URL_TOKEN.finditer(seg):
        try:
            host = urlparse(m.group(0)).hostname
        except ValueError:
            return None
        if not host:
            return None
        hosts.append(host)
    if hosts:
        return hosts
    # schemeless invocation (``curl localhost:8080/x``): every non-option argument is treated as a target
    tokens = [t for t in seg.split() if not t.startswith("-")]
    if len(tokens) < 2:
        return None
    for tok in tokens[1:]:
        host = tok.split("/", 1)[0]
        if "@" in host:
            host = host.rsplit("@", 1)[1]
        if host.startswith("["):  # [::1]:8080
            host = host[1:].split("]", 1)[0]
        elif ":" in host:
            host = host.rsplit(":", 1)[0]
        hosts.append(host)
    return hosts


def strip_heredoc_bodies(command: str) -> str:
    """Drop the body (and terminator) of heredocs; keep every other line untouched.

    Heredoc bodies are literal text handed to stdin — a python heredoc that *contains*
    ``rm -rf /tmp/x`` in its source is not a shell delete.  Only quoted delimiters
    (``<<'EOF'`` / ``<<\"EOF\"``) are stripped: an unquoted ``<<EOF`` still expands
    ``$(...)`` so it may contain real commands and must keep being scanned.
    """
    lines = command.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        m = re.search(r"<<-?\s*(?:'([A-Za-z_]\w*)'|\"([A-Za-z_]\w*)\")", line)
        if not m:
            continue
        if SHELL_INTERPRETERS.search(line):
            continue  # the heredoc body is executed as shell code — keep scanning it
        delim = m.group(1) or m.group(2)
        while i < len(lines) and lines[i].strip() != delim:
            i += 1
        i += 1  # the terminator line itself
    return "\n".join(out)


#: read-only inspection programs: they print what they read and never execute their
#: arguments, so words like ``systemctl restart`` inside a grep pattern are data.
READONLY_INSPECT_PROGRAMS = frozenset(
    {
        "ls",
        "cat",
        "head",
        "tail",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "pwd",
        "wc",
        "stat",
        "file",
        "diff",
        "du",
        "df",
        "tree",
        "echo",
        "printf",
        "journalctl",
        "dmesg",
        "ps",
        "pgrep",
        "sort",
        "uniq",
        "cut",
        "tr",
        "nl",
        "basename",
        "dirname",
        "readlink",
        "realpath",
        "which",
        "type",
        "uname",
        "uptime",
        "free",
        "nproc",
        "id",
    }
)
#: harmless redirections that do not write anything: 2>/dev/null, 2>&1, >&2
_NULL_REDIRECT = re.compile(r"\d?&?>\s*/dev/null|\d?>&\s*[\d-]+")
_SHELL_SUBST = re.compile(r"\$\(|`|<\(")


def split_segments(cmd: str) -> list[str]:
    """Split a shell command on ``&&`` / ``||`` / ``;`` / ``|`` / newline — outside quotes only.

    The naive ``re.split`` broke ``grep -E "a | b"`` into junk segments whose leading
    token was not the real program (and so looked like a risky command).
    """
    parts: list[str] = []
    buf: list[str] = []
    quote = ""
    i = 0
    n = len(cmd)
    while i < n:
        ch = cmd[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < n:
                buf.append(cmd[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            buf.append(ch)
            buf.append(cmd[i + 1])
            i += 2
            continue
        two = cmd[i : i + 2]
        if two in ("&&", "||"):
            parts.append("".join(buf))
            buf = []
            i += 2
            continue
        if ch in ("|", ";", "\n"):
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


def is_readonly_inspection(seg: str) -> bool:
    """True when one shell segment only READS: no redirect, no substitution, no exec flag."""
    s = _NULL_REDIRECT.sub(" ", seg).strip()
    if not s:
        return False
    if _SHELL_SUBST.search(s) or ">" in s or "<" in s:
        return False
    tokens = s.split()
    while tokens and "=" in tokens[0] and not tokens[0].startswith("-"):
        tokens = tokens[1:]
    if not tokens:
        return False
    prog = Path(tokens[0]).name
    if prog == "find":
        return not any(
            t in {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fls", "-fprint"}
            for t in tokens[1:]
        )
    if prog == "sed":
        return "-n" in tokens[1:] and not any(t.startswith("-i") for t in tokens[1:])
    if prog == "git":
        return _git_subcommand(tokens) in _READ_ONLY_GIT_SUBCOMMANDS
    if prog == "systemctl":
        return bool(SYSTEM_READONLY_SYSTEMD.search(s))
    if prog == "agent3":
        # agent3 --version / agent3 doctor only read state; other subcommands do work
        sub = next((t for t in tokens[1:] if not t.startswith("-")), "")
        if sub:
            return sub in {"version", "doctor"}
        return any(t in {"--version", "-V", "--help", "-h"} for t in tokens[1:])
    return prog in READONLY_INSPECT_PROGRAMS


def _all_readonly(command: str) -> bool:
    """True when EVERY segment of a command string is a read-only inspection."""
    segs = split_segments(command)
    return bool(segs) and all(is_readonly_inspection(seg) for seg in segs)


#: Shell commands that need approval from a human (or ``--yes``).
ASK_SHELL: tuple[tuple[str, str], ...] = (
    (r"\b(pip|pip3|uv)\s+(install|uninstall)\b", "package install"),
    (r"\b(apt|apt-get|apt-cache|dpkg)\b", "system package manager"),
    (r"\b(npm|pnpm|yarn)(\s+\w+)?\s+(install|add|remove)\b", "node package install"),
)

#: First word of a shell command that may run without asking (standard mode).
SHELL_ALLOW_PREFIXES: tuple[str, ...] = (
    "ls",
    "cat",
    "head",
    "tail",
    "wc",
    "grep",
    "rg",
    "find",
    "echo",
    "pwd",
    "sort",
    "uniq",
    "cut",
    "tr",
    "sed",
    "awk",
    "diff",
    "mkdir",
    "cp",
    "mv",
    "touch",
    "date",
    "jq",
    "which",
    "test",
    "true",
    "python3",
    "python",
    "pytest",
)

#: Tools that touch the filesystem through virtual paths (``/foo`` = workspace/foo).
FILE_TOOLS = frozenset(
    {"ls", "read_file", "write_file", "edit_file", "patch", "delete", "glob", "grep"}
)

# ---------------------------------------------------------------------------
# Execution tiers: safe / local / high
# ---------------------------------------------------------------------------
#: Read-only inspection / browsing tools that never need a confirmation.
TIER_SAFE = "safe"
TIER_LOCAL = "local"
TIER_HIGH = "high"
SAFE_TIER_TOOLS = frozenset(
    {
        "ls",
        "read_file",
        "glob",
        "grep",
        "web_search",
        "web_extract",
        "browser_navigate",
        "browser_snapshot",
        "browser_screenshot",
        "browser_links",
        "memory_recall",
        "memory_search",
        "memory_list",
        "memory_search_pages",
        "memory_list_pages",
        "memory_read_page",
        "session_search",
        "session_read",
        "cron_list",
    }
)
#: Tools whose very use is a high-risk action (each call must be confirmed separately).
HIGH_RISK_TOOLS = frozenset(
    {
        "cron_add",
        "cron_remove",
        "delegate_task",
        "request_restart",
        "claude_code",
        "computer_use",
    }
)
#: Files that hold agent/service configuration or credentials.  Writing them is high risk.
SENSITIVE_PATH_NAMES = frozenset(
    {
        ".env",
        "agent3-gateway.env",
        "agent3-gateway.yaml",
        "agent3-gateway.yml",
        "providers.yaml",
        "providers.yml",
        "approval_whitelist.json",
        ".git-credentials",
        ".netrc",
        "id_rsa",
        "id_ed25519",
        "authorized_keys",
        "config.yaml",
        "config.yml",
    }
)
_SHELL_WRITE_RE = re.compile(
    r"(?:>>?|\btee\b|\bsed\s+-i|\bcp\b|\bmv\b|\brm\b|\bchmod\b|\bchown\b|\btouch\b|"
    r"\btruncate\b|\binstall\b)"
)
_PATH_TOKEN_RE = re.compile(r"[~./][\w./@+\-]*")
_GIT_OPTS_WITH_ARG = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix"}
)
_GIT_MUTATING_SUBCOMMANDS = frozenset(
    {"commit", "push", "tag", "rebase", "merge", "reset", "cherry-pick", "revert"}
)
_SYSTEMCTL_MUTATING = re.compile(
    r"\b(?:restart|stop|start|enable|disable|reload|force-reload|try-restart|"
    r"daemon-reload|mask|unmask|kill|isolate)\b"
)
#: raw textual fallback for commands embedded in execute_code (e.g. subprocess.run("git commit")).
_CODE_HIGH_RISK_RE = re.compile(
    r"(?i)\bgit\b[^\n;&|]{0,100}\b(?:commit|push|tag|rebase|merge|reset)\b|"
    r"\b(?:systemctl|service)\s+(?:restart|stop|start|enable|disable|daemon-reload|reload)\b|"
    r"(?:^|[;&|\s])(?:crontab|systemd-run)\b"
)
_CODE_WRITE_RE = re.compile(
    r"(?:write_text|write_bytes|shutil\.(?:copy|move)|os\.(?:remove|unlink|rename|replace)|"
    r"open\s*\([^)]*,\s*['\"](?:w|a|x)['\"])"
)


def _is_sensitive_path(path: str) -> bool:
    raw = str(path or "").strip().strip("'\"")
    if not raw:
        return False
    p = raw.replace("\\", "/")
    if p == "/etc" or p.startswith("/etc/"):
        return True
    if "/.ssh/" in "/" + p or p in ("~/.ssh", "/root/.ssh"):
        return True
    name = p.rsplit("/", 1)[-1]
    if name in SENSITIVE_PATH_NAMES:
        return True
    return name.startswith(".env.")


def _git_subcommand(tokens: list[str]) -> str:
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok in _GIT_OPTS_WITH_ARG:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok
    return ""


def _high_risk_shell(command: str) -> str:
    """Return a short reason when a shell command performs a high-risk action."""
    cmd = strip_heredoc_bodies(str(command or "")).strip()
    if not cmd:
        return ""
    segments = split_segments(cmd)
    # read-only inspection (grep/journalctl/cat …) cannot execute its arguments: a
    # pattern that merely *names* `systemctl restart` is data, not an action
    meaningful = [seg for seg in segments if not is_readonly_inspection(seg)]
    for seg in segments:
        tokens = seg.split()
        while tokens and "=" in tokens[0] and not tokens[0].startswith("-"):
            tokens = tokens[1:]
        if not tokens:
            continue
        prog = Path(tokens[0]).name
        if prog == "git":
            sub = _git_subcommand(tokens)
            if sub in _GIT_MUTATING_SUBCOMMANDS:
                return f"git {sub}"
            if sub == "remote" and any(
                t in {"add", "remove", "rm", "set-url", "rename"} for t in tokens
            ):
                return "git remote write"
        if prog in {"systemctl", "service", "systemd-run"} and (
            prog == "systemd-run" or _SYSTEMCTL_MUTATING.search(seg)
        ):
            return f"{prog} mutating"
        if prog in {"crontab", "at"}:
            return f"{prog} scheduler"
    if _SHELL_WRITE_RE.search(cmd) or _CODE_WRITE_RE.search(cmd):
        for m in _PATH_TOKEN_RE.finditer(cmd):
            tok = m.group(0).strip("'\"")
            if _is_sensitive_path(tok):
                return f"config/credential write: {tok}"
    # catch commands hidden in `bash -c "..."`, `python -c "...os.system(...)"`, etc.
    residual = " ; ".join(meaningful)
    if _CODE_HIGH_RISK_RE.search(residual):
        return "high-risk shell command"
    return ""


def _strip_inspection_literals(code: str) -> str:
    """Blank out string literals that are pure read-only inspection commands.

    ``subprocess.run("journalctl ... | grep -E 'agent3-gateway.service:'")`` is a probe,
    not a service action; the arguments of grep/journalctl can name anything.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code
    out = code
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value.strip()
            if len(text) >= 6 and _all_readonly(text):
                out = out.replace(node.value, " " * len(node.value))
    return out


def _code_high_risk(code: str) -> str:
    """High-risk actions in execute_code, ignoring read-only inspection literals."""
    stripped = _strip_inspection_literals(code)
    why = _high_risk_shell(stripped)
    if why:
        return str(why)
    if _CODE_HIGH_RISK_RE.search(stripped):
        return "high-risk shell command"
    return ""


def action_tier(tool_name: str, args: dict[str, Any] | None = None) -> tuple[str, str]:
    """Classify a tool call as ``safe`` / ``local`` / ``high`` (plus a short risk detail).

    High-risk calls (commit/push, service restart, cron, delegation, config/credential
    writes) are confirmed per action: the ``--auto-approve-tools`` whitelist and the
    "session / always" approval scopes never skip or remember them.
    """
    args = args or {}
    if tool_name in HIGH_RISK_TOOLS:
        return TIER_HIGH, f"tool `{tool_name}`"
    if tool_name in ("execute", "process_start"):
        why = _high_risk_shell(str(args.get("command", "") or ""))
        if why:
            return TIER_HIGH, why
    if tool_name == "execute_code":
        code = str(args.get("code", "") or "")
        why = _code_high_risk(code)
        if why:
            return TIER_HIGH, why
    if tool_name in ("write_file", "edit_file", "patch", "delete"):
        path = str(args.get("file_path") or args.get("path") or "")
        if _is_sensitive_path(path):
            return TIER_HIGH, f"config/credential write: {path}"
    if tool_name in SAFE_TIER_TOOLS:
        return TIER_SAFE, ""
    return TIER_LOCAL, ""


#: tools that mutate local files or long-lived state (blocked for a look/check-only turn)
READ_ONLY_DENY_TOOLS = frozenset(
    {
        "write_file",
        "edit_file",
        "patch",
        "delete",
        "memory_save",
        "request_restart",
        "delegate_task",
    }
)

#: read-only turns reuse the same inspection classifier as the shell policy
#: (``is_readonly_inspection``): ls/cat/grep/ps/journalctl/systemctl status/git log/…
#: instead of a tiny second allowlist that blocked legitimate probes.
_READ_ONLY_GIT_SUBCOMMANDS = frozenset(
    {"status", "log", "diff", "show", "rev-parse", "describe", "ls-files", "blame"}
)
_READONLY_CODE_DENY_MODULES = frozenset(
    {
        "subprocess",
        "os",
        "shutil",
        "socket",
        "signal",
        "ctypes",
        "tempfile",
        "multiprocessing",
        "threading",
        "importlib",
        "builtins",
    }
)
_READONLY_CODE_DENY_ATTRS = frozenset(
    {
        "write",
        "write_text",
        "write_bytes",
        "writelines",
        "unlink",
        "rmdir",
        "rename",
        "replace",
        "mkdir",
        "makedirs",
        "chmod",
        "chown",
        "touch",
        "remove",
        "rmtree",
        "move",
        "copy",
        "copyfile",
        "copy2",
        "symlink_to",
        "hardlink_to",
        "truncate",
        "system",
        "popen",
        "putenv",
        "kill",
        "send_file",
    }
)


def _code_is_inspection_only(code: str) -> bool:
    """True when an execute_code snippet only reads (no writes, no subprocess, no eval)."""
    try:
        tree = ast.parse(str(code or ""))
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in _READONLY_CODE_DENY_ATTRS:
            return False
        if isinstance(node, ast.Name) and node.id in {
            "exec",
            "eval",
            "compile",
            "__import__",
        }:
            return False
        if isinstance(node, ast.Call):
            func = node.func
            name = (
                func.id
                if isinstance(func, ast.Name)
                else func.attr
                if isinstance(func, ast.Attribute)
                else ""
            )
            if name == "open":
                mode = ""
                if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                    mode = str(node.args[1].value)
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        mode = str(kw.value.value)
                if any(ch in mode for ch in "wax+"):
                    return False
        if isinstance(node, ast.Import) and any(
            a.name.split(".")[0] in _READONLY_CODE_DENY_MODULES for a in node.names
        ):
            return False
        if (
            isinstance(node, ast.ImportFrom)
            and node.module
            and node.module.split(".")[0] in _READONLY_CODE_DENY_MODULES
        ):
            return False
    return True


_LOOK_CHECK_RE = re.compile(
    r"(看看|看下|看一下|查一下|查下|检查|巡检|查看|什么情况|状态|有没有异常|最近怎么样|"
    r"\breview\b|\bcheck\b|\bstatus\b|\blook\b)",
    re.IGNORECASE,
)
_MUTATE_INTENT_RE = re.compile(
    r"(修|改|搞|做|提交|推送|发布|重启|部署|更新|升级|处理|解决|写|删|创建|迁移|优化|"
    r"\bfix\b|\bcommit\b|\bpush\b|\brestart\b|\bdeploy\b|\bupdate\b|\binstall\b|"
    r"\bbuild\b|\bwrite\b|\bdelete\b)",
    re.IGNORECASE,
)


def is_read_only_request(text: str) -> bool:
    """True when a chat message is a pure look/check/status request (no change verbs)."""
    s = str(text or "").strip()
    if not s:
        return False
    return bool(_LOOK_CHECK_RE.search(s)) and not bool(_MUTATE_INTENT_RE.search(s))


@dataclass
class SecurityPolicy:
    """Decision table for one agent run."""

    mode: str = "standard"  # "off" | "standard" | "strict"
    workspace: Path | None = None
    approver: Callable[[str, dict[str, Any], str], bool] | None = None
    extra_deny: list[tuple[str, str]] = field(default_factory=list)
    #: extra directories treated as "inside" (e.g. agent3's own source repo)
    extra_paths: list[Path] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    #: set for one look/check/status turn: deny writes, commits, pushes and restarts
    read_only: bool = False

    def __post_init__(self) -> None:
        if self.mode not in ("off", "standard", "strict", "system"):
            raise ValueError(f"unknown security mode: {self.mode!r}")
        if self.workspace is not None:
            self.workspace = Path(self.workspace).resolve()
        self.extra_paths = [Path(p).expanduser().resolve() for p in self.extra_paths]

    # -- helpers ---------------------------------------------------------------
    def _outside_paths(self, command: str) -> list[str]:
        """Absolute or home-relative tokens that point outside the workspace."""
        if self.workspace is None:
            return []
        roots = [self.workspace, *self.extra_paths]

        def _inside(p: Path) -> bool:
            return any(p == r or r in p.parents for r in roots)

        out: list[str] = []
        for tok in re.findall(r"(?<![\w-])(~?/[\w./+@*-]*)", command):
            if tok.strip() in ("/", "~/"):
                continue  # a bare slash in prose (echo "a / b") is not a path
            try:
                raw = Path(tok).expanduser()
                # lexical check first: venv binaries are symlinks (…/bin/python -> /usr/bin/python3.12)
                if raw.is_absolute() and _inside(Path(os.path.normpath(str(raw)))):
                    continue
                p = raw.resolve()
            except Exception:  # noqa: S112  (unresolvable path: treat as outside)
                continue
            if not _inside(p):
                out.append(tok)
        return out

    # -- classification --------------------------------------------------------
    def check(self, tool_name: str, args: dict[str, Any] | None = None) -> tuple[str, str]:
        """Return ``(decision, reason)`` for a tool call, including the high-risk tier gate."""
        args = args or {}
        if self.mode == "off":
            return ALLOW, ""
        if tool_name == "execute":
            cmd = str(args.get("command", "") or "").strip()
            if not cmd and args.get("code"):
                return DENY, (
                    "execute needs a shell command in `command`; you passed `code` — "
                    "use execute_code(code=...) for Python, or execute(command=...) for shell"
                )
        decision, reason = self._check_base(tool_name, args)
        if decision != DENY:
            tier, detail = action_tier(tool_name, args)
            if tier == TIER_HIGH:
                return ASK, (
                    f"high-risk action ({detail}): explicit per-action confirmation required"
                )
        return decision, reason

    def _check_base(self, tool_name: str, args: dict[str, Any] | None = None) -> tuple[str, str]:
        args = args or {}
        if self.mode == "off":
            return ALLOW, ""

        if self.read_only:
            decision, reason = self._check_read_only(tool_name, args)
            if decision != ALLOW:
                return decision, reason

        if tool_name == "computer_use":
            if self.mode == "strict":
                return DENY, "computer_use is disabled in strict mode"
            return ASK, "needs approval (desktop control via computer_use)"

        if tool_name == "claude_code":
            if self.mode == "strict":
                return DENY, "claude_code is disabled in strict mode"
            return ASK, "needs approval (nested Claude Code agent)"

        if tool_name == "execute":
            secs = _foreground_sleep_seconds(str(args.get("command", "")))
            if secs >= MIN_BLOCKING_SLEEP_SECONDS:
                return DENY, (
                    f"blocking foreground sleep ({secs:g}s) is disabled: do not wait in the turn; "
                    "run long work with process_start/background, or report status and check later"
                )

        if tool_name in ("execute", "process_start"):
            if self.mode == "strict":
                return DENY, "shell execution is disabled in strict mode"
            if self.mode == "system":
                return self._check_shell_system(str(args.get("command", "")))
            return self._check_shell(str(args.get("command", "")))

        if tool_name == "execute_code":
            # a Python kernel is arbitrary code execution: judge the script's text exactly like a
            # shell command (same deny/ask patterns), never let it slip through as a plain tool
            if self.mode == "strict":
                return DENY, "code execution is disabled in strict mode"
            if self.mode == "system":
                return self._check_shell_system(str(args.get("code", "")))
            return self._check_shell(str(args.get("code", "")))

        if self.mode == "system":
            return ALLOW, ""

        if tool_name in FILE_TOOLS:
            path = str(args.get("file_path") or args.get("path") or "")
            if ".." in Path(path.replace("\\", "/")).parts:
                return DENY, f"path escapes the workspace: {path!r}"
            if path.startswith("/") and self.workspace is not None:
                # virtual path: /x maps to workspace/x — always inside
                pass
            return ALLOW, ""

        return ALLOW, ""

    def _check_read_only(self, tool_name: str, args: dict[str, Any]) -> tuple[str, str]:
        """Gate for a look/check/status turn: allow inspection, deny anything that writes."""
        if tool_name in READ_ONLY_DENY_TOOLS or tool_name.startswith(
            ("cron_", "kanban_", "process_")
        ):
            return DENY, (
                "read-only request: only inspect and report; do not modify files, "
                "save memory, delegate work or restart. Wait for an explicit fix/work request."
            )
        if tool_name == "execute_code":
            if _code_is_inspection_only(str(args.get("code", "") or "")):
                return ALLOW, ""
            return DENY, (
                "read-only request: execute_code is limited to inspection (no file writes, "
                "no subprocess, no os/shutil/socket imports); use read_file / ls / glob / grep "
                "inside the snippet, or run a read-only shell command with execute."
            )
        if tool_name != "execute":
            return ALLOW, ""
        cmd = str(args.get("command", "") or "").strip()
        if not cmd:
            return DENY, "read-only request: empty shell command"
        segs = split_segments(cmd)
        if not segs or not all(is_readonly_inspection(seg) for seg in segs):
            return DENY, (
                "read-only request: only read-only inspection commands are allowed "
                "(ls/cat/grep/ps/journalctl/systemctl status/git status/log…); "
                "no redirects, substitutions or mutations."
            )
        return ALLOW, ""

    #: read-only pip subcommands \u2014 allowed without approval (pip install still needs it)
    SAFE_PIP_SUBCOMMANDS = frozenset({"list", "show", "freeze", "--version", "-V", "--help", "-h"})

    def _within_roots(self, raw_path: str) -> bool:
        roots = [r for r in [self.workspace, *self.extra_paths] if r is not None]
        try:
            raw = Path(raw_path).expanduser()
            if (
                raw.is_absolute()
                and os.path.normpath(str(raw))
                and any(
                    Path(os.path.normpath(str(raw))) == r
                    or r in Path(os.path.normpath(str(raw))).parents
                    for r in roots
                )
            ):
                return True
            p = raw.resolve()
        except Exception:
            return False
        return any(p == r or r in p.parents for r in roots)

    def _check_simple(self, seg: str) -> tuple[str, str]:
        """Classify one simple command (no shell operators)."""
        outside = self._outside_paths(seg)
        if outside:
            return ASK, "command references paths outside the workspace: " + ", ".join(outside[:3])
        for pat, why in ASK_SHELL:
            if re.search(pat, seg):
                return ASK, f"needs approval ({why})"
        parts = seg.split()
        first = parts[0] if parts else ""
        if first not in SHELL_ALLOW_PREFIXES:
            if (
                first in ("pip", "pip3")
                and len(parts) > 1
                and parts[1] in self.SAFE_PIP_SUBCOMMANDS
            ):
                return ALLOW, ""
            # absolute/relative binary whose basename is allowlisted and lives inside our roots
            # (e.g. /data/envs/agent3/bin/python -m pytest)
            if (
                "/" in first
                and Path(first).name in SHELL_ALLOW_PREFIXES
                and self._within_roots(first)
            ):
                return ALLOW, ""
            return ASK, f"command `{first}` is not on the allowlist"
        return ALLOW, ""

    def _check_shell_system(self, command: str) -> tuple[str, str]:
        """System mode: unrestricted shell — only catastrophe is denied, risky ops ask.

        Read-only forms of a risky command are exempt (see :meth:`_system_segment`): a
        ``systemctl is-active`` probe, a request to a loopback URL, or an ``rm -r`` whose
        targets all live inside the workspace roots.  Everything else in
        ``SYSTEM_ASK_SHELL`` still asks.
        """
        cmd = strip_heredoc_bodies(command).strip()
        if not cmd:
            return DENY, "empty command"
        for pat, why in (*SYSTEM_DENY_SHELL, *self.extra_deny):
            if re.search(pat, cmd):
                return DENY, f"shell command blocked ({why})"
        # whole-command shapes that must not be judged per segment
        if re.search(r"\b(curl|wget)\b.*\|\s*(ba)?sh", cmd):
            return ASK, "needs approval (pipe a download into a shell)"
        segments = split_segments(cmd)
        ask_reason = ""
        for seg in segments:
            decision, reason = self._system_segment(seg)
            if decision == DENY:
                return DENY, reason
            if decision == ASK and not ask_reason:
                ask_reason = reason
        if ask_reason:
            return ASK, ask_reason
        return ALLOW, ""

    def _system_segment(self, seg: str) -> tuple[str, str]:
        """Classify one segment in system mode, honouring the read-only exemptions."""
        if is_readonly_inspection(seg):
            # cat/grep/journalctl/ps … print what they read: a pattern naming
            # `systemctl restart` or `agent3-gateway.service` is data, not an action
            return ALLOW, ""
        if _is_self_restart(seg):
            return DENY, (
                "shell restart of this gateway is blocked: it would kill the in-flight turn and "
                "swallow its reply — call the `request_restart` tool instead (defers the restart "
                "until the reply has been sent)"
            )
        for pat, why in (*SYSTEM_ASK_SHELL, *ASK_SHELL):
            if not re.search(pat, seg):
                continue
            if self._system_exempt(seg, why):
                continue
            return ASK, f"needs approval ({why})"
        return ALLOW, ""

    def _system_exempt(self, seg: str, why: str) -> bool:
        """True when the matched risk is the harmless read-only variant of that command."""
        if why == "system service / scheduler":
            return bool(SYSTEM_READONLY_SYSTEMD.search(seg))
        if why == "network egress":
            if re.search(r"\b(ssh|scp|rsync|nc|telnet)\b", seg):
                return False
            hosts = _segment_egress_hosts(seg)
            return bool(hosts) and all(_is_loopback_host(h) for h in hosts)
        if why == "recursive delete":
            return self._rm_targets_are_ours(seg)
        return False

    def _rm_targets_are_ours(self, seg: str) -> bool:
        """True when every target of an ``rm -r`` is inside the workspace roots."""
        if not RM_RECURSIVE.search(seg):
            return False
        tokens = [t for t in seg.split() if not t.startswith("-")]
        targets = (
            list(tokens[1:])
            if tokens[:1] == ["rm"]
            else [t for t in tokens if t.startswith(("/", "~"))]
        )
        if not targets:
            return False
        roots = [str(r) for r in [self.workspace, *self.extra_paths] if r is not None]
        for raw in targets:
            if any(ch in raw for ch in "*?$`("):
                return False  # a glob could widen past the root — ask instead
            path = os.path.normpath(str(Path(raw).expanduser()))
            if not any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots):
                return False
        return True

    def _check_shell(self, command: str) -> tuple[str, str]:
        cmd = strip_heredoc_bodies(command).strip()
        if not cmd:
            return DENY, "empty command"
        for pat, why in (*DENY_SHELL, *self.extra_deny):
            if re.search(pat, cmd):
                return DENY, f"shell command blocked ({why})"
        # compound commands: every segment must pass on its own (no allow via a trailing `pwd`)
        segments = [s for s in re.split(r"&&|\|\||;|\||\n", cmd) if s.strip()]
        ask_reason = ""
        for seg in segments:
            decision, reason = self._check_simple(seg.strip())
            if decision == DENY:
                return DENY, reason
            if decision == ASK and not ask_reason:
                ask_reason = reason
        if ask_reason:
            return ASK, ask_reason
        return ALLOW, ""

    # -- approval --------------------------------------------------------------
    def decide(self, tool_name: str, args: dict[str, Any] | None = None) -> tuple[str, str]:
        """Classify and resolve ``ask`` via the approver (non-interactive default: deny)."""
        decision, reason = self.check(tool_name, args)
        if decision == ASK:
            if self.approver is None:
                decision = DENY
                reason = (reason or "") + " [no approver: denied]"
            else:
                try:
                    ok = bool(self.approver(tool_name, args or {}, reason))
                except Exception:
                    ok = False
                decision = ALLOW if ok else DENY
                reason = (reason or "") + (" [approved]" if ok else " [rejected]")
        from . import guard

        tier, _detail = action_tier(tool_name, args or {})
        self.events.append(
            {
                "tool": tool_name,
                "tier": tier,
                "args": guard.scrub_value(args or {}),
                "decision": decision,
                "reason": guard.scrub(str(reason or ""), pii=False),
            }
        )
        return decision, reason


def make_security_middleware(policy: SecurityPolicy):
    """Build a LangChain AgentMiddleware that enforces ``policy`` on tool calls."""
    from langchain.agents.middleware.types import AgentMiddleware
    from langchain_core.messages import ToolMessage

    class SecurityMiddleware(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self, p: SecurityPolicy) -> None:
            super().__init__()
            self.policy = p
            self.tools = []

        def wrap_tool_call(self, request, handler):
            from . import guard

            tool_name = request.tool_call["name"]
            args = request.tool_call.get("args") or {}
            decision, reason = self.policy.decide(tool_name, args)
            logging.getLogger("agent3.tools").info(
                "tool=%s args=%s decision=%s%s",
                tool_name,
                guard.scrub(str(args)[:200]),
                decision,
                f" ({reason})" if reason else "",
            )
            try:  # observability must never break a tool call
                from ..infra import obs

                obs.record(
                    "tool",
                    tool=tool_name,
                    decision=decision,
                    reason=(reason or "")[:200],
                    args=str(args)[:200],
                )
            except Exception:
                pass
            if decision == ALLOW:
                result = handler(request)
                # tool output must not carry credentials back into the conversation/history
                if (
                    self.policy.mode != "off"
                    and os.environ.get("AGENT3_GUARD_OUTPUT", "secrets") != "off"
                    and isinstance(result, ToolMessage)
                    and isinstance(result.content, str)
                    and result.content
                ):
                    scrubbed = guard.redact_secrets(result.content)
                    if scrubbed != result.content:
                        result = result.model_copy(update={"content": scrubbed})
                return result
            return ToolMessage(
                content=f"Blocked by agent3 security policy: {reason}",
                tool_call_id=request.tool_call["id"],
                name=tool_name,
                status="error",
            )

    return SecurityMiddleware(policy)
