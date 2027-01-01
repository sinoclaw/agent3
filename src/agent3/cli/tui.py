"""`agent3 tui` — Textual terminal UI (same TurnEngine as gateway/A2A)."""

from __future__ import annotations

import argparse
from pathlib import Path

from .. import SLUG
from ..infra import config


def cmd_tui(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} tui",
        description="Terminal UI (Textual): chat, transcripts, /cost, chat-style /approve.",
    )
    parser.add_argument(
        "--session", default="tui:local", help="session key (history persists per key)"
    )
    parser.add_argument("--output", type=Path, default=config.default_output_dir("tui"))
    parser.add_argument("--model", default=None)
    parser.add_argument("--memory-bank", default=None)
    parser.add_argument("--save-memory", action="store_true")
    parser.add_argument(
        "--security", choices=("off", "standard", "strict", "system"), default="standard"
    )
    parser.add_argument("--yes", action="store_true", help="auto-approve security asks")
    parser.add_argument("--harness", type=Path, default=None)
    parser.add_argument("--self-dir", type=Path, default=None)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--allow-path", type=Path, action="append", default=None)
    args = parser.parse_args(argv)
    args.memory_bank = config.resolve_memory_bank(args.memory_bank)

    from ..channels.tui import run_tui

    run_tui(
        session_key=args.session,
        model=args.model,
        memory_bank=args.memory_bank,
        memory_autosave=args.save_memory,
        security=args.security,
        output_dir=args.output,
        workspace=args.workspace,
        harness=args.harness,
        self_dir=args.self_dir,
        auto_approve=args.yes,
        allow_paths=args.allow_path,
    )
    return 0
