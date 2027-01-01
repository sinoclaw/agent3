"""agent³ CLI — entry point and subcommand dispatch.

Subcommands live in sibling modules so this file stays a thin dispatcher:

* :mod:`agent3.cli.agent`  — ``ask`` / ``chat`` (single-run and interactive agent sessions)
* :mod:`agent3.cli.serve`  — ``gateway`` / ``a2a`` / ``cron`` / ``memory`` (long-running + management)
* :mod:`agent3.cli.bench`  — ``demo`` / ``run`` / ``eval`` (Harness² benchmark pipeline)
"""

from __future__ import annotations

import argparse
import os
import sys

from .. import BRAND, SLUG, __version__
from ..infra import config
from .common import make_approver as _make_approver  # noqa: F401  (re-exported for tests/callers)

_COMMANDS = {
    "demo": ("bench", "cmd_demo", "zero-cost stage-0 pipeline"),
    "run": ("bench", "cmd_run", "stage-1 real-model harness optimization"),
    "eval": ("bench", "cmd_eval", "stage-2 eval v1: base rollouts on the auto-graded task set"),
    "memory-eval": ("bench", "cmd_memory_eval", "memory-recall contrast (with/without Hindsight)"),
    "optimize": ("bench", "cmd_optimize", "stage-3 Harness² closed loop on the eval task set"),
    "memory": ("serve", "cmd_memory", "query/save Hindsight long-term memory"),
    "model": ("model", "cmd_model", "list providers; show/set the default model (provider/model)"),
    "skills": (
        "skills",
        "cmd_skills",
        "search/install Hermes-compatible skills into the user library",
    ),
    "plugins": ("plugins", "cmd_plugins", "validate workspace plugins (plugin/*.py + hooks.json)"),
    "harness": (
        "harness",
        "cmd_harness",
        "promote an optimized harness back into a live harness tree (dry-run by default)",
    ),
    "profile": ("profile", "cmd_profile", "isolated agent3 homes: list/current/create/use"),
    "import-agent": (
        "agent_import",
        "cmd_import_agent",
        "import Claude Code/Codex/Cursor instructions/skills/MCP; --sync keeps sources synced",
    ),
    "upgrade": ("upgrade", "cmd_upgrade", "check/apply fast-forward updates from git origin"),
    "security": (
        "security",
        "cmd_security",
        "dependency vulnerability scan via OSV (online + offline cache)",
    ),
    "approvals": (
        "approvals",
        "cmd_approvals",
        "read-only approval history review / whitelist suggestions",
    ),
    "backup": ("ops", "cmd_backup", "back up home (+ runs) to a zip with sha256 sidecar"),
    "import": ("ops", "cmd_import", "verify and restore a backup zip into a home/runs dir"),
    "logs": ("ops", "cmd_logs", "show recent session events (events.jsonl)"),
    "status": ("ops", "cmd_status", "read-only status: model, pause, cron, sessions, ledger"),
    "usage": ("ops", "cmd_usage", "ledger usage by day/model/session (tokens, cost)"),
    "sessions": (
        "ops",
        "cmd_sessions",
        "conversation store: search / reindex SQLite mirror / stats",
    ),
    "prompt-size": (
        "ops",
        "cmd_prompt_size",
        "byte breakdown of prompt inputs for a workspace/session",
    ),
    "completion": ("ops", "cmd_completion", "print bash/zsh/fish shell completion"),
    "ask": ("agent", "cmd_ask", "one-shot agent run (deepagents + harness + memory)"),
    "chat": ("agent", "cmd_chat", "multi-turn agent chat with session log"),
    "gateway": ("serve", "cmd_gateway", "IM gateway via octop-gateway (QQ/TG/Feishu/WeCom/...)"),
    "cron": ("serve", "cmd_cron", "scheduled tasks (agent tools + CLI)"),
    "a2a": ("serve", "cmd_a2a", "A2A v1.0 server (Agent Card + JSON-RPC SendMessage)"),
    "trace": ("serve", "cmd_trace", "show the run ledger (turns, tokens, cost, tool calls)"),
    "metrics": (
        "otel",
        "cmd_metrics",
        "aggregated dashboard: turn health, latency, cost, tools, events",
    ),
    "otel": ("otel", "cmd_otel", "export the local spans to an OTLP collector (or show status)"),
    "prompt-check": (
        "promptcheck",
        "cmd_prompt_check",
        "zero-cost prompt regression gate: harness sections/clauses + skills table",
    ),
    "doctor": (
        "doctor",
        "cmd_doctor",
        "read-only self-diagnosis (config, harness, sessions, cron; --live probes)",
    ),
    "pairing": (
        "pairing",
        "cmd_pairing",
        "IM admission control: list/approve/add/revoke paired chats",
    ),
    "pause": ("serve", "cmd_pause", "kill switch: pause gateway work (chat, cron, A2A)"),
    "resume": ("serve", "cmd_resume", "lift the kill-switch pause (--status to look first)"),
    "tui": ("tui", "cmd_tui", "terminal UI (Textual)"),
    "web": ("web", "cmd_web", "web UI (HTTP server + single-page chat)"),
    "serve": ("api", "cmd_serve", "HTTP API server (OpenAI-compatible chat completions + /api/*)"),
    "mcp": ("mcp", "cmd_mcp", "MCP servers: list/test/call (~/.agent3/mcp.json)"),
    "acp": ("acp", "cmd_acp", "ACP agent over stdio (Zed / editor clients)"),
}


def _extract_profile(argv: list[str]) -> tuple[list[str], str | None]:
    """Strip global ``-p/--profile`` from argv (before or after the subcommand)."""
    out: list[str] = []
    profile: str | None = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ("-p", "--profile"):
            if i + 1 >= len(argv):
                raise ValueError(f"{tok} requires a profile name")
            profile = argv[i + 1]
            i += 2
        elif tok.startswith("--profile="):
            profile = tok.split("=", 1)[1]
            i += 1
        elif tok.startswith("-p") and len(tok) > 2 and not tok.startswith("--"):
            profile = tok[2:]
            i += 1
        else:
            out.append(tok)
            i += 1
    return out, profile


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        clean_argv, profile = _extract_profile(raw_argv)
        if profile is not None:
            name = config.validate_profile_name(profile)
            if name == "default":
                os.environ.pop("AGENT3_PROFILE", None)
            else:
                os.environ["AGENT3_PROFILE"] = name
    except ValueError as exc:
        print(f"{SLUG}: {exc}", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(prog=SLUG, description=f"{BRAND} — Harness² × deepagents")
    parser.add_argument("--version", action="version", version=f"{SLUG} {__version__}")
    parser.add_argument(
        "-p",
        "--profile",
        dest="profile",
        default=None,
        help="isolated profile name (or 'default'); same as setting AGENT3_PROFILE for this command",
    )
    sub = parser.add_subparsers(dest="command")
    for name, (_module, _fn, help_text) in _COMMANDS.items():
        # add_help=False: let `--help` fall through to the real subcommand parser in `rest`
        # (with the default stub parser it printed only "usage: agent3 optimize [-h]").
        sub.add_parser(name, help=help_text, add_help=False)
    ns, rest = parser.parse_known_args(clean_argv)
    if ns.command in _COMMANDS:
        module_name, fn_name, _ = _COMMANDS[ns.command]
        import importlib

        module = importlib.import_module(f"{__name__}.{module_name}")
        return int(getattr(module, fn_name)(rest))
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
