"""`agent3 gateway|a2a|cron|memory` — long-running services and management commands."""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

from .. import SLUG
from ..infra import config
from ..infra.config import DEFAULT_AUTO_APPROVE_TOOLS, parse_tool_names


def cmd_memory(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} memory", description="Query/save Hindsight long-term memory."
    )
    parser.add_argument("action", choices=("recall", "save", "reflect"))
    parser.add_argument("text")
    parser.add_argument("--bank", default=None)
    parser.add_argument("--url", default=None)
    args = parser.parse_args(argv)
    args.bank = config.resolve_memory_bank(args.bank)
    from ..tools import memory

    if args.action == "recall":
        print(memory.recall_text(args.text, bank_id=args.bank, url=args.url))
    elif args.action == "save":
        print(memory.retain_text(args.text, bank_id=args.bank, url=args.url))
    else:
        print(memory.reflect_text(args.text, bank_id=args.bank, url=args.url))
    return 0


def cmd_cron(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} cron", description="Scheduled tasks (JSON store, Asia/Shanghai)."
    )
    sub = parser.add_subparsers(dest="action", required=True)
    p_add = sub.add_parser("add", help="add a job")
    p_add.add_argument(
        "schedule", help="'every 30m' | 'daily 09:00' | 'once 2026-12-31 09:00' | '0 9 * * 1-5'"
    )
    p_add.add_argument("prompt")
    p_add.add_argument("--session", default="cli:local")
    p_add.add_argument("--channel", default="")
    p_add.add_argument("--label", default="")
    sub.add_parser("list", help="list jobs")
    p_rm = sub.add_parser("rm", help="remove a job")
    p_rm.add_argument("job_id")
    args = parser.parse_args(argv)

    from ..tools.cron import CronStore, fmt_job, fmt_time

    store = CronStore()
    if args.action == "add":
        try:
            job = store.add(
                args.schedule, args.prompt, args.session, args.channel, label=args.label
            )
        except ValueError as exc:
            print(f"error: {exc}")
            return 1
        print(f"scheduled {job.id} ({job.schedule}) next at {fmt_time(job.next_run)}")
        return 0
    if args.action == "list":
        jobs = store.list()
        if not jobs:
            print("(no scheduled tasks)")
        for job in jobs:
            print(fmt_job(job))
        return 0
    if args.action == "rm":
        removed = store.remove(args.job_id)
        print("removed" if removed else f"no such task: {args.job_id}")
        return 0 if removed else 1
    return 1


def cmd_a2a(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} a2a", description="A2A v1.0 server (Agent Card + SendMessage JSON-RPC)."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9910)
    parser.add_argument(
        "--public-url", default=None, help="URL peers use to reach us (default http://host:port)"
    )
    parser.add_argument(
        "--token",
        default=None,
        help="bearer token (default $AGENT3_A2A_TOKEN or ~/.agent3/a2a_token)",
    )
    parser.add_argument("--token-file", default=None)
    parser.add_argument(
        "--peer-token-file",
        default=None,
        help="JSON map of peer name -> bearer token (default $AGENT3_A2A_PEER_TOKENS[_FILE] or ~/.agent3/a2a_peer_tokens.json)",
    )
    parser.add_argument("--output", type=Path, default=config.default_output_dir("a2a"))
    parser.add_argument("--model", default=None)
    parser.add_argument("--memory-bank", default=None)
    parser.add_argument(
        "--save-memory",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="auto-retain each turn summary to Hindsight (default: on when --memory-bank is set)",
    )
    parser.add_argument(
        "--security", choices=("off", "standard", "strict", "system"), default="standard"
    )
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--harness", type=Path, default=None)
    parser.add_argument("--self-dir", type=Path, default=None)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--allow-path", type=Path, action="append", default=None)
    args = parser.parse_args(argv)
    args.memory_bank = config.resolve_memory_bank(args.memory_bank)

    from ..channels.a2a import serve
    from ..channels.gateway import Agent3Processor

    processor = Agent3Processor(
        model=args.model,
        memory_bank=args.memory_bank,
        memory_autosave=(
            args.save_memory if args.save_memory is not None else bool(args.memory_bank)
        ),
        security=args.security,
        output_dir=args.output,
        workspace=args.workspace,
        harness=args.harness,
        self_dir=args.self_dir,
        auto_approve=args.yes,
        allow_paths=args.allow_path,
    )
    serve(
        processor,
        host=args.host,
        port=args.port,
        public_url=args.public_url,
        token=args.token,
        token_file=args.token_file,
        peer_token_file=args.peer_token_file,
    )
    return 0


def _truthy_flag(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _channel_credential_values(channel: Any) -> set[str]:
    """Collect literal token/secret values in a channel config to detect bot collisions."""
    found: set[str] = set()

    def walk(value: Any, key: str = "") -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, str(k))
        elif isinstance(value, list):
            for item in value:
                walk(item, key)
        elif isinstance(value, str) and value.strip():
            lowered = key.lower()
            if "token" in lowered or "secret" in lowered:
                found.add(value.strip())

    walk(getattr(channel, "config", None))
    return found


def _discover_profile_channel_names() -> list[str]:
    """Names of profiles that own a gateway.yaml (their channels are auto-served)."""
    root = config.profiles_root()
    names: list[str] = []
    if not root.is_dir():
        return names
    for home in sorted(root.iterdir()):
        if not home.is_dir() or home.name.startswith("."):
            continue
        try:
            name = config.validate_profile_name(home.name)
        except ValueError:
            continue
        if name == "default":
            continue
        if any((home / fname).is_file() for fname in ("gateway.yaml", "gateway.yml")):
            names.append(name)
    return names


def _merge_profile_channels(cfg: Any, routed_names: list[str]) -> tuple[Any, dict[str, str]]:
    """Merge <profile>/gateway.yaml channels; messages on them route to that profile."""
    from dataclasses import replace

    from ..infra.config import GatewayConfig

    channels = list(cfg.channels)
    seen_ids = {ch.id for ch in channels if ch.id}
    seen_tokens: dict[str, str] = {}
    for ch in channels:
        for token in _channel_credential_values(ch):
            seen_tokens.setdefault(token, str(ch.id or ch.type))
    owners: dict[str, str] = {}
    for profile_name in routed_names:
        path = config.profile_home(profile_name) / "gateway.yaml"
        if not path.is_file():
            continue
        pcfg = GatewayConfig.load(path)
        for ch in pcfg.channels:
            if not ch.id:
                raise ValueError(
                    f"profile '{profile_name}' channel {ch.type!r} needs an explicit id:"
                    " messages are routed to the profile by channel id"
                )
            if ch.id in seen_ids:
                raise ValueError(f"duplicate channel id {ch.id!r} (profile '{profile_name}')")
            for token in _channel_credential_values(ch):
                previous = seen_tokens.get(token)
                if previous is not None:
                    raise ValueError(
                        f"profile '{profile_name}' channel {ch.id!r} reuses a bot token/"
                        f" secret already used by channel {previous!r}; two channels cannot "
                        "hold the same bot token"
                    )
                seen_tokens[token] = ch.id
            channels.append(ch)
            seen_ids.add(ch.id)
            owners[ch.id] = profile_name
    if not owners:
        return cfg, owners
    return replace(cfg, channels=tuple(channels)), owners


def _reconcile_plugins(label: str = "") -> None:
    """Evict/re-enable installed plugins after a core upgrade (local, no network)."""
    from ..core import plugin_store as PS

    try:
        summary = PS.reconcile_evictions()
    except Exception as exc:
        print(f"[gateway] {label}plugin eviction check failed: {exc}", flush=True)
        return
    if summary["evicted"]:
        print(
            f"[gateway] {label}plugins disabled by update: {', '.join(summary['evicted'])}",
            flush=True,
        )
    if summary["restored"]:
        print(
            f"[gateway] {label}plugins restored: {', '.join(summary['restored'])}",
            flush=True,
        )


def _build_profile_processor(profile_name: str, base: Any, args: Any) -> Any:
    """Build an isolated Agent3Processor for one routed profile (same channel access)."""
    from ..channels.gateway import Agent3Processor
    from ..tools.cron import CronStore

    home = config.profile_home(profile_name)
    if not home.is_dir():
        raise ValueError(
            f"profile '{profile_name}' not found at {home} "
            f"(create it with: agent3 profile create {profile_name})"
        )
    bank = config.memory_bank_for_profile(profile_name)
    model = args.model or config.default_model_for_home(home) or base.model
    secrets = config.profile_secret_map(profile_name)
    meta = config.profile_metadata(profile_name)
    env_overrides: dict[str, str] = {}
    if "sandbox" in meta:
        env_overrides["AGENT3_SANDBOX"] = "1" if _truthy_flag(meta.get("sandbox")) else "0"
    if "sandbox_net" in meta:
        env_overrides["AGENT3_SANDBOX_NET"] = "1" if _truthy_flag(meta.get("sandbox_net")) else "0"
    if "sandbox_rw" in meta:
        raw_rw = meta.get("sandbox_rw")
        if isinstance(raw_rw, list):
            items = [str(x).strip() for x in raw_rw if str(x).strip()]
        else:
            items = [x.strip() for x in str(raw_rw or "").split(os.pathsep) if x.strip()]
        if any(Path(item).expanduser().resolve() == Path("/") for item in items):
            raise ValueError("profile sandbox_rw must not include /")
        env_overrides["AGENT3_SANDBOX_RW"] = os.pathsep.join(items)
    profile_allow = meta.get("allow_paths")
    if isinstance(profile_allow, list):
        allow_paths = [str(p) for p in profile_allow]
    elif isinstance(profile_allow, str) and profile_allow.strip():
        allow_paths = [p.strip() for p in profile_allow.split(os.pathsep) if p.strip()]
    else:
        allow_paths = args.allow_path
    from ..core.profile_scope import profile_scope

    with profile_scope(profile_name, home, secrets, env_overrides):
        _reconcile_plugins(f"profile {profile_name}: ")
        return Agent3Processor(
            model=model,
            memory_bank=bank,
            memory_autosave=(args.save_memory if args.save_memory is not None else bool(bank)),
            security=args.security,
            output_dir=home / "runs" / "gateway",
            workspace=args.workspace,
            harness=args.harness,
            self_dir=args.self_dir,
            skills_dir=home / "skills",
            profile_name=profile_name,
            profile_home=home,
            secret_scope=secrets,
            env_overrides=env_overrides,
            auto_approve=args.yes,
            auto_approve_tools=parse_tool_names(args.auto_approve_tools),
            allow_paths=allow_paths,
            pairing_store=base.pairing_store,
            cron_store=CronStore(home / "cron.json"),
            self_review=args.self_review,
            session_search_global_dirs=False,
        )


def cmd_gateway(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} gateway",
        description="IM gateway via octop-gateway (QQ/Telegram/Feishu/WeCom/...).",
    )
    parser.add_argument(
        "--config", type=Path, default=None, help="YAML: channels: [{type, id, config, tenant_id}]"
    )
    parser.add_argument("--output", type=Path, default=config.default_output_dir("gateway"))
    parser.add_argument("--model", default=None)
    parser.add_argument("--memory-bank", default=None)
    parser.add_argument(
        "--save-memory",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="auto-retain each turn summary to Hindsight (default: on when --memory-bank is set)",
    )
    parser.add_argument(
        "--security", choices=("off", "standard", "strict", "system"), default="standard"
    )
    parser.add_argument("--yes", action="store_true")
    parser.add_argument(
        "--auto-approve-tools",
        default=DEFAULT_AUTO_APPROVE_TOOLS,
        help=(
            "comma-separated tool names whose safe/local security 'ask' is approved without "
            "asking in chat; high-risk actions are always confirmed per action "
            f"(default: {DEFAULT_AUTO_APPROVE_TOOLS!r}; 'off' restores chat approval for everything)"
        ),
    )
    parser.add_argument("--harness", type=Path, default=None)
    parser.add_argument(
        "--self-dir",
        type=Path,
        default=None,
        help="harness seeded into each new session workspace (prompt/skills)",
    )
    parser.add_argument(
        "--allow-path",
        type=Path,
        action="append",
        default=None,
        help="extra directory the shell may access (repeatable; default: agent3 repo root)",
    )
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument(
        "--self-review",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="post-turn self-improvement review that can create/patch skills "
        "(default: env AGENT3_SELF_REVIEW; off unless set)",
    )
    parser.add_argument(
        "--pairing",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="require pairing for unknown IM chats (default: on; --no-pairing disables)",
    )
    parser.add_argument(
        "--dry-run", default=None, help="simulate one inbound text message (no platform connection)"
    )
    parser.add_argument(
        "--a2a-port",
        type=int,
        default=None,
        help="also mount the A2A server in this process on PORT",
    )
    parser.add_argument("--a2a-host", default="127.0.0.1")
    parser.add_argument(
        "--webhook-port",
        type=int,
        default=None,
        help="also mount the HTTP webhook trigger (POST /webhook, bearer token) on PORT",
    )
    parser.add_argument("--webhook-host", default="127.0.0.1")
    parser.add_argument("--webhook-token-file", type=Path, default=None)
    parser.add_argument(
        "--webhook-session",
        default="",
        help="default session for webhook calls without a session field",
    )
    parser.add_argument("--a2a-public-url", default=None)
    parser.add_argument("--a2a-token", default=None)
    parser.add_argument("--a2a-token-file", default=None)
    parser.add_argument("--a2a-peer-token-file", default=None)
    parser.add_argument(
        "--a2a-yes",
        action="store_true",
        help="auto-approve safe/local asks for A2A sessions; high-risk actions stay denied; default fail-closed",
    )
    args = parser.parse_args(argv)

    import asyncio

    from ..channels.gateway import Agent3Processor, make_dry_run_message
    from ..infra.config import gateway_env_file, load_env_file

    if args.config is None:
        default_cfg = config.default_gateway_config()
        if default_cfg.is_file():
            args.config = default_cfg
    env_file = gateway_env_file(args.config)
    loaded = load_env_file(env_file)
    if loaded:
        print(f"[gateway] env file {env_file}: {loaded} variable(s) loaded", flush=True)
    else:
        print(f"[gateway] no env file at {env_file} — using the process environment", flush=True)
    args.memory_bank = config.resolve_memory_bank(args.memory_bank)
    _reconcile_plugins()

    processor = Agent3Processor(
        model=args.model,
        memory_bank=args.memory_bank,
        memory_autosave=(
            args.save_memory if args.save_memory is not None else bool(args.memory_bank)
        ),
        security=args.security,
        output_dir=args.output,
        workspace=args.workspace,
        harness=args.harness,
        self_dir=args.self_dir,
        auto_approve=args.yes,
        auto_approve_tools=parse_tool_names(args.auto_approve_tools),
        allow_paths=args.allow_path,
        pairing=bool(args.pairing),
        self_review=args.self_review,
    )

    if args.dry_run is not None:

        async def _one() -> None:
            async for ev in processor(make_dry_run_message(args.dry_run)):
                if getattr(ev, "content", None):
                    for part in ev.content:
                        print(getattr(part, "text", part))
                elif getattr(ev, "error", None):
                    print(f"[error] {ev.error}")

        asyncio.run(_one())
        return 0
    if args.config is None:
        parser.error(
            f"--config is required (or place {config.default_gateway_config()} / use --dry-run TEXT)"
        )

    from ..channels.gateway import run_gateway
    from ..infra.config import GatewayConfig

    a2a_cfg: dict | None = None
    if args.a2a_port:
        processor.a2a_auto_approve = bool(args.a2a_yes)
        a2a_cfg = {
            "host": args.a2a_host,
            "port": args.a2a_port,
            "public_url": args.a2a_public_url,
            "token": args.a2a_token,
            "token_file": args.a2a_token_file,
            "peer_token_file": args.a2a_peer_token_file,
        }
    webhook_cfg: dict | None = None
    if args.webhook_port:
        webhook_cfg = {
            "host": args.webhook_host,
            "port": args.webhook_port,
            "token_file": args.webhook_token_file,
            "default_session": args.webhook_session,
        }
    cfg = GatewayConfig.load(args.config)
    peer_profiles: dict[str, str] = {}
    if args.a2a_port:
        from ..channels import a2a as a2a_mod

        try:
            _peer_tokens, peer_profiles = a2a_mod._load_peer_config(args.a2a_peer_token_file)
        except ValueError as exc:
            parser.error(str(exc))
    route_profiles = {r.profile for r in cfg.profile_routes}
    a2a_profiles = {prof for prof in peer_profiles.values() if prof != "default"}
    channel_profiles = set(_discover_profile_channel_names())
    if route_profiles or a2a_profiles or channel_profiles:
        from ..channels.profile_router import ProfileRouterProcessor

        routed: dict[str, Any] = {}
        try:
            for name in sorted(route_profiles | a2a_profiles | channel_profiles):
                if name not in route_profiles and not (config.profiles_root() / name).is_dir():
                    print(
                        f"[gateway] A2A peer profile '{name}' does not exist; "
                        "its peer tasks will fail until the profile is created",
                        flush=True,
                    )
                    continue
                routed[name] = _build_profile_processor(name, processor, args)
            cfg, channel_owners = _merge_profile_channels(cfg, list(routed))
        except ValueError as exc:
            parser.error(str(exc))
        if routed:
            processor = ProfileRouterProcessor(
                processor, routed, cfg.profile_routes, channel_owners=channel_owners
            )
            bits = [f"{r.name or r.profile}->{r.profile}" for r in cfg.profile_routes]
            if a2a_profiles:
                bits.append("a2a peers->" + ",".join(sorted(a2a_profiles)))
            if channel_profiles:
                bits.append("profile channels->" + ",".join(sorted(channel_profiles)))
            print(
                "[gateway] profile routing enabled: "
                + ", ".join(bits)
                + (
                    f"; profile channels: {', '.join(f'{cid}->{p}' for cid, p in channel_owners.items())}"
                    if channel_owners
                    else ""
                ),
                flush=True,
            )
    if webhook_cfg is not None:
        asyncio.run(run_gateway(cfg, processor, a2a=a2a_cfg, webhook=webhook_cfg))
    else:
        asyncio.run(run_gateway(cfg, processor, a2a=a2a_cfg))
    return 0


def cmd_pause(argv: list[str] | None = None) -> int:
    """Stop the gateway from doing any work (chat / cron / A2A) until ``agent3 resume``."""
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} pause",
        description="Kill switch: pause gateway work (chat messages, cron jobs, A2A tasks).",
    )
    parser.add_argument(
        "-m",
        "--minutes",
        type=float,
        default=None,
        help="auto-resume after N minutes (default: manual)",
    )
    parser.add_argument("-r", "--reason", default="", help="why (shown to chats)")
    args = parser.parse_args(argv)

    from ..core import switch

    st = switch.pause(reason=args.reason or "手动暂停（CLI）", minutes=args.minutes, by="cli")
    print(switch.describe(st))
    print("暂停期间：聊天消息不执行、定时任务跳过、A2A 任务拒绝。恢复：agent3 resume")
    return 0


def cmd_resume(argv: list[str] | None = None) -> int:
    """Lift the kill-switch pause (``--status`` just prints the current state)."""
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} resume", description="Resume gateway work after a pause."
    )
    parser.add_argument("--status", action="store_true", help="only show the current switch state")
    args = parser.parse_args(argv)

    from ..core import switch

    if args.status:
        print(switch.status_text())
        return 0
    was_paused = switch.resume(by="cli")
    print("▶ 已恢复，网关可以继续处理消息。" if was_paused else "本来就没有暂停，无需恢复。")
    return 0


def cmd_trace(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} trace",
        description="Show the run ledger: turns, tokens, cost, tool calls per session.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="output dir containing ledger.jsonl (default: repo gateway_runs/a2a_runs + ./runs)",
    )
    parser.add_argument("--session", default=None, help="only this session key")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument(
        "--calls",
        action="store_true",
        help="also show the per-call trace (llm/tool spans: latency, tokens, cost)",
    )
    parser.add_argument(
        "--spans", type=int, default=0, help="print the last N trace spans, newest last"
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    from ..infra import config as _config
    from ..infra import ledger, trace

    dirs = (
        [args.output]
        if args.output
        else [
            _config.REPO_ROOT / "gateway_runs",
            _config.REPO_ROOT / "a2a_runs",
            _config.REPO_ROOT / "web_runs",
            _config.REPO_ROOT / "tui_runs",
            Path("runs"),
        ]
    )
    rows: list[dict] = []
    for d in dirs:
        rows += ledger.read_ledger(d)
    if args.session:
        rows = [r for r in rows if r.get("session") == args.session]
    rows.sort(key=lambda r: float(r.get("ts") or 0))
    summary = ledger.summarize(rows)

    spans: list[dict] = []
    if args.calls or args.spans:
        for d in dirs:
            spans += trace.read_all(d)
        if args.session:
            spans = [r for r in spans if r.get("session") == args.session]
        spans.sort(key=lambda r: float(r.get("ts") or 0))
        summary["trace"] = trace.summarize(spans)

    if args.json:
        print(ledger.json_dumps(summary))
        return 0
    total = summary["total"]
    print(
        f"turns={total['turns']} errors={total.get('errors', 0)}"
        f" tokens={total['prompt_tokens']}+{total['completion_tokens']}"
        f" cost=¥{total['cost_cny']:.4f} tool_calls={total['tool_calls']}"
        f" model_calls={total.get('model_calls', 0)}"
    )
    for key, s in list(summary["sessions"].items())[: args.limit]:
        when = time.strftime("%m-%d %H:%M", time.localtime(s["last_ts"])) if s["last_ts"] else "-"
        print(
            f"  {key[:44]:44s} turns={s['turns']:3d} tok={s['prompt_tokens']}+{s['completion_tokens']}"
            f" ¥{s['cost_cny']:.4f} tools={s['tool_calls']} llm={s.get('model_calls', 0)}"
            f" errors={s.get('errors', 0)} model={s['model']}"
            f" last={when} commit={(s['last_commit'] or '-')[:8]}"
        )
    if args.calls or args.spans:
        t = summary.get("trace") or {}
        if not t.get("spans"):
            print("  (no trace spans recorded yet)")
            return 0
        print(trace.format_text(t, spans, limit=args.spans))
    return 0
