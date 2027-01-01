"""`agent3 ask` and `agent3 chat` — single-run and interactive agent sessions."""

from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

from .. import BRAND, SLUG
from ..infra import config
from .common import make_approver as _make_approver
from .common import parse_cli_args


def cmd_ask(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} ask",
        description="One-shot agent run: deepagents + optional harness tree + Hindsight memory.",
    )
    parser.add_argument("prompt")
    parser.add_argument("--output", type=Path, default=config.default_output_dir("ask"))
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument(
        "--harness", type=Path, default=None, help="harness tree to copy into the workspace"
    )
    parser.add_argument("--model", default=None)
    parser.add_argument("--memory-bank", default=None)
    parser.add_argument(
        "--no-prefetch", action="store_true", help="do not inject recalled memories into the prompt"
    )
    parser.add_argument(
        "--save-memory", action="store_true", help="retain a summary of this run to memory"
    )
    parser.add_argument(
        "--security", choices=("off", "standard", "strict", "system"), default="standard"
    )
    parser.add_argument(
        "--yes", action="store_true", help="auto-approve actions that need approval"
    )
    parser.add_argument("--temperature", type=float, default=0.2)
    args = parse_cli_args(parser, argv)

    from ..bench.evals import BASE_PROMPT
    from ..core.llm import cost_cny, default_model, make_chat_model
    from ..core.substrate import DeepAgentsSubstrate, render_trajectory
    from ..infra import trace

    model = args.model or default_model()
    run_dir = args.output.expanduser().resolve() / time.strftime("%Y%m%d-%H%M%S")
    ws = args.workspace.expanduser().resolve() if args.workspace else run_dir / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    if args.harness:
        shutil.copytree(args.harness, ws, dirs_exist_ok=True)
    elif not (ws / "systemprompt.md").exists():
        (ws / "systemprompt.md").write_text(BASE_PROMPT, encoding="utf-8")

    sub = DeepAgentsSubstrate(
        model=make_chat_model(model, temperature=args.temperature),
        memory_bank=args.memory_bank,
        memory_prefetch=not args.no_prefetch,
        memory_autosave=args.save_memory,
        security=args.security,
        approver=_make_approver(args.yes),
    )
    t0 = time.time()
    tok = trace.set_dir(run_dir)  # per-call spans land in the run dir
    try:
        messages = sub.run_agent(ws, args.prompt)
    finally:
        trace.reset(tok)
    answer = str(messages[-1].content) if messages else ""
    (run_dir / "trajectory.md").write_text(render_trajectory(messages), encoding="utf-8")
    (run_dir / "answer.txt").write_text(answer, encoding="utf-8")
    usage = dict(sub.last_usage)
    spans = trace.summarize(trace.read_spans(run_dir))
    meta = {
        "model": model,
        "prompt": args.prompt,
        "memory_bank": args.memory_bank,
        "memory_prefetch": not args.no_prefetch,
        "memory_autosave": args.save_memory,
        "security": args.security,
        "security_events": list(getattr(sub.last_policy, "events", []) or []),
        "usage": usage,
        "cost_cny": cost_cny(
            model,
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
            usage.get("cache_read_tokens", 0),
        ),
        "wall_s": round(time.time() - t0, 1),
        "workspace": str(ws),
        "llm_calls": spans["llm_calls"],
        "tool_calls": spans["tool_calls"],
        "llm_ms": spans["llm_ms"],
        "tool_ms": spans["tool_ms"],
    }
    (run_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(answer)
    print(
        f"\n[{SLUG}] model={model} tokens={usage.get('total_tokens')} (~¥{meta['cost_cny']})"
        f" wall={meta['wall_s']}s run={run_dir}"
    )
    return 0


def cmd_chat(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} chat",
        description="Multi-turn agent chat (deepagents + harness + Hindsight memory + security).",
    )
    parser.add_argument("--session", default=None, help="session dir name under --output")
    parser.add_argument("--output", type=Path, default=config.default_output_dir("chat"))
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--harness", type=Path, default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--memory-bank", default=None)
    parser.add_argument("--save-memory", action="store_true")
    parser.add_argument(
        "--security", choices=("off", "standard", "strict", "system"), default="standard"
    )
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--temperature", type=float, default=0.2)
    args = parse_cli_args(parser, argv)

    from ..core.llm import cache_read_of, cost_cny, default_model, make_chat_model
    from ..core.substrate import CHAT_BASE_PROMPT, DeepAgentsSubstrate, render_trajectory
    from ..infra import trace

    model = args.model or default_model()
    session_dir = args.output.expanduser().resolve() / (
        args.session or time.strftime("%Y%m%d-%H%M%S")
    )
    ws = args.workspace.expanduser().resolve() if args.workspace else session_dir / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    if args.harness:
        shutil.copytree(args.harness, ws, dirs_exist_ok=True)
    elif not (ws / "systemprompt.md").exists():
        (ws / "systemprompt.md").write_text(CHAT_BASE_PROMPT, encoding="utf-8")

    sub = DeepAgentsSubstrate(
        model=make_chat_model(model, temperature=args.temperature),
        memory_bank=args.memory_bank,
        memory_autosave=args.save_memory,
        security=args.security,
        approver=_make_approver(args.yes),
    )
    trace.set_dir(session_dir)  # per-call spans accumulate in the chat session dir
    history: list = []
    agent = None
    transcript = session_dir / "transcript.jsonl"
    turns = 0
    t0 = time.time()
    print(
        f"{BRAND} chat — model={model} security={args.security} bank={args.memory_bank or '-'} ws={ws}"
    )
    print("commands: /help /cost /security /memory <q> /new /exit")
    while True:
        try:
            line = input("你> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        text = line.strip()
        if not text:
            continue
        if text in ("exit", "quit", "/exit", "/quit"):
            break
        if text == "/help":
            print(
                "/cost  累计 token 与费用\n/security  本会话安全判定记录\n/memory <q>  查询 Hindsight\n/new  清空对话历史\n/exit 退出"
            )
            continue
        if text == "/cost":
            u = sub.last_usage or {}
            print(
                f"tokens={u.get('total_tokens', 0)} ({u.get('prompt_tokens', 0)} in / {u.get('completion_tokens', 0)} out"
                f", cache-hit {u.get('cache_read_tokens', 0)})"
                f" ~¥{cost_cny(model, u.get('prompt_tokens', 0), u.get('completion_tokens', 0), u.get('cache_read_tokens', 0))}"
            )
            continue
        if text == "/security":
            for ev in getattr(sub.last_policy, "events", None) or []:
                print(
                    f"  {ev['decision']:5s} {ev['tool']} {str(ev['args'])[:120]} — {ev['reason']}"
                )
            continue
        if text.startswith("/memory "):
            from ..tools import memory as _memory

            print(_memory.recall_text(text[len("/memory ") :], bank_id=args.memory_bank))
            continue
        if text == "/new":
            history = []
            agent = None
            print("(history cleared)")
            continue

        if agent is None:
            memory_context = None
            if args.memory_bank:
                from ..tools import memory as _memory

                try:
                    memory_context = _memory.recall_text(
                        text, bank_id=args.memory_bank, max_tokens=768
                    )
                except Exception:
                    memory_context = None
            agent = sub.build(ws, memory_context=memory_context)

        history = [*history, {"role": "user", "content": text}]
        try:
            result = agent.invoke({"messages": history}, {"recursion_limit": 64})
        except Exception as exc:
            print(f"[error] {exc}")
            history = history[:-1]
            continue
        history = list(result.get("messages", []))
        usage = {}
        for m in history:
            u = getattr(m, "usage_metadata", None) or {}
            usage["prompt_tokens"] = usage.get("prompt_tokens", 0) + int(u.get("input_tokens") or 0)
            usage["completion_tokens"] = usage.get("completion_tokens", 0) + int(
                u.get("output_tokens") or 0
            )
            usage["cache_read_tokens"] = usage.get("cache_read_tokens", 0) + cache_read_of(u)
        usage["total_tokens"] = usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)
        sub.last_usage = usage
        turns += 1
        answer = str(getattr(history[-1], "content", "") or "") if history else ""
        print(answer)
        from ..core import guard

        with transcript.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "turn": turns,
                        "user": guard.redact_secrets(text),
                        "assistant": guard.redact_secrets(answer),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
        u = usage
        print(
            f"  [tokens {u.get('total_tokens', 0)} ~¥{cost_cny(model, u.get('prompt_tokens', 0), u.get('completion_tokens', 0), u.get('cache_read_tokens', 0))}]"
        )

    u = sub.last_usage or {}
    meta = {
        "model": model,
        "turns": turns,
        "security": args.security,
        "memory_bank": args.memory_bank,
        "usage": u,
        "cost_cny": cost_cny(
            model,
            u.get("prompt_tokens", 0),
            u.get("completion_tokens", 0),
            u.get("cache_read_tokens", 0),
        ),
        "wall_s": round(time.time() - t0, 1),
        "workspace": str(ws),
        "security_events": list(getattr(sub.last_policy, "events", []) or []),
    }
    (session_dir / "session.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if history:
        (session_dir / "trajectory.md").write_text(render_trajectory(history), encoding="utf-8")
    print(
        f"[{SLUG}] session saved: {session_dir}  turns={turns} tokens={u.get('total_tokens', 0)} ~¥{meta['cost_cny']}"
    )
    return 0
