"""Shared helpers for CLI subcommands."""

from __future__ import annotations

import sys

from ..infra import config


def parse_cli_args(parser, argv):
    """Parse CLI args and resolve the effective Hindsight bank for named profiles."""
    args = parser.parse_args(argv)
    if hasattr(args, "memory_bank"):
        args.memory_bank = config.resolve_memory_bank(args.memory_bank)
    return args


def make_approver(auto_yes: bool):
    """Approver callback for the security layer: --yes approves all, TTY prompts, else deny."""
    if auto_yes:
        return lambda tool, args, reason: True

    def _ask(tool: str, args: dict, reason: str) -> bool:
        if not sys.stdin.isatty():
            return False
        try:
            ans = input(f"[agent3 security] allow {tool} {str(args)[:200]} ? ({reason}) [y/N] ")
        except EOFError:
            return False
        return ans.strip().lower() in ("y", "yes")

    return _ask
