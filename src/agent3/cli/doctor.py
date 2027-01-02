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


def check_python_env() -> Check:
    """Interpreter / sqlite / venv facts (the runtime doctor would use)."""
    import sqlite3

    version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    venv = os.environ.get("VIRTUAL_ENV", "") or (
        sys.prefix if sys.prefix != getattr(sys, "base_prefix", sys.prefix) else ""
    )
    detail = f"Python {version} @ {sys.executable}"
    detail += f" (venv {venv})" if venv else " (no venv)"
    detail += f", sqlite {sqlite3.sqlite_version}"
    return Check("python.env", OK, detail)


def check_config_file(config_path: Path | None = None) -> Check:
    """Gateway YAML parse + adjacent env-file permissions."""
    path = (
        Path(config_path)
        if config_path is not None
        else (
            C.default_gateway_config()
            if C.current_profile()
            else C.REPO_ROOT / "agent3-gateway.yaml"
        )
    )
    if not path.is_file():
        return Check("config.file", OK, f"no gateway config file ({path}) — using env/defaults")
    try:
        import yaml

        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return Check(
            "config.file",
            FAIL,
            f"{path}: {type(exc).__name__}: {str(exc)[:160]}",
            "fix YAML syntax",
        )
    if doc is not None and not isinstance(doc, dict):
        return Check("config.file", FAIL, f"{path}: top-level YAML is not a mapping")
    env_file = C.gateway_env_file(path)
    detail = f"{path} parsed"
    if env_file.is_file():
        mode = stat.S_IMODE(env_file.stat().st_mode)
        detail += f"; env {env_file} ({mode:04o})"
        if mode & 0o077:
            return Check(
                "config.file",
                WARN,
                detail,
                f"env file is group/world readable: chmod 600 {env_file}",
            )
    else:
        detail += f"; no env file ({env_file})"
    return Check("config.file", OK, detail)


def check_tls_ca() -> Check:
    """Default TLS trust store is loadable before the first HTTPS call."""
    import ssl

    try:
        ctx = ssl.create_default_context()
        stats = ctx.cert_store_stats()
        loaded = int(stats.get("x509", 0))
        source = "system"
    except Exception as exc:
        return Check(
            "tls.ca", WARN, f"default TLS context failed: {exc}", "install ca-certificates"
        )
    if loaded <= 0:
        try:
            import certifi

            bundle = certifi.where()
            c2 = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            c2.load_verify_locations(cafile=bundle)
            loaded = int(c2.cert_store_stats().get("x509", 0))
            source = bundle
        except Exception:
            loaded = 0
            source = ""
    if loaded <= 0:
        return Check("tls.ca", WARN, "no CA certificates loaded", "install ca-certificates")
    return Check("tls.ca", OK, f"{loaded} CA certificate(s) loaded ({source})")


def check_external_tools() -> Check:
    """git / ripgrep / node / chromium availability on PATH."""
    tools = {}
    for name in ("git", "rg", "node"):
        tools[name] = shutil.which(name) or ""
    chromium = (
        shutil.which("chromium")
        or shutil.which("chromium-browser")
        or shutil.which("google-chrome")
        or ""
    )
    browser_dir = Path(
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or (Path.home() / ".cache" / "ms-playwright")
    )
    pw_chromium = browser_dir.is_dir() and any(
        p.name.startswith("chromium") for p in browser_dir.iterdir()
    )
    detail = ", ".join(f"{name} {'✓' if path else '—'}" for name, path in tools.items())
    detail += f", chromium {'✓' if chromium else ('✓ (playwright)' if pw_chromium else '—')}"
    if not tools["git"] or not tools["rg"]:
        return Check(
            "external.tools",
            WARN,
            detail,
            "install git / ripgrep (needed by repository and search tools)",
        )
    return Check("external.tools", OK, detail)


def check_tools_availability() -> Check:
    """Feature switches / plugin gates that decide which tools are exposed."""
    flags = {
        "plugin_tools": ("AGENT3_PLUGIN_TOOLS", "0"),
        "installed_plugins": ("AGENT3_INSTALLED_PLUGINS", "0"),
        "tool_search": ("AGENT3_TOOL_SEARCH", ""),
        "computer_use": ("AGENT3_COMPUTER_USE", "0"),
        "shell_backend": ("AGENT3_SHELL_BACKEND", "local"),
    }
    values = {}
    for label, (name, default) in flags.items():
        raw = C.env(name, "")
        if label in {"plugin_tools", "installed_plugins", "computer_use"}:
            values[label] = "on" if raw.strip().lower() in {"1", "true", "yes", "on"} else "off"
        else:
            values[label] = raw or default
    detail = ", ".join(f"{k}={v}" for k, v in values.items())
    return Check("tools.availability", OK, detail)


def check_mcp_security() -> Check:
    """Flag suspicious stdio MCP server commands (never connects to servers)."""
    import re

    from ..tools import mcp as MCP

    path = MCP.mcp_config_path()
    try:
        servers = MCP.load_mcp_servers(path)
    except Exception as exc:
        return Check("mcp.security", WARN, f"{path}: {exc}", "fix mcp.json syntax")
    suspicious: list[str] = []
    for server in servers:
        if not server.command:
            continue
        command = server.command
        args = list(server.args or [])
        line = " ".join([command, *args])
        reasons: list[str] = []
        if re.search(r"(^|[\s;&|])(sudo|doas)(\s|$)", line):
            reasons.append("privilege escalation")
        if re.search(r"\brm\s+-[a-z]*r", line):
            reasons.append("recursive delete")
        if any(ch in command for ch in (";", "|", "&", "`", "$(")) or any(
            ch in arg for arg in args for ch in (";", "|", "&", "`", "$(")
        ):
            reasons.append("shell metacharacter")
        if Path(command).name in {"sh", "bash", "zsh"} and any(a in {"-c", "-lc"} for a in args):
            reasons.append("shell -c")
        if reasons:
            suspicious.append(f"{server.name} ({', '.join(sorted(set(reasons)))})")
    broad = path.is_file() and bool(stat.S_IMODE(path.stat().st_mode) & 0o077)
    bit = f"{path}: {len(servers)} server(s)"
    if broad:
        bit += " (group/world readable)"
    if suspicious or broad:
        detail = bit + (f"; suspicious: {', '.join(suspicious)}" if suspicious else "")
        return Check(
            "mcp.security",
            WARN,
            detail,
            f"review stdio commands in {path}; keep the config at 0600",
        )
    return Check("mcp.security", OK, bit)


def check_skills_hub() -> Check:
    """Skill tap config/cache health (read-only, no network)."""
    from ..core import skill_hub as SKH

    home = C.agent3_home()
    taps_path = home / SKH.TAPS_FILE
    if not taps_path.is_file():
        return Check("skills.hub", OK, f"no taps configured ({taps_path})")
    try:
        doc = json.loads(taps_path.read_text(encoding="utf-8"))
        raw = doc.get("taps") if isinstance(doc, dict) else None
        if not isinstance(raw, dict):
            raise ValueError("missing 'taps' mapping")
    except Exception as exc:
        return Check(
            "skills.hub", WARN, f"{taps_path}: invalid JSON ({exc})", "repair skill_taps.json"
        )
    taps = SKH.load_taps(home)
    missing = []
    for name, entry in taps.items():
        if str(entry.get("type") or "") == "dir":
            src = str(entry.get("path") or entry.get("source") or "")
            if src and not Path(src).expanduser().is_dir():
                missing.append(f"{name}={src}")
    cache_dir = home / SKH.HUB_DIR / "taps"
    cached = len([p for p in cache_dir.iterdir() if p.is_dir()]) if cache_dir.is_dir() else 0
    detail = f"{len(taps)} tap(s), {cached} cached"
    if missing:
        return Check(
            "skills.hub",
            WARN,
            detail + f"; missing dirs: {', '.join(missing)}",
            "fix or remove the tap",
        )
    return Check("skills.hub", OK, detail)


def check_plugins_shadowed(self_dir: Path | None = None) -> Check:
    """Workspace/harness plugin files that shadow a builtin plugin name."""
    from ..core import plugin_store as PS

    builtin_dir = Path(__file__).resolve().parent.parent / "builtin_plugins"
    builtin = (
        {
            p.stem
            for p in builtin_dir.glob("*.py")
            if not p.name.startswith("_") and p.name != "__init__.py"
        }
        if builtin_dir.is_dir()
        else set()
    )
    d = Path(self_dir) if self_dir else C.DEFAULT_SELF_DIR
    shadow: list[str] = []
    plugin_dir = d / "plugin"
    if plugin_dir.is_dir():
        shadow.extend(
            f"harness/{p.name}" for p in sorted(plugin_dir.glob("*.py")) if p.stem in builtin
        )
    try:
        installed = PS.installed_entries()
    except Exception:
        installed = []
    shadow.extend(
        f"installed/{entry.get('name')}" for entry in installed if str(entry.get("name")) in builtin
    )
    if shadow:
        return Check(
            "plugins.shadowed",
            WARN,
            f"builtin plugin(s) shadowed by: {', '.join(shadow)}",
            "rename/remove the override if it is not intentional",
        )
    return Check("plugins.shadowed", OK, f"{len(builtin)} builtin; no shadowed names")


def check_checkpoint_store(output_dir: Path) -> Check:
    """Turn-checkpoint switch and leftover graph-state footprint."""
    raw = C.env("AGENT3_TURN_CHECKPOINT", "1").strip().lower()
    enabled = raw not in {"0", "false", "no", "off"}
    sessions = output_dir / "sessions"
    files = sorted(sessions.glob("*/graph_state.pkl")) if sessions.is_dir() else []
    total = 0
    for p in files:
        try:
            total += p.stat().st_size
        except OSError:
            pass
    detail = f"checkpoints {'on' if enabled else 'off'}; {len(files)} file(s), {total / 1e6:.1f} MB"
    if enabled and total > 256 * 1024 * 1024:
        return Check(
            "checkpoint.store",
            WARN,
            detail,
            "interrupted turns left large graph_state.pkl files; inspect `agent3 doctor --output`",
        )
    return Check("checkpoint.store", OK, detail)


def _systemd_show(unit: str) -> dict[str, str]:
    """Parse ``systemctl show`` for *unit*; empty when systemd is unavailable."""
    import subprocess

    if not shutil.which("systemctl"):
        return {}
    try:
        proc = subprocess.run(
            [
                "systemctl",
                "show",
                "-p",
                "LoadState",
                "-p",
                "ActiveState",
                "-p",
                "SubState",
                "-p",
                "MainPID",
                "-p",
                "ExecStart",
                unit,
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except Exception:
        return {}
    out: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            out[key.strip()] = value.strip()
    return out


def check_gateway_supervision() -> Check:
    """Whether the gateway's systemd unit is actually running (when one exists)."""
    unit = C.env("AGENT3_GATEWAY_UNIT", "agent3-gateway")
    info = _systemd_show(unit)
    if not info:
        return Check("gateway.supervision", OK, "systemd unit not detected (unmanaged/non-systemd)")
    load = info.get("LoadState", "")
    if load == "not-found":
        return Check("gateway.supervision", OK, f"unit {unit} not installed")
    active = info.get("ActiveState", "")
    sub = info.get("SubState", "")
    try:
        pid = int(info.get("MainPID", "0") or 0)
    except ValueError:
        pid = 0
    exec_line = info.get("ExecStart", "")
    exec_bits = exec_line.split("=", 1)[-1].split(";")[0].strip()
    detail = f"{unit}: {active}/{sub}" + (f", MainPID {pid}" if pid else "")
    if exec_bits:
        detail += f", ExecStart {exec_bits[:120]}"
    if active != "active" or pid <= 0:
        return Check(
            "gateway.supervision",
            WARN,
            detail,
            f"systemctl status {unit} — the gateway may be down or restarting",
        )
    return Check("gateway.supervision", OK, detail)


def check_profiles() -> Check:
    """Profile directories and profile.yaml readability."""
    root = C.profiles_root()
    if not root.is_dir():
        return Check("profiles", OK, "no profiles (single default home)")
    names: list[str] = []
    bad: list[str] = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        try:
            C.validate_profile_name(d.name)
        except ValueError:
            bad.append(f"{d.name} (invalid name)")
            continue
        names.append(d.name)
        yaml_path = d / "profile.yaml"
        if yaml_path.is_file():
            try:
                import yaml

                doc = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
                if doc is not None and not isinstance(doc, dict):
                    bad.append(f"{d.name} (profile.yaml not a mapping)")
            except Exception as exc:
                bad.append(f"{d.name} (profile.yaml: {type(exc).__name__})")
    detail = f"{len(names)} profile(s)" + (f": {', '.join(names)}" if names else "")
    if bad:
        return Check(
            "profiles", WARN, detail + f"; invalid: {', '.join(bad)}", "fix profile directories"
        )
    return Check("profiles", OK, detail)


def check_required_packages() -> Check:
    """Every non-extra requirement from the installed agent3 metadata is present."""
    from importlib import metadata

    try:
        reqs = metadata.requires("agent3") or []
    except Exception as exc:
        return Check(
            "required.packages", WARN, f"cannot read installed metadata: {exc}", "pip install -e ."
        )
    missing: list[str] = []
    checked = 0
    for raw in reqs:
        text = str(raw)
        if "extra ==" in text:
            continue
        name = text.split(";", 1)[0].strip()
        for sep in ("[", "<", ">", "=", "!", "~", " "):
            name = name.split(sep, 1)[0]
        name = name.strip()
        if not name:
            continue
        checked += 1
        try:
            metadata.version(name)
        except Exception:
            missing.append(name)
    if missing:
        return Check(
            "required.packages",
            FAIL,
            f"{checked} required; missing: {', '.join(sorted(set(missing)))}",
            "pip install -e . (check pip output for the failed wheel)",
        )
    return Check("required.packages", OK, f"{checked} required package(s) installed")


def check_security_advisories() -> Check:
    """Compromised-package advisories (offline); acked IDs are silent."""
    from ..core import security_advisories as SA

    hits = SA.filter_unacked(SA.detect_compromised())
    if not hits:
        return Check("security.advisories", OK, "no active advisories")
    parts = [f"{h.advisory.id}: {h.package}=={h.installed_version}" for h in hits]
    first = hits[0].advisory
    return Check(
        "security.advisories",
        WARN,
        "; ".join(parts),
        f"{first.remediation[0] if first.remediation else 'remove the package'}; "
        f"ack after cleanup: agent3 doctor --ack {first.id}",
    )


def check_terminal_backend(self_dir: Path | None = None) -> Check:
    """Shell backend selected for ``execute`` and whether it is statically available."""
    import importlib.util
    import re

    from ..core import shell_backends as SB

    requested = SB.requested_backend()
    sandbox_on = C.env("AGENT3_SANDBOX", "").strip().lower() in {"1", "true", "yes", "on"}
    effective = (
        "sandbox"
        if (requested == "sandbox" or (requested == "local" and sandbox_on))
        else requested
    )
    if effective == "local":
        return Check("terminal.backend", OK, "local (deepagents LocalShellBackend)")
    if effective == "sandbox":
        from ..core import sandbox as SBX

        if SBX.sandbox_available():
            return Check("terminal.backend", OK, "sandbox (unshare namespaces)")
        return Check(
            "terminal.backend",
            WARN,
            "sandbox requested but unprivileged unshare is unavailable",
            "enable user namespaces or set AGENT3_SHELL_BACKEND=local",
        )
    if effective == "swe-rex":
        if importlib.util.find_spec("swerex") is not None:
            return Check("terminal.backend", OK, "swe-rex (swerex installed; builtin plugin)")
        return Check(
            "terminal.backend",
            WARN,
            "swe-rex requested but the optional swerex package is not installed",
            "pip install -e '.[shell]'",
        )
    pattern = re.compile(r"register_shell_backend\(\s*[\"']([^\"']+)[\"']")
    sources: list[tuple[str, str]] = []
    d = Path(self_dir) if self_dir else C.DEFAULT_SELF_DIR
    plugin_dir = d / "plugin"
    if plugin_dir.is_dir():
        for p in sorted(plugin_dir.glob("*.py")):
            try:
                sources.append(
                    (f"harness/{p.name}", p.read_text(encoding="utf-8", errors="replace"))
                )
            except OSError:
                continue
    from ..core import plugin_store as PS

    try:
        entries = PS.installed_entries()
    except Exception:
        entries = []
    for entry in entries:
        if not entry.get("enabled") or not entry.get("valid"):
            continue
        if "shell_backends" not in (entry.get("permissions") or []):
            continue
        path = Path(str(entry.get("dir") or "")) / str(entry.get("entry") or "plugin.py")
        try:
            sources.append(
                (
                    f"installed/{entry.get('name')}",
                    path.read_text(encoding="utf-8", errors="replace"),
                )
            )
        except OSError:
            continue
    providers = [label for label, text in sources if effective in pattern.findall(text)]
    if providers:
        return Check("terminal.backend", OK, f"{effective} (registered by {', '.join(providers)})")
    return Check(
        "terminal.backend",
        WARN,
        f"{effective!r} requested but not found in harness/installed plugins (static scan)",
        "check that the plugin declares shell_backends permission and registers this name; it fails closed at build",
    )


def check_config_drift(config_path: Path | None = None) -> Check:
    """Gateway YAML structure + unknown top-level/channel/route keys (typos drift silently)."""
    path = (
        Path(config_path)
        if config_path is not None
        else (
            C.default_gateway_config()
            if C.current_profile()
            else C.REPO_ROOT / "agent3-gateway.yaml"
        )
    )
    if not path.is_file():
        return Check("config.drift", OK, f"no gateway config file ({path})")
    try:
        import yaml

        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return Check("config.drift", FAIL, f"{path}: {type(exc).__name__}: {str(exc)[:160]}")
    if doc is None:
        doc = {}
    if not isinstance(doc, dict):
        return Check("config.drift", FAIL, f"{path}: top-level YAML is not a mapping")
    known_top = {"channels", "profile_routes"}
    unknown: list[str] = []
    unknown.extend(f"top:{k}" for k in sorted(set(doc) - known_top))
    raw_channels = doc.get("channels")
    known_channel = {"type", "id", "config", "tenant_id"}
    if isinstance(raw_channels, list):
        for i, entry in enumerate(raw_channels):
            if isinstance(entry, dict):
                unknown.extend(f"channels[{i}].{k}" for k in sorted(set(entry) - known_channel))
    known_route = {
        "name",
        "profile",
        "channel_id",
        "channel_type",
        "subject_id",
        "chat_type",
        "platform",
        "user_id",
        "chat_id",
        "thread_id",
        "guild_id",
        "enabled",
        "bot_profile",
    }
    raw_routes = doc.get("profile_routes")
    if isinstance(raw_routes, list):
        for i, entry in enumerate(raw_routes):
            if isinstance(entry, dict):
                unknown.extend(f"profile_routes[{i}].{k}" for k in sorted(set(entry) - known_route))
    errors: list[str] = []
    try:
        cfg = C.GatewayConfig.from_mapping(doc)
        summary = f"{len(cfg.channels)} channel(s), {len(cfg.profile_routes)} route(s)"
    except Exception as exc:
        summary = "invalid gateway config"
        errors.append(str(exc)[:200])
    if errors:
        return Check(
            "config.drift",
            FAIL,
            f"{path}: {summary}: {'; '.join(errors)}",
            "fix gateway YAML structure (GatewayConfig.from_mapping rejects it at startup)",
        )
    if unknown:
        return Check(
            "config.drift",
            WARN,
            f"{path}: {summary}; unknown keys: {', '.join(unknown[:8])}"
            + (" ..." if len(unknown) > 8 else ""),
            "remove/typo-fix unknown keys — GatewayConfig ignores them, so they would be silent no-ops",
        )
    return Check("config.drift", OK, f"{path}: {summary}; no unknown keys")


def _probe_provider_models(
    name: str, base_url: str, api_key: str, timeout: float = 8.0
) -> tuple[bool, str]:
    """GET <base_url>/models with the provider key (no token usage; never logs the key)."""
    import httpx

    url = base_url.rstrip("/") + "/models"
    try:
        resp = httpx.get(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            follow_redirects=True,
        )
    except Exception as exc:
        return False, f"{name}: {type(exc).__name__}"
    if resp.status_code == 200:
        return True, f"{name}: ok"
    if resp.status_code in (401, 403):
        return False, f"{name}: auth rejected ({resp.status_code})"
    return False, f"{name}: HTTP {resp.status_code}"


def check_live_providers() -> Check:
    """Bounded /models probes for every configured openai-mode provider with a key."""
    from ..core import providers as P

    try:
        registry = P.load_registry()
    except Exception as exc:
        return Check("providers.live", WARN, f"provider registry failed: {exc}")
    ok: list[str] = []
    failed: list[str] = []
    skipped: list[str] = []
    for name, spec in sorted(registry.items()):
        if not spec.api_key:
            continue
        if spec.api_mode != "openai" or not spec.base_url:
            skipped.append(name)
            continue
        good, detail = _probe_provider_models(name, spec.base_url, spec.api_key)
        (ok if good else failed).append(detail)
    bits = [f"{len(ok)} ok"]
    if failed:
        bits.append(f"{len(failed)} failed: {', '.join(failed)}")
    if skipped:
        bits.append(f"skipped: {', '.join(skipped)}")
    detail = "; ".join(bits)
    if failed:
        return Check(
            "providers.live",
            WARN,
            detail,
            "check the provider key/base URL; only /models was queried (no paid completion)",
        )
    return Check("providers.live", OK, detail)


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


def check_web_surface() -> Check:
    """Web chat UI + serve API modules import cleanly; report token posture (read-only)."""
    import importlib

    failures: list[str] = []
    for mod in ("agent3.channels.web", "agent3.channels.serve"):
        try:
            importlib.import_module(mod)
        except Exception as exc:
            failures.append(f"{mod}: {type(exc).__name__}: {str(exc)[:140]}")
    if failures:
        return Check(
            "web.surface",
            FAIL,
            "; ".join(failures),
            "fix the channels import error (web chat UI / OpenAI-compatible API)",
        )
    web_token = bool(C.env("AGENT3_WEB_TOKEN", "").strip())
    serve_token = bool(C.env("AGENT3_SERVE_TOKEN", "").strip())
    return Check(
        "web.surface",
        OK,
        "channels/web.py + channels/serve.py importable; "
        f"web token={'set' if web_token else 'unset (loopback only)'}, "
        f"serve token={'set' if serve_token else 'unset (loopback only)'}",
    )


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
    bad_compat = [e for e in enabled if e.get("valid") and e.get("compat_errors")]
    bad_disabled = [e for e in installed if e["enabled"] is False and not e["valid"]]
    if bad_enabled:
        names = ", ".join(f"{e['name']} ({'; '.join(e['errors'])[:120]})" for e in bad_enabled)
        return Check(
            "plugins",
            FAIL,
            f"{builtin} builtin; {len(installed)} installed; enabled invalid: {names}",
            hint="fix manifest / run `agent3 plugins update <name>` or `plugins rehash <name>`",
        )
    if bad_compat:
        names = ", ".join(
            f"{e['name']} ({'; '.join(e.get('compat_errors') or [])[:120]})" for e in bad_compat
        )
        return Check(
            "plugins",
            FAIL,
            f"{builtin} builtin; {len(installed)} installed; enabled incompatible: {names}",
            hint="upgrade the plugin or core, or disable it (`agent3 plugins disable <name>`)",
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


def check_plugins_disabled_by_update() -> Check:
    """Plugins an update turned off because they no longer fit this core."""
    from ..core import plugin_store as PS

    try:
        entries = PS.evicted_entries()
        PS.read_evictions()
    except ValueError as exc:
        return Check("plugins.disabled_by_update", FAIL, f"ledger unreadable: {exc}")
    if not entries:
        return Check("plugins.disabled_by_update", OK, "no plugins disabled by update")
    bits = ", ".join(
        f"{e['name']} ({str(e.get('reason') or 'incompatible')[:100]})" for e in entries[:8]
    )
    if len(entries) > 8:
        bits += f", ... (+{len(entries) - 8})"
    return Check(
        "plugins.disabled_by_update",
        WARN,
        f"{len(entries)} disabled by update: {bits}",
        "upgrade the plugin/core, then run `agent3 plugins retry-evicted` (or enable manually)",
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
    output_dir: Path | None = None,
    *,
    live: bool = False,
    self_dir: Path | None = None,
    config_path: Path | None = None,
) -> list[Check]:
    out = Path(output_dir) if output_dir else C.REPO_ROOT / "gateway_runs"
    checks = [
        check_python_env(),
        check_required_packages(),
        check_security_advisories(),
        check_version(),
        check_config_file(config_path),
        check_config_drift(config_path),
        check_tls_ca(),
        check_external_tools(),
        check_tools_availability(),
        check_terminal_backend(self_dir),
        check_mcp_security(),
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
        check_plugins_disabled_by_update(),
        check_plugins_shadowed(self_dir),
        check_web_surface(),
        check_skills_hub(),
        check_checkpoint_store(out),
        check_gateway_supervision(),
        check_profiles(),
        check_skill_audit(),
    ]
    if live:
        checks += [
            check_live_llm(),
            check_live_fallback(),
            check_live_memory(),
            check_live_providers(),
        ]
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
    parser.add_argument(
        "--ack", metavar="ID", default="", help="acknowledge a security advisory id"
    )
    args = parser.parse_args(argv)
    if args.ack:
        from ..core import security_advisories as SA

        known = {a.id for a in SA.ADVISORIES}
        if args.ack not in known:
            print(
                f"Unknown advisory ID: {args.ack!r}. Known: {', '.join(sorted(known)) or '(none)'}",
                file=sys.stderr,
            )
            return 2
        if not SA.ack_advisory(args.ack):
            print(f"Could not save acknowledgement for {args.ack}", file=sys.stderr)
            return 1
        print(f"✓ Acknowledged advisory {args.ack}")
        return 0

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

    checks = run_checks(output_dir, live=args.live, self_dir=args.self_dir, config_path=config_path)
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
