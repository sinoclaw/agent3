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

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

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
FILE_TOOLS = frozenset({"ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep"})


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
            except Exception:  # noqa: BLE001
                continue
            if not _inside(p):
                out.append(tok)
        return out

    # -- classification --------------------------------------------------------
    def check(self, tool_name: str, args: dict[str, Any] | None = None) -> tuple[str, str]:
        """Return ``(decision, reason)`` for a tool call."""
        args = args or {}
        if self.mode == "off":
            return ALLOW, ""

        if tool_name == "execute":
            if self.mode == "strict":
                return DENY, "shell execution is disabled in strict mode"
            if self.mode == "system":
                return self._check_shell_system(str(args.get("command", "")))
            return self._check_shell(str(args.get("command", "")))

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

    #: read-only pip subcommands \u2014 allowed without approval (pip install still needs it)
    SAFE_PIP_SUBCOMMANDS = frozenset({"list", "show", "freeze", "--version", "-V", "--help", "-h"})

    def _within_roots(self, raw_path: str) -> bool:
        roots = [r for r in [self.workspace, *self.extra_paths] if r is not None]
        try:
            raw = Path(raw_path).expanduser()
            if raw.is_absolute() and os.path.normpath(str(raw)) and any(
                Path(os.path.normpath(str(raw))) == r or r in Path(os.path.normpath(str(raw))).parents for r in roots
            ):
                return True
            p = raw.resolve()
        except Exception:  # noqa: BLE001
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
            if first in ("pip", "pip3") and len(parts) > 1 and parts[1] in self.SAFE_PIP_SUBCOMMANDS:
                return ALLOW, ""
            # absolute/relative binary whose basename is allowlisted and lives inside our roots
            # (e.g. /data/envs/agent3/bin/python -m pytest)
            if "/" in first and Path(first).name in SHELL_ALLOW_PREFIXES and self._within_roots(first):
                return ALLOW, ""
            return ASK, f"command `{first}` is not on the allowlist"
        return ALLOW, ""

    def _check_shell_system(self, command: str) -> tuple[str, str]:
        """System mode: unrestricted shell — only catastrophe is denied, risky ops ask."""
        cmd = command.strip()
        if not cmd:
            return DENY, "empty command"
        for pat, why in (*SYSTEM_DENY_SHELL, *self.extra_deny):
            if re.search(pat, cmd):
                return DENY, f"shell command blocked ({why})"
        for pat, why in (*SYSTEM_ASK_SHELL, *ASK_SHELL):
            if re.search(pat, cmd):
                return ASK, f"needs approval ({why})"
        return ALLOW, ""

    def _check_shell(self, command: str) -> tuple[str, str]:
        cmd = command.strip()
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
                except Exception:  # noqa: BLE001
                    ok = False
                decision = ALLOW if ok else DENY
                reason = (reason or "") + (" [approved]" if ok else " [rejected]")
        from . import guard

        self.events.append(
            {
                "tool": tool_name,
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

        def wrap_tool_call(self, request, handler):  # noqa: ANN001, ANN202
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
            except Exception:  # noqa: BLE001
                pass
            if decision == ALLOW:
                result = handler(request)
                # tool output must not carry credentials back into the conversation/history
                if self.policy.mode != "off" and os.environ.get("AGENT3_GUARD_OUTPUT", "secrets") != "off":
                    content = getattr(result, "content", None)
                    if isinstance(content, str) and content:
                        scrubbed = guard.redact_secrets(content)
                        if scrubbed != content:
                            try:
                                result.content = scrubbed
                            except Exception:  # noqa: BLE001
                                pass
                return result
            return ToolMessage(
                content=f"Blocked by agent3 security policy: {reason}",
                tool_call_id=request.tool_call["id"],
                name=tool_name,
                status="error",
            )

    return SecurityMiddleware(policy)
