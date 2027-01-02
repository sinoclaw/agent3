"""``agent3 doctor`` — read-only self-diagnosis of the runtime it is about to run on.

Hermes has ``doctor`` (``--fix`` / ``--live`` / ``--ack``); this is agent³'s counterpart:
one command that answers "why is my gateway unhappy?" without changing anything.

Every check returns ``ok`` / ``warn`` / ``fail`` plus a short detail and a hint.  Nothing
is written and no network call is made unless ``--live`` is passed (three bounded probes:
the primary model, the fallback model and the Hindsight memory service).

    agent3 doctor                     # offline checks (files, config, leftovers)
    agent3 doctor --live              # + bounded real calls (LLM / fallback / memory)
    agent3 doctor --json              # machine-readable
    agent3 doctor --output gateway_runs   # which output dir to inspect
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .. import __version__
from ..core import skills as SK
from ..infra import config as C

OK, WARN, FAIL = "ok", "warn", "fail"
_ICON = {OK: "✓", WARN: "!", FAIL: "✗"}


@dataclass
class Check:
    name: str
    status: str
    detail: str
    hint: str = ""


def _present(value: str) -> bool:
    return bool(str(value or "").strip())


# -- offline checks -----------------------------------------------------------
def _editable_install() -> bool:
    """True when the installed ``agent3`` is an editable install (code read from the repo)."""
    try:
        import importlib.metadata as md

        raw = md.distribution("agent3").read_text("direct_url.json")
        return bool(raw) and bool(json.loads(raw).get("dir_info", {}).get("editable"))
    except Exception:
        return False


def check_version() -> Check:
    try:
        import importlib.metadata as md

        dist = md.version("agent3")
    except Exception:
        dist = ""
    if not dist:
        return Check(
            "version",
            WARN,
            f"{__version__} (no installed metadata)",
            "pip install -e . to refresh metadata",
        )
    if dist != __version__:
        if _editable_install():
            # an editable install runs the repo source, so a stale dist-info is cosmetic —
            # and refreshing it would mean re-running pip against the live gateway env
            return Check(
                "version",
                OK,
                f"{__version__} (editable install; dist metadata says {dist})",
            )
        return Check(
            "version",
            WARN,
            f"{__version__} (dist metadata says {dist})",
            "the install was not refreshed: pip install -e . --no-deps",
        )
    return Check("version", OK, f"{__version__} (metadata in sync)")


def check_entrypoint() -> Check:
    """The console script systemd's ExecStart runs, next to the running interpreter.

    ``pip install`` into the live env uninstalls the old distribution first and deletes this
    script; the running gateway survives, but the next restart dies with ``203/EXEC``.
    """
    script = Path(sys.executable).parent / "agent3"
    if script.is_file() and os.access(script, os.X_OK):
        return Check("entrypoint", OK, str(script))
    return Check(
        "entrypoint",
        FAIL,
        f"{script} missing — the next systemd restart would fail with 203/EXEC",
        "stop the service, then reinstall: systemctl stop agent3-gateway && "
        "/data/envs/agent3/bin/python -m pip install -e . --no-deps && "
        "systemctl start agent3-gateway",
    )


def check_repo() -> Check:
    root = C.REPO_ROOT
    git = root / ".git"
    if not git.exists():
        return Check("repo", WARN, f"{root} is not a git checkout", "run agent3 from a repo clone")
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        ref = head.split(":", 1)[1].strip() if head.startswith("ref:") else head
        sha = ""
        ref_file = git / ref
        if ref_file.is_file():
            sha = ref_file.read_text(encoding="utf-8").strip()[:7]
        elif (git / "packed-refs").is_file():
            for line in (git / "packed-refs").read_text(encoding="utf-8").splitlines():
                if line.endswith(" " + ref):
                    sha = line.split(" ", 1)[0][:7]
                    break
    except OSError:
        return Check("repo", WARN, f"{root}: unreadable .git", "")
    return Check("repo", OK, f"{root} @ {sha or '?'} ({ref.replace('refs/heads/', '')})")


def check_harness(self_dir: Path | None = None) -> Check:
    """The self-harness seeded into new session workspaces: prompt + skills + hooks."""
    d = Path(self_dir) if self_dir else C.DEFAULT_SELF_DIR
    if not d.is_dir():
        return Check(
            "harness",
            FAIL,
            f"self dir missing: {d}",
            "pass --self-dir or restore self/ in the repo",
        )
    prompt = d / "systemprompt.md"
    skills = (
        sorted(p.name for p in (d / "skills").glob("*/SKILL.md")) if (d / "skills").is_dir() else []
    )
    if not prompt.is_file():
        return Check("harness", FAIL, f"no systemprompt.md in {d}", "")
    broken: list[str] = []
    hooks_file = d / "hooks.json"
    if hooks_file.is_file():
        try:
            json.loads(hooks_file.read_text(encoding="utf-8"))
        except ValueError as exc:
            broken.append(f"hooks.json: {exc}")
    for plug in sorted((d / "plugin").glob("*.py")) if (d / "plugin").is_dir() else []:
        try:
            compile(plug.read_text(encoding="utf-8"), str(plug), "exec")
        except SyntaxError as exc:
            broken.append(f"plugin/{plug.name}: {exc}")
    if broken:
        return Check(
            "harness",
            FAIL,
            "; ".join(broken),
            "fix the file or delete it — a broken hook blocks tool calls",
        )
    return Check("harness", OK, f"{d} — prompt + {len(skills)} skill(s)")


def check_llm() -> Check:
    from ..core import llm

    try:
        creds = llm.resolve_credentials()
    except Exception as exc:
        return Check(
            "llm.credentials", FAIL, str(exc), "set AGENT3_LLM_BASE_URL + AGENT3_LLM_API_KEY"
        )
    if not _present(creds.api_key):
        return Check("llm.credentials", FAIL, f"{creds.base_url} — empty api key", "")
    return Check(
        "llm.credentials", OK, f"{creds.base_url} (key present), default model {C.default_model()}"
    )


def check_fallback_model() -> Check:
    spec = C.fallback_model_spec()
    if not spec:
        return Check(
            "llm.fallback",
            WARN,
            "no fallback model configured",
            "set AGENT3_FALLBACK_MODEL (and _BASE_URL/_API_KEY) or a fallback_model block in the shared config",
        )
    base, key = str(spec.get("base_url") or ""), str(spec.get("api_key") or "")
    if not base and not key:
        # no endpoint of its own ⇒ the primary credentials are used (same provider, other model)
        return Check(
            "llm.fallback",
            WARN,
            f"{spec['model']} via the primary endpoint — model-level fallback only "
            "(same provider/key, not independent redundancy)",
            "set AGENT3_FALLBACK_BASE_URL and AGENT3_FALLBACK_API_KEY to an independent provider",
        )
    if not base or not key:
        return Check(
            "llm.fallback",
            WARN,
            f"{spec['model']} — half-configured ({'base_url' if base else 'api_key'} missing)",
            "set both AGENT3_FALLBACK_BASE_URL and AGENT3_FALLBACK_API_KEY",
        )
    return Check("llm.fallback", OK, f"{spec['model']} @ {base} (key present)")


def check_memory() -> Check:
    from ..tools import memory

    url = memory.base_url()
    host, _, port = url.replace("http://", "").replace("https://", "").partition(":")
    port = int(port.split("/")[0] or 80) if port else 80
    if _port_open(host or "127.0.0.1", port):
        return Check("memory", OK, f"{url} reachable, bank {memory.default_bank()}")
    return Check(
        "memory",
        WARN,
        f"{url} not reachable",
        "start Hindsight or set AGENT3_HINDSIGHT_URL; memory_recall will fail",
    )


def check_switch(now: float | None = None) -> Check:
    """The gateway kill switch: a paused gateway answers every chat with "已暂停"."""
    from ..core import switch

    st = switch.state(now)
    if st.paused:
        return Check(
            "switch",
            WARN,
            switch.describe(st, now).replace("⏸ 已暂停", "paused").replace("\n", " "),
            "chat messages, cron jobs and A2A tasks are not executed — `agent3 resume` to lift it",
        )
    if st.failures:
        return Check(
            "switch",
            OK,
            f"running; failure streak {st.failures}/{switch.failure_threshold()}",
        )
    return Check("switch", OK, "running (not paused)")


def check_cron(now: float | None = None) -> Check:
    from ..tools.cron import CronStore

    path = C.cron_file()
    if not path.is_file():
        return Check("cron", OK, f"no cron store yet ({path})")
    store = CronStore(path)
    jobs = store.list()
    ts = time.time() if now is None else now
    overdue = [j for j in jobs if j.enabled and j.next_run and j.next_run < ts - 300]
    if overdue:
        return Check(
            "cron",
            WARN,
            f"{len(jobs)} job(s), {len(overdue)} overdue since >5min (gateway cron loop may be stopped)",
            "restart the gateway or check `agent3 cron list`",
        )
    return Check("cron", OK, f"{len(jobs)} job(s) in {path}")


def _pid_alive(pid: int) -> bool:
    """True when a process with this pid exists (EPERM still means it exists)."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _inflight_markers(sessions_dir: Path) -> tuple[list[str], list[str]]:
    """Split ``inflight.json`` markers into (live, stale) session names.

    ``inflight.json`` records the gateway pid that is running the turn: a marker whose pid
    is still alive is a turn in flight right now (healthy), only a dead pid's marker is
    leftover from a crashed process.
    """
    live: list[str] = []
    stale: list[str] = []
    for path in sorted(sessions_dir.glob("*/inflight.json")):
        pid = 0
        try:
            pid = int(json.loads(path.read_text(encoding="utf-8")).get("pid") or 0)
        except Exception:
            pid = 0
        (live if _pid_alive(pid) else stale).append(path.parent.name)
    return live, stale


def check_output_dir(output_dir: Path, now: float | None = None) -> Check:
    """Gateway state: sessions, leftover inflight markers, recent ledger errors."""
    from ..infra import ledger

    if not output_dir.is_dir():
        return Check("gateway.state", OK, f"no output dir yet ({output_dir})")
    sessions = (
        [p for p in (output_dir / "sessions").iterdir() if p.is_dir()]
        if (output_dir / "sessions").is_dir()
        else []
    )
    live, stale = _inflight_markers(output_dir / "sessions")
    rows = ledger.read_ledger(output_dir)
    recent = [
        r for r in rows if float(r.get("ts") or 0) >= (time.time() if now is None else now) - 86400
    ]
    errors = [r for r in recent if r.get("error")]
    detail = f"{len(sessions)} session(s), {len(rows)} ledger row(s) ({len(errors)} error(s) in the last 24h)"
    if stale:
        return Check(
            "gateway.state",
            WARN,
            f"{detail}; {len(stale)} leftover inflight marker(s): {', '.join(stale[:3])}",
            "the next gateway boot turns them into interrupted-turn rows",
        )
    if live:
        detail += f"; {len(live)} turn(s) in flight ({', '.join(live[:3])})"
    if len(recent) >= 3 and len(errors) == len(recent):
        return Check(
            "gateway.state",
            WARN,
            f"{detail} — every recent turn failed",
            "check `agent3 trace --output ...`",
        )
    return Check("gateway.state", OK, detail)


def check_a2a() -> Check:
    token_file = C.a2a_token_file()
    peers_file = C.a2a_peers_file()
    bits: list[str] = []
    status = OK
    if token_file.is_file():
        mode = token_file.stat().st_mode & 0o777
        bits.append(f"token file {token_file} ({oct(mode)})")
        if mode & 0o077:
            status, bits[-1] = (
                WARN,
                f"token file {token_file} is {oct(mode)} (group/world readable)",
            )
    else:
        bits.append(f"no token file ({token_file})")
    peers = 0
    if peers_file.is_file():
        try:
            doc = json.loads(peers_file.read_text(encoding="utf-8"))
            peers = len(doc) if isinstance(doc, (list, dict)) else 0
        except ValueError:
            status = WARN
            bits.append("peers file is not valid JSON")
    bits.append(f"{peers} A2A peer(s)")
    return Check("a2a", status, ", ".join(bits))


def check_disk(output_dir: Path) -> Check:
    target = output_dir if output_dir.exists() else C.REPO_ROOT
    try:
        usage = shutil.disk_usage(target)
    except OSError as exc:
        return Check("disk", WARN, f"{target}: {exc}")
    free_gb = usage.free / 1e9
    detail = f"{free_gb:.1f} GB free on {target}"
    if free_gb < 1.0:
        return Check("disk", FAIL, detail, "free space or prune old sessions (retention)")
    if free_gb < 5.0:
        return Check("disk", WARN, detail, "")
    return Check("disk", OK, detail)


def check_compaction() -> Check:
    """Compaction profile + effective thresholds (context growth / cost guard)."""
    from ..core import compaction

    st = compaction.settings()
    problem = compaction.profile_problem()
    if problem:
        return Check(
            "compaction",
            WARN,
            problem,
            "set AGENT3_COMPACT_PROFILE to balanced|aggressive|conservative",
        )
    return Check("compaction", OK, st.describe())


def check_sandbox() -> Check:
    """Whether the opt-in execute sandbox is enabled and usable here."""
    from ..core import sandbox as SB

    if not SB.sandbox_enabled():
        return Check(
            "sandbox", OK, "disabled (set AGENT3_SANDBOX=1 to run execute in unshare namespaces)"
        )
    if SB.sandbox_available():
        return Check("sandbox", OK, "enabled (unshare user/mount/net/pid/uts/ipc namespaces)")
    return Check(
        "sandbox",
        WARN,
        "AGENT3_SANDBOX=1 but unprivileged unshare is unavailable; execute will fail closed",
        "enable user namespaces or unset AGENT3_SANDBOX",
    )


def check_optional_deps() -> Check:
    missing: list[str] = []
    for module, label in (
        ("langchain", "langchain"),
        ("deepagents", "deepagents"),
        ("playwright", "browser"),
        ("edge_tts", "tts"),
    ):
        try:
            __import__(module)
        except Exception:
            missing.append(label)
    if missing:
        return Check(
            "deps",
            WARN,
            f"optional extras missing: {', '.join(missing)}",
            "pip install -e '.[all]'",
        )
    return Check("deps", OK, "core + browser + tts installed")


# -- live probes (only with --live) --------------------------------------------
def _port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe_model(
    model: str, base_url: str = "", api_key: str = "", timeout: float = 30.0
) -> tuple[bool, str]:
    """One tiny real chat call; returns (ok, detail)."""
    from ..core.llm import make_chat_model

    started = time.time()
    try:
        chat = make_chat_model(
            model, base_url=base_url, api_key=api_key, timeout=int(timeout), max_retries=0
        )
        reply = chat.invoke("ping")
    except Exception as exc:
        return False, f"{type(exc).__name__}: {str(exc)[:160]}"
    elapsed = time.time() - started
    text = str(getattr(reply, "content", "") or "")[:40].replace("\n", " ")
    return True, f"{model} answered in {elapsed:.1f}s ({text!r})"


def check_live_llm() -> Check:
    model = C.default_model()
    ok, detail = probe_model(model)
    return Check(
        "llm.live", OK if ok else FAIL, detail, "" if ok else "primary model is not answering"
    )


def check_live_fallback() -> Check:
    spec = C.fallback_model_spec()
    if not spec:
        return Check("llm.live_fallback", WARN, "no fallback model configured")
    ok, detail = probe_model(spec["model"], spec.get("base_url", ""), spec.get("api_key", ""))
    return Check(
        "llm.live_fallback",
        OK if ok else WARN,
        detail,
        "" if ok else "the fallback would not save a failed turn",
    )


def check_live_memory() -> Check:
    from ..tools import memory

    started = time.time()
    try:
        c = memory._client()
        c.recall(bank_id=memory.default_bank(), query="doctor probe", max_tokens=64)
    except Exception as exc:
        return Check(
            "memory.live", WARN, f"{memory.base_url()}: {type(exc).__name__}: {str(exc)[:120]}"
        )
    return Check("memory.live", OK, f"{memory.base_url()} answered in {time.time() - started:.1f}s")


# -- driver -------------------------------------------------------------------
def check_plugins() -> Check:
    """Builtin plugin count + installed manifest health (static; never executes plugins)."""
    from ..core import plugin_store as PS

    builtin_dir = Path(__file__).resolve().parent.parent / "builtin_plugins"
    builtin = (
        len(
            [
                p
                for p in builtin_dir.glob("*.py")
                if not p.name.startswith("_") and p.name != "__init__.py"
            ]
        )
        if builtin_dir.is_dir()
        else 0
    )
    try:
        installed = PS.installed_entries()
    except Exception as exc:
        return Check("plugins", WARN, f"{builtin} builtin; installed listing failed: {exc}")
    enabled = [e for e in installed if e["enabled"]]
    bad_enabled = [e for e in enabled if not e["valid"]]
    bad_disabled = [e for e in installed if e["enabled"] is False and not e["valid"]]
    if bad_enabled:
        names = ", ".join(f"{e['name']} ({'; '.join(e['errors'])[:120]})" for e in bad_enabled)
        return Check(
            "plugins",
            FAIL,
            f"{builtin} builtin; {len(installed)} installed; enabled invalid: {names}",
            hint="fix manifest / run `agent3 plugins update <name>` or `plugins rehash <name>`",
        )
    if bad_disabled:
        names = ", ".join(e["name"] for e in bad_disabled)
        return Check(
            "plugins",
            WARN,
            f"{builtin} builtin; {len(installed)} installed ({len(enabled)} enabled); invalid disabled: {names}",
            hint="run `agent3 plugins check`",
        )
    return Check(
        "plugins",
        OK,
        f"{builtin} builtin; {len(installed)} installed ({len(enabled)} enabled)",
    )


def check_skill_audit() -> Check:
    """Report skill security-audit log stats and permissions; problems warn."""
    home = C.agent3_home()
    stats = SK.skill_audit_stats(home)
    detail = f"{stats['rows']} row(s) (blocked {stats['blocked']}, invalid {stats['invalid']})"
    path = Path(home) / SK.SKILL_AUDIT_FILE
    mode: int | None = None
    if path.is_file():
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except OSError:
            mode = None
    broad = mode is not None and bool(mode & 0o077)
    if broad:
        detail += f", mode {mode:04o}"
    if stats["invalid"] or broad:
        hints = []
        if stats["invalid"]:
            hints.append("inspect `skills-audit.jsonl` for malformed lines (read is best-effort)")
        if broad:
            hints.append(f"tighten permissions: chmod 600 {path}")
        return Check("skills.audit", WARN, detail, hint="; ".join(hints))
    return Check("skills.audit", OK, detail)


def run_checks(
    output_dir: Path | None = None, *, live: bool = False, self_dir: Path | None = None
) -> list[Check]:
    out = Path(output_dir) if output_dir else C.REPO_ROOT / "gateway_runs"
    checks = [
        check_version(),
        check_entrypoint(),
        check_repo(),
        check_harness(self_dir),
        check_llm(),
        check_fallback_model(),
        check_memory(),
        check_switch(),
        check_cron(),
        check_output_dir(out),
        check_a2a(),
        check_disk(out),
        check_compaction(),
        check_sandbox(),
        check_optional_deps(),
        check_plugins(),
        check_skill_audit(),
    ]
    if live:
        checks += [check_live_llm(), check_live_fallback(), check_live_memory()]
    return checks


def exit_code(checks: list[Check]) -> int:
    return 1 if any(c.status == FAIL for c in checks) else 0


def cmd_doctor(argv: list[str] | None = None) -> int:
    import argparse

    from .. import SLUG

    parser = argparse.ArgumentParser(
        prog=f"{SLUG} doctor",
        description="Read-only self-diagnosis: config, harness, sessions, cron, A2A (+ --live probes).",
    )
    parser.add_argument(
        "--config", type=Path, default=None, help="gateway YAML; its <config>.env is loaded first"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="gateway output dir to inspect (default gateway_runs)",
    )
    parser.add_argument(
        "--self-dir", type=Path, default=None, help="harness dir to check (default self/)"
    )
    parser.add_argument(
        "--live", action="store_true", help="also make bounded real calls (LLM, fallback, memory)"
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.config is not None:
        config_path = args.config
    elif C.current_profile():
        config_path = C.default_gateway_config()
    else:
        config_path = C.REPO_ROOT / "agent3-gateway.yaml"
    env_file = C.gateway_env_file(config_path if Path(config_path).is_file() else None)
    loaded = C.load_env_file(env_file)
    output_dir = args.output
    if output_dir is None and C.current_profile():
        output_dir = C.default_output_dir("gateway")

    checks = run_checks(output_dir, live=args.live, self_dir=args.self_dir)
    if loaded:
        checks.insert(
            0, Check("env.file", OK, f"{env_file}: {loaded} variable(s) loaded for this run")
        )
    if args.json:
        print(
            json.dumps(
                {"checks": [asdict(c) for c in checks], "ok": exit_code(checks) == 0},
                ensure_ascii=False,
                indent=2,
            )
        )
        return exit_code(checks)
    for c in checks:
        line = f"{_ICON.get(c.status, '?')} {c.name:<20} {c.detail}"
        print(line)
        if c.hint:
            print(f"    → {c.hint}")
    bad = [c for c in checks if c.status == FAIL]
    warn = [c for c in checks if c.status == WARN]
    print(
        f"\n{len(checks)} check(s): {len(checks) - len(bad) - len(warn)} ok, {len(warn)} warn, {len(bad)} fail"
    )
    return exit_code(checks)


__all__ = ["Check", "cmd_doctor", "exit_code", "probe_model", "run_checks"]
