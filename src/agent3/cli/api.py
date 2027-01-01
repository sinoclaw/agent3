"""`agent3 serve` — HTTP API server (OpenAI-compatible + native endpoints)."""

from __future__ import annotations

import argparse
from pathlib import Path

from .. import SLUG
from ..infra import config


def cmd_serve(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} serve",
        description="HTTP API server: OpenAI-compatible /v1/chat/completions + /api/* (token auth).",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument(
        "--token",
        default=None,
        help="require Authorization: Bearer / X-Agent3-Token (default $AGENT3_SERVE_TOKEN)",
    )
    parser.add_argument("--output", type=Path, default=config.default_output_dir("serve"))
    parser.add_argument("--model", default=None)
    parser.add_argument("--memory-bank", default=None)
    parser.add_argument("--save-memory", action="store_true")
    parser.add_argument(
        "--security", choices=("off", "standard", "strict", "system"), default="standard"
    )
    parser.add_argument("--yes", action="store_true", help="auto-approve security asks (explicit)")
    parser.add_argument("--harness", type=Path, default=None)
    parser.add_argument("--self-dir", type=Path, default=None)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--allow-path", type=Path, action="append", default=None)
    args = parser.parse_args(argv)
    args.memory_bank = config.resolve_memory_bank(args.memory_bank)
    from ..channels.gateway import Agent3Processor
    from ..channels.serve import serve_api

    processor = Agent3Processor(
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
    serve_api(
        processor,
        model=args.model,
        security=args.security,
        token=args.token or "",
        host=args.host,
        port=args.port,
    )
    return 0
