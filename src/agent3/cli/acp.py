"""`agent3 acp` — Agent Client Protocol (ACP) agent over stdio for editor clients."""

from __future__ import annotations

import argparse
from pathlib import Path

from .. import SLUG
from ..infra import config


def cmd_acp(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} acp",
        description="ACP agent over stdio (Zed / editor clients): initialize, session/new, session/prompt, cancel.",
    )
    parser.add_argument("--output", type=Path, default=config.default_output_dir("acp"))
    parser.add_argument("--model", default=None)
    parser.add_argument("--memory-bank", default=None)
    parser.add_argument("--save-memory", action="store_true")
    parser.add_argument(
        "--security", choices=("off", "standard", "strict", "system"), default="standard"
    )
    parser.add_argument(
        "--yes", action="store_true", help="auto-approve security asks (no permission prompts)"
    )
    parser.add_argument("--harness", type=Path, default=None)
    parser.add_argument("--self-dir", type=Path, default=None)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--allow-path", type=Path, action="append", default=None)
    parser.add_argument("--approval-timeout", type=float, default=300.0)
    args = parser.parse_args(argv)
    args.memory_bank = config.resolve_memory_bank(args.memory_bank)

    from ..channels.acp import AcpApprover, make_acp_processor, run_acp_stdio

    approver = AcpApprover(timeout=args.approval_timeout)
    processor = make_acp_processor(
        approver=approver,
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
    processor.acp_approver = approver
    run_acp_stdio(processor)
    return 0
