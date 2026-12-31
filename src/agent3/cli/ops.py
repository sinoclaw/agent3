"""Operational CLI: backup/import, logs/status/usage, prompt-size, shell completion."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from .. import SLUG, __version__

# -- helpers -------------------------------------------------------------------


def _fmt_bytes(n: int | float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def _default_dirs(output: Path | None = None) -> list[Path]:
    if output is not None:
        return [Path(output)]
    from ..infra import config

    return [
        config.REPO_ROOT / "gateway_runs",
        config.REPO_ROOT / "a2a_runs",
        Path("runs"),
    ]


def _session_label(sdir: Path) -> str:
    for name in ("session.json", "manifest.json"):
        p = sdir / name
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            for k in ("session", "key", "session_key"):
                if data.get(k):
                    return str(data[k])
    return sdir.name


# -- backup / import -----------------------------------------------------------


def cmd_backup(argv: list[str] | None = None) -> int:
    from ..core import backup as B
    from ..infra import config

    parser = argparse.ArgumentParser(
        prog=f"{SLUG} backup",
        description="Back up agent³ user state (home + optional runs) to a zip with sha256 sidecar.",
    )
    parser.add_argument("--home", type=Path, default=None, help="agent3 home (default ~/.agent3)")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="archive path (default <home>/backups/agent3-backup-<ts>.zip)",
    )
    parser.add_argument(
        "--with-runs",
        type=Path,
        action="append",
        default=[],
        help="also include a runs/output dir (sessions, ledger); repeatable",
    )
    parser.add_argument("--include-cache", action="store_true", help="include cache dirs")
    parser.add_argument(
        "--include-secrets",
        action="store_true",
        help="include token files (a2a_token, webhook_token, .env) — archive is 0600",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    home = Path(args.home).expanduser() if args.home else config.agent3_home()
    archive = args.output or B.default_backup_path(home)
    try:
        res = B.create_backup(
            home,
            archive,
            runs=list(args.with_runs),
            include_cache=args.include_cache,
            include_secrets=args.include_secrets,
        )
    except (OSError, ValueError) as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(
            json.dumps(
                {k: v for k, v in res.items() if k != "manifest"}, ensure_ascii=False, indent=2
            )
        )
        return 0
    print(f"backup: {res['archive']} ({_fmt_bytes(res['bytes'])}, {res['files']} files)")
    print(f"sha256: {res['sha256']}")
    print(f"sidecar: {res['sidecar']}")
    if res["skipped_secrets"]:
        print(
            "skipped token files (use --include-secrets to include): "
            + ", ".join(res["skipped_secrets"])
        )
    if res["skipped_symlinks"]:
        print(f"skipped symlinks: {len(res['skipped_symlinks'])}")
    if res["secrets_included"]:
        print("warning: token files included — keep this archive private (0600)")
    elif any(
        f["path"].endswith(("providers.yaml", "config.yaml", "paired.json"))
        for f in res["manifest"]["files"]
    ):
        print(
            "warning: archive may contain credentials (providers.yaml/config.yaml) — keep it private (0600)"
        )
    return 0


def cmd_import(argv: list[str] | None = None) -> int:
    from ..core import backup as B
    from ..infra import config

    parser = argparse.ArgumentParser(
        prog=f"{SLUG} import",
        description="Verify and restore an agent³ backup zip into a home (and optional runs dir).",
    )
    parser.add_argument("archive", type=Path)
    parser.add_argument(
        "--home", type=Path, default=None, help="target agent3 home (default ~/.agent3)"
    )
    parser.add_argument(
        "--runs-dir", type=Path, default=None, help="restore runs/ entries under this dir"
    )
    parser.add_argument("--sha256", default="", help="expected archive sha256 (default: sidecar)")
    parser.add_argument("--force", action="store_true", help="overwrite existing destination files")
    parser.add_argument("--dry-run", action="store_true", help="verify and report without writing")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    home = Path(args.home).expanduser() if args.home else config.agent3_home()
    try:
        res = B.restore_backup(
            args.archive,
            home,
            runs_dir=args.runs_dir,
            sha256=args.sha256,
            force=args.force,
            dry_run=args.dry_run,
        )
    except (OSError, ValueError, FileExistsError) as exc:
        print(f"import failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    verb = "would restore" if res["dry_run"] else "restored"
    print(
        f"{verb}: {res['files']} files ({_fmt_bytes(res['bytes'])}) from {res['archive']}"
        f" — home={res['home_files']} runs={res['runs_files']}"
    )
    print(
        f"checksum: {'verified' if res['checksum_verified'] else 'not verified (no sidecar/sha256)'}"
    )
    if res["runs_skipped"]:
        print(f"skipped runs entries (no --runs-dir): {res['runs_skipped']}")
    if res["skipped_secrets"]:
        print("archive did not include token files: " + ", ".join(res["skipped_secrets"]))
    if res["conflict_count"]:
        state = "conflicts (would fail without --force)" if res["dry_run"] else "conflicts"
        print(f"{state}: {res['conflict_count']} (e.g. {', '.join(res['conflicts'][:2])})")
    if not res["dry_run"]:
        print(f"files restored: {res.get('files_restored', 0)}")
    return 0


# -- logs / status / usage -----------------------------------------------------


def cmd_logs(argv: list[str] | None = None) -> int:
    from ..infra import obs

    parser = argparse.ArgumentParser(
        prog=f"{SLUG} logs", description="Show recent session events (events.jsonl) across runs."
    )
    parser.add_argument(
        "--output", type=Path, default=None, help="output dir (default: repo runs dirs)"
    )
    parser.add_argument("--session", default=None, help="only this session key or session dir name")
    parser.add_argument("--kind", action="append", default=[], help="only these kinds (repeatable)")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--since-minutes", type=float, default=0)
    parser.add_argument(
        "--grep", default="", help="case-insensitive substring match on the event row"
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    rows: list[dict[str, Any]] = []
    cutoff = time.time() - args.since_minutes * 60 if args.since_minutes > 0 else 0.0
    for d in _default_dirs(args.output):
        sessions_dir = d / "sessions"
        if not sessions_dir.is_dir():
            continue
        for sdir in sorted(sessions_dir.iterdir()):
            if not sdir.is_dir() or not (sdir / obs.EVENTS_FILE).is_file():
                continue
            label = _session_label(sdir)
            if args.session and args.session not in (label, sdir.name):
                continue
            for row in obs.read_events(sdir):
                if cutoff and float(row.get("ts") or 0) < cutoff:
                    continue
                if args.kind and str(row.get("kind")) not in args.kind:
                    continue
                if (
                    args.grep
                    and args.grep.lower() not in json.dumps(row, ensure_ascii=False).lower()
                ):
                    continue
                rows.append({**row, "session": label, "dir": sdir.name})
    rows.sort(key=lambda r: float(r.get("ts") or 0))
    if args.limit and args.limit > 0:
        rows = rows[-args.limit :]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("(no events)")
        return 0
    for row in rows:
        when = time.strftime("%m-%d %H:%M:%S", time.localtime(float(row.get("ts") or 0)))
        sess = str(row.get("session") or "?")
        kind = str(row.get("kind") or "?")
        detail = " ".join(
            f"{k}={v}" for k, v in row.items() if k not in ("ts", "kind", "session", "dir")
        )
        if len(detail) > 180:
            detail = detail[:177] + "…"
        print(f"{when} [{sess[:22]}] {kind:10s} {detail}")
    return 0


def cmd_status(argv: list[str] | None = None) -> int:
    from ..core import switch
    from ..infra import config, ledger
    from ..tools.cron import CronStore

    parser = argparse.ArgumentParser(
        prog=f"{SLUG} status",
        description="Read-only status: version, model, pause, cron, sessions, ledger.",
    )
    parser.add_argument("--output", type=Path, default=None, help="runs dir for sessions/ledger")
    parser.add_argument("--home", type=Path, default=None, help="agent3 home (default ~/.agent3)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    home = Path(args.home).expanduser() if args.home else config.agent3_home()
    dirs = _default_dirs(args.output)
    rows: list[dict[str, Any]] = []
    session_count = 0
    for d in dirs:
        rows += ledger.read_ledger(d)
        if (d / "sessions").is_dir():
            session_count += sum(1 for p in (d / "sessions").iterdir() if p.is_dir())
    summary = ledger.summarize(rows)
    total = summary["total"]
    now = time.time()
    lt = time.localtime(now)
    day_start = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    today_rows = [r for r in rows if float(r.get("ts") or 0) >= day_start]
    today = ledger.summarize(today_rows)["total"]
    try:
        st = switch.as_dict(switch.state(now))
    except Exception:
        st = {"paused": False}
    cron_info: dict[str, Any] = {
        "path": str(config.cron_file()),
        "total": 0,
        "enabled": 0,
        "next": None,
    }
    try:
        store = CronStore(config.cron_file())
        jobs = store.list()
        enabled = [j for j in jobs if j.enabled and j.next_run]
        cron_info.update(total=len(jobs), enabled=len(enabled))
        if enabled:
            j = min(enabled, key=lambda x: x.next_run)
            cron_info["next"] = {
                "id": j.id,
                "schedule": j.schedule,
                "next_run": j.next_run,
                "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(j.next_run)),
            }
    except Exception as exc:
        cron_info["error"] = f"{type(exc).__name__}"
    last = max(rows, key=lambda r: float(r.get("ts") or 0), default=None)
    data = {
        "version": __version__,
        "home": str(home),
        "model": config.default_model(),
        "paused": bool(st.get("paused")),
        "switch": st,
        "cron": cron_info,
        "sessions": session_count,
        "ledger": {
            "turns": total["turns"],
            "errors": total.get("errors", 0),
            "cost_cny": round(total["cost_cny"], 6),
            "tool_calls": total["tool_calls"],
            "last_ts": float(last.get("ts") or 0) if last else 0.0,
            "last_model": (last or {}).get("model", ""),
            "today_turns": today["turns"],
            "today_errors": today.get("errors", 0),
            "today_cost_cny": round(today["cost_cny"], 6),
        },
    }
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print(f"{SLUG} {__version__} · model={data['model']} · home={data['home']}")
    pause_txt = "PAUSED" if data["paused"] else "active"
    print(f"gateway switch: {pause_txt}")
    ci = data["cron"]
    extra = f" · next {ci['next']['when']} ({ci['next']['id']})" if ci.get("next") else ""
    print(f"cron: {ci['total']} job(s), {ci['enabled']} enabled{extra} · {ci['path']}")
    ld = data["ledger"]
    last_txt = (
        time.strftime("%Y-%m-%d %H:%M", time.localtime(ld["last_ts"])) if ld["last_ts"] else "-"
    )
    print(
        f"sessions: {data['sessions']} · turns={ld['turns']} errors={ld['errors']} cost=¥{ld['cost_cny']:.4f}"
    )
    print(
        f"today: turns={ld['today_turns']} errors={ld['today_errors']} cost=¥{ld['today_cost_cny']:.4f}"
        f" · last={last_txt} model={ld['last_model'] or '-'}"
    )
    return 0


def _measured_discount(dirs: list[Path], cutoff: float) -> dict[str, dict[str, Any]]:
    """Per-day cache-hit discount factor measured from trace rows that reported a hit count.

    Old ledger rows were billed at list price; the trace of the same day shows what fraction of
    the list price the calls that *did* report ``cache_read_tokens`` actually cost.  That ratio is
    the best available estimate for the rows that predate the field.
    """
    from ..core.llm import cost_cny
    from ..infra import trace

    days: dict[str, dict[str, Any]] = {}
    for d in dirs:
        if not Path(d).is_dir():
            continue
        for span in trace.read_all(d):
            if span.get("kind") != "llm":
                continue
            if "cache_read_tokens" not in span:
                continue
            ts = float(span.get("ts") or 0)
            if cutoff and ts < cutoff:
                continue
            pt = int(span.get("prompt_tokens") or 0)
            if pt <= 0:
                continue
            hit = int(span.get("cache_read_tokens") or 0)
            model = str(span.get("name") or "")
            ct = int(span.get("completion_tokens") or 0)
            day = time.strftime("%Y-%m-%d", time.localtime(ts))
            b = days.setdefault(
                day,
                {"calls": 0, "prompt_tokens": 0, "cache_read_tokens": 0, "list": 0.0, "hit": 0.0},
            )
            b["calls"] += 1
            b["prompt_tokens"] += pt
            b["cache_read_tokens"] += hit
            b["list"] += cost_cny(model, pt, ct, 0)
            b["hit"] += cost_cny(model, pt, ct, hit)
    for b in days.values():
        b["factor"] = round(b["hit"] / b["list"], 6) if b["list"] else 1.0
        b["hit_share"] = (
            round(b["cache_read_tokens"] / b["prompt_tokens"], 4) if b["prompt_tokens"] else 0.0
        )
        b["list"] = round(b["list"], 6)
        b["hit"] = round(b["hit"], 6)
    return days


def _reprice_days(
    rows: list[dict[str, Any]], measured: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Re-estimate each day's ledger cost with the measured cache-hit discount.

    Rows that already carry ``cache_read_tokens`` are taken at face value; only the legacy rows
    are scaled.  A day without measured trace data borrows the factor from the nearest measured
    day and says so.
    """
    if not measured:
        return []
    measured_days = sorted(measured)
    out: list[dict[str, Any]] = []
    days: dict[str, dict[str, float]] = {}
    for r in rows:
        day = time.strftime("%Y-%m-%d", time.localtime(float(r.get("ts") or 0)))
        b = days.setdefault(day, {"billed": 0.0, "priced": 0.0, "legacy": 0.0})
        cost = float(r.get("cost_cny") or 0.0)
        b["billed"] += cost
        if "cache_read_tokens" in r:
            b["priced"] += cost
        else:
            b["legacy"] += cost
    for day in sorted(days):
        b = days[day]
        if day in measured:
            src = day
        else:
            stamp = int(day.replace("-", ""))
            src = min(measured_days, key=lambda m: abs(int(m.replace("-", "")) - stamp))
        factor = float(measured[src]["factor"])
        est = b["priced"] + b["legacy"] * factor
        out.append(
            {
                "day": day,
                "billed": round(b["billed"], 6),
                "estimate": round(est, 6),
                "legacy_billed": round(b["legacy"], 6),
                "factor": factor,
                "factor_day": src,
                "hit_share": float(measured[src].get("hit_share") or 0.0),
                "measured": src == day,
            }
        )
    return out


def cmd_usage(argv: list[str] | None = None) -> int:
    from ..infra import ledger

    parser = argparse.ArgumentParser(
        prog=f"{SLUG} usage", description="Aggregate ledger usage by day/model/session."
    )
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--days", type=float, default=7, help="look-back window in days (0 = all)")
    parser.add_argument("--session", default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--reprice",
        action="store_true",
        help="also estimate cost for legacy list-price rows using the cache-hit ratio in traces",
    )
    args = parser.parse_args(argv)
    rows: list[dict[str, Any]] = []
    for d in _default_dirs(args.output):
        rows += ledger.read_ledger(d)
    cutoff = 0.0
    if args.days and args.days > 0:
        cutoff = time.time() - args.days * 86400
        rows = [r for r in rows if float(r.get("ts") or 0) >= cutoff]
    if args.session:
        rows = [r for r in rows if r.get("session") == args.session]
    if args.model:
        rows = [r for r in rows if r.get("model") == args.model]
    rows.sort(key=lambda r: float(r.get("ts") or 0))
    total = ledger.summarize(rows)["total"]
    # rows written before cache_read_tokens existed carry 0 — count only the rows that reported it
    priced = [r for r in rows if "cache_read_tokens" in r]
    legacy = len(rows) - len(priced)
    priced_pt = sum(int(r.get("prompt_tokens") or 0) for r in priced)
    priced_hit = sum(int(r.get("cache_read_tokens") or 0) for r in priced)

    def _bucket(iterable: list[dict[str, Any]], keyfn) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "turns": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cache_read_tokens": 0,
                "priced_prompt_tokens": 0,
                "priced_rows": 0,
                "cost_cny": 0.0,
                "tool_calls": 0,
                "errors": 0,
            }
        )
        for r in iterable:
            b = out[keyfn(r)]
            b["turns"] += 1
            priced_row = "cache_read_tokens" in r
            b["priced_rows"] += 1 if priced_row else 0
            if priced_row:
                b["priced_prompt_tokens"] += int(r.get("prompt_tokens") or 0)
            b["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
            b["completion_tokens"] += int(r.get("completion_tokens") or 0)
            b["cache_read_tokens"] += int(r.get("cache_read_tokens") or 0)
            b["cost_cny"] += float(r.get("cost_cny") or 0.0)
            b["tool_calls"] += int(r.get("tool_calls") or 0)
            b["errors"] += 1 if r.get("error") else 0
        return {k: {**v, "cost_cny": round(v["cost_cny"], 6)} for k, v in out.items()}

    by_day = _bucket(
        rows, lambda r: time.strftime("%Y-%m-%d", time.localtime(float(r.get("ts") or 0)))
    )
    by_model = _bucket(rows, lambda r: str(r.get("model") or "?"))
    per_session = ledger.summarize(rows)["sessions"]
    top_sessions = dict(
        sorted(per_session.items(), key=lambda kv: float(kv[1].get("cost_cny") or 0), reverse=True)[
            : args.limit
        ]
    )
    repriced: list[dict[str, Any]] = []
    measured: dict[str, dict[str, Any]] = {}
    if args.reprice:
        measured = _measured_discount(_default_dirs(args.output), cutoff)
        repriced = _reprice_days(rows, measured)
    data = {
        "rows": len(rows),
        "days": args.days,
        "session": args.session,
        "model": args.model,
        "total": total,
        "by_day": dict(sorted(by_day.items())),
        "by_model": by_model,
        "sessions": top_sessions,
    }
    if args.reprice:
        data["reprice"] = {"measured": measured, "days": repriced}
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("(no usage rows)")
        return 0
    hit = 100.0 * priced_hit / priced_pt if priced_pt else 0.0
    hit_txt = f"cache-hit {hit:.0f}% of {len(priced)} rows"
    if legacy:
        hit_txt += f"; {legacy} older rows predate cache_read_tokens (list price)"
    print(
        f"usage: {len(rows)} turns (last {args.days:g}d) · errors={total.get('errors', 0)}"
        f" · tokens={total['prompt_tokens']}+{total['completion_tokens']}"
        f" ({hit_txt})"
        f" · cost=¥{total['cost_cny']:.4f} · tools={total['tool_calls']}"
    )
    for day, b in sorted(by_day.items()):
        day_hit = (
            f"hit {100.0 * b['cache_read_tokens'] / b['priced_prompt_tokens']:.0f}%"
            if b["priced_rows"] and b["priced_prompt_tokens"]
            else "hit n/a"
        )
        print(
            f"  day {day}: turns={b['turns']} tok={b['prompt_tokens']}+{b['completion_tokens']}"
            f" ({day_hit})"
            f" cost=¥{b['cost_cny']:.4f} tools={b['tool_calls']} errors={b['errors']}"
        )
    for model, b in sorted(by_model.items(), key=lambda kv: -kv[1]["cost_cny"]):
        print(
            f"  model {model}: turns={b['turns']} tok={b['prompt_tokens']}+{b['completion_tokens']}"
            f" cost=¥{b['cost_cny']:.4f}"
        )
    for key, s in top_sessions.items():
        print(
            f"  session {key[:40]}: turns={s['turns']} cost=¥{s['cost_cny']:.4f}"
            f" tools={s['tool_calls']} model={s['model']}"
        )
    if args.reprice:
        if not repriced:
            print("reprice: no trace row reported cache_read_tokens yet — nothing to measure")
            return 0
        print("reprice (legacy rows scaled by the cache-hit ratio measured in traces):")
        for row in repriced:
            src = "measured" if row["measured"] else f"factor from {row['factor_day']}"
            print(
                f"  day {row['day']}: billed ¥{row['billed']:.4f} → est ¥{row['estimate']:.4f}"
                f" · x{row['factor']:.3f} @ hit {row['hit_share'] * 100:.0f}% ({src})"
                f" · legacy ¥{row['legacy_billed']:.4f}"
            )
        print(
            f"  total: billed ¥{sum(r['billed'] for r in repriced):.4f}"
            f" → est ¥{sum(r['estimate'] for r in repriced):.4f}"
        )
    return 0


# -- prompt-size ---------------------------------------------------------------


def cmd_prompt_size(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} prompt-size",
        description="Byte breakdown of the prompt inputs for a workspace/session (offline).",
    )
    parser.add_argument("--workspace", type=Path, default=None, help="workspace dir")
    parser.add_argument("--output", type=Path, default=None, help="runs dir (with --session)")
    parser.add_argument(
        "--session", default=None, help="session key (fills workspace/history/goal)"
    )
    parser.add_argument("--message", default="", help="optional user message to measure")
    parser.add_argument("--top", type=int, default=8, help="top workspace files to list")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    from ..core.substrate import compose_system_prompt
    from ..infra import config, store

    ws: Path | None = Path(args.workspace).expanduser() if args.workspace else None
    sdir: Path | None = None
    if args.session:
        from ..core.turn_engine import TurnEngine

        out = args.output or (config.REPO_ROOT / "gateway_runs")
        eng = TurnEngine(model=config.default_model(), output_dir=out)
        sdir = eng.session_dir(args.session)
        if ws is None and (sdir / "workspace").is_dir():
            ws = sdir / "workspace"
    if ws is None or not ws.is_dir():
        print(
            "prompt-size: provide --workspace DIR or --session KEY with an existing workspace",
            file=sys.stderr,
        )
        return 2
    try:
        sp = compose_system_prompt(ws)
    except Exception:
        sp = ""
    sp_bytes = len(sp.encode("utf-8"))
    file_rows: list[dict[str, Any]] = []
    for p in sorted(ws.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts:
            continue
        try:
            data = p.read_bytes()
        except OSError:
            continue
        file_rows.append({"path": str(p.relative_to(ws)), "bytes": len(data)})
    file_rows.sort(key=lambda r: -r["bytes"])

    history_bytes = 0
    history_by_role: dict[str, int] = {}
    history_count = 0
    if sdir is not None and (sdir / "messages.jsonl").is_file():
        msgs = store.load_history(sdir)
        for m in msgs:
            role = m.get("role") if isinstance(m, dict) else getattr(m, "type", "?")
            content = m.get("content") if isinstance(m, dict) else getattr(m, "content", "")
            b = len(json.dumps(content, ensure_ascii=False, default=str).encode("utf-8"))
            history_bytes += b
            key = str(role or "?").lower()
            key = {"human": "user", "ai": "assistant"}.get(key, key)
            history_by_role[key] = history_by_role.get(key, 0) + b
            history_count += 1

    goal_bytes = 0
    goal_text = ""
    if sdir is not None and (sdir / "goal.json").is_file():
        try:
            g = json.loads((sdir / "goal.json").read_text(encoding="utf-8"))
            if isinstance(g, dict) and str(g.get("text") or "").strip():
                when = time.strftime(
                    "%Y-%m-%d %H:%M", time.localtime(float(g.get("created_at") or 0))
                )
                goal_text = (
                    f"[当前目标] {str(g['text']).strip()}\n"
                    f"（这是本会话的持久目标，设置于 {when}，已持续 {int(g.get('turns') or 0) + 1} 轮；"
                    "若用户本轮另有指示以其为准；用户可用 /goal clear 清除）"
                )
                goal_bytes = len(goal_text.encode("utf-8"))
        except (OSError, ValueError):
            goal_bytes = 0
    message_bytes = len(str(args.message or "").encode("utf-8"))
    components = [
        {"name": "system_prompt", "bytes": sp_bytes, "chars": len(sp)},
        {"name": "history", "bytes": history_bytes, "chars": history_bytes},
        {"name": "goal", "bytes": goal_bytes, "chars": len(goal_text)},
        {"name": "user_message", "bytes": message_bytes, "chars": len(str(args.message or ""))},
    ]
    total = sp_bytes + history_bytes + goal_bytes + message_bytes
    data = {
        "workspace": str(ws),
        "session": args.session,
        "session_dir": str(sdir) if sdir else None,
        "components": components,
        "total_bytes": total,
        "workspace_files": file_rows[: args.top],
        "workspace_total_bytes": sum(r["bytes"] for r in file_rows),
        "history": {"messages": history_count, "by_role": history_by_role},
        "not_included": [
            "tool schemas",
            "fixed tool-use notes appended when tools are present",
            "Hindsight memory recall",
            "deepagents built-in middleware/agent prompts",
        ],
    }
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print(f"prompt-size: workspace={ws}" + (f" session={args.session}" if args.session else ""))
    for comp in components:
        pct = (100.0 * comp["bytes"] / total) if total else 0.0
        print(f"  {comp['name']:14s} {comp['bytes']:9d} B  ({pct:5.1f}%)  {comp['chars']} chars")
    print(f"  {'total':14s} {total:9d} B")
    if history_count:
        roles = ", ".join(f"{k}={v}B" for k, v in sorted(history_by_role.items()))
        print(f"  history messages: {history_count} ({roles})")
    if file_rows:
        print("  top workspace files:")
        for r in file_rows[: args.top]:
            print(f"    {r['bytes']:8d} B  {r['path']}")
    print("  not included: " + "; ".join(data["not_included"]))
    return 0


# -- shell completion ----------------------------------------------------------


def completion_script(shell: str) -> str:
    from . import _COMMANDS

    names = sorted(_COMMANDS)
    if shell == "bash":
        words = " ".join(names)
        return (
            f"# {SLUG} bash completion\n"
            f"_{SLUG}_complete() {{\n"
            f'    local cur="${{COMP_WORDS[COMP_CWORD]}}"\n'
            f"    if [[ $COMP_CWORD -eq 1 ]]; then\n"
            f'        COMPREPLY=( $(compgen -W "{words}" -- "$cur") )\n'
            f"    fi\n"
            f"}}\n"
            f"complete -F _{SLUG}_complete {SLUG}\n"
        )
    if shell == "zsh":
        cmds = " ".join(names)
        return (
            f"#compdef {SLUG}\n"
            f"_{SLUG}() {{\n"
            f"  local -a commands\n"
            f"  commands=({cmds})\n"
            f"  _arguments '1:command:compadd -a commands' '*::arg:->args'\n"
            f"}}\n"
            f"compdef _{SLUG} {SLUG}\n"
        )
    if shell == "fish":
        lines = [f"# {SLUG} fish completion", f"complete -c {SLUG} -f"]
        for name in names:
            desc = _COMMANDS[name][2].replace("'", "\\'")
            lines.append(f"complete -c {SLUG} -n '__fish_use_subcommand' -a {name} -d '{desc}'")
        return "\n".join(lines) + "\n"
    raise ValueError(f"unsupported shell: {shell}")


def cmd_completion(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} completion", description="Print shell completion script (bash/zsh/fish)."
    )
    parser.add_argument("shell", choices=["bash", "zsh", "fish"])
    args = parser.parse_args(argv)
    print(completion_script(args.shell), end="")
    return 0


def cmd_sessions(argv: list[str] | None = None) -> int:
    """Conversation persistence: SQLite mirror search/reindex/stats."""
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} sessions",
        description="Conversation store: search/reindex/stats (SQLite mirror alongside JSONL).",
    )
    parser.add_argument(
        "--output", type=Path, default=None, help="runs dir (default: gateway/a2a/runs)"
    )
    sub = parser.add_subparsers(dest="action", required=True)
    p_re = sub.add_parser("reindex", help="build messages.db from JSONL for existing sessions")
    p_re.add_argument("--force", action="store_true", help="rebuild existing messages.db too")
    p_se = sub.add_parser("search", help="search conversation turns across sessions")
    p_se.add_argument("query")
    p_se.add_argument("--limit", type=int, default=5)
    p_st = sub.add_parser("stats", help="count sessions/turns and SQLite mirror coverage")
    for _sp in (p_re, p_se, p_st):
        _sp.add_argument("--output", type=Path, default=argparse.SUPPRESS, help="runs dir")
    args = parser.parse_args(argv)
    from ..infra import convdb

    if args.action == "search":
        rows = convdb.search_turns(
            [d / "sessions" for d in _default_dirs(args.output)], args.query, limit=args.limit
        )
        if not rows:
            print("(no matches)")
            return 0
        for r in rows:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(r.get("ts") or 0)))
            print(f"session={r['session']} turn={r['turn']} {when}")
            print("  user:", " ".join(str(r.get("user") or "").split())[:200])
            print("  assistant:", " ".join(str(r.get("assistant") or "").split())[:300])
        return 0
    if args.action == "stats":
        print(
            json.dumps(
                convdb.stats([d / "sessions" for d in _default_dirs(args.output)]),
                ensure_ascii=False,
            )
        )
        return 0
    totals = {"sessions": 0, "turns": 0, "batches": 0, "archives": 0, "skipped": 0}
    for runs_dir in _default_dirs(args.output):
        sessions_dir = runs_dir / "sessions"
        if not sessions_dir.is_dir():
            continue
        for sd in sorted(sessions_dir.iterdir()):
            if not sd.is_dir():
                continue
            if not any(
                (sd / n).is_file()
                for n in ("transcript.jsonl", "messages.jsonl", "messages.archive.jsonl")
            ):
                continue
            res = convdb.reindex_session(sd, force=bool(args.force))
            totals["sessions"] += 1
            totals["turns"] += res["turns"]
            totals["batches"] += res["batches"]
            totals["archives"] += res["archives"]
            totals["skipped"] += res["skipped"]
    print(
        f"reindexed sessions={totals['sessions']} turns={totals['turns']} "
        f"message_batches={totals['batches']} archives={totals['archives']} "
        f"skipped={totals['skipped']}"
    )
    return 0
