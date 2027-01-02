"""Turn engine — runs one agent³ turn for a session.

Extracted from the IM gateway so the same logic (build/reload the agent from its
harness, invoke it, persist history + transcript + counters, emit observability
events) is independent of the transport (QQ / A2A / cron / CLI).

Per-session state lives here; the gateway owns the chat-protocol bits (approval
replies, media parts, cron loop).
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from langchain_core.callbacks import BaseCallbackHandler

from ..infra import checkpoint, ledger, obs, store, trace
from ..infra.config import (
    DEFAULT_SELF_DIR,
    REPO_ROOT,
    agent3_home,
    bundled_opt_out,
    bundled_skills_dir,
    coerce_config,
    configured_disabled_skills,
    external_skills_dirs,
    fallback_model_spec,
    is_project_root_trusted,
    project_skills_discovery,
    skill_create_dir,
    skill_template_vars,
    user_skills_dir,
    validate_security_mode,
    venv_bin,
)
from . import compaction, skill_guard
from . import errors as error_triage
from . import self_review as self_review_mod
from .budget import WRAPUP_NUDGE, recursion_limit
from .llm import cache_read_of, cost_cny, default_model, make_chat_model, provider_for_model
from .substrate import (
    CHAT_BASE_PROMPT,
    WORKSPACE_IGNORE_PATTERNS,
    DeepAgentsSubstrate,
    _usage_from_messages,
    fingerprint_tree,
)

log = logging.getLogger("agent3.gateway")

#: built-in skills still seeded when the profile opted out of bundled seeding
ESSENTIAL_SKILLS: frozenset[str] = frozenset({"self-modify"})


class _TokenStreamHandler(BaseCallbackHandler):
    """LangChain callback that forwards main-model answer tokens to ``on_delta``.

    Only tokens from the first (main) graph namespace are forwarded; delegate
    subagents inherit callbacks but get their own checkpoint namespace and are
    skipped. Tool-call chunks carry no user-visible text and are ignored.
    """

    def __init__(self, on_delta: Callable[[str], None]) -> None:
        super().__init__()
        self._on_delta = on_delta
        self._runs: set[str] = set()

    def on_chat_model_start(
        self,
        serialized: Any,
        messages: Any,
        *,
        run_id: Any = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        meta = metadata or kwargs.get("metadata") or {}
        ns = str(meta.get("langgraph_checkpoint_ns") or meta.get("checkpoint_ns") or "")
        if "|" in ns:
            return  # nested subagent graph — not the main answer stream
        self._runs.add(str(run_id))

    def on_llm_new_token(
        self, token: str, *, run_id: Any = None, chunk: Any = None, **kwargs: Any
    ) -> None:
        if str(run_id) not in self._runs:
            return
        msg = getattr(chunk, "message", None) if chunk is not None else None
        if getattr(msg, "tool_call_chunks", None) or getattr(msg, "tool_calls", None):
            return
        text = token or getattr(chunk, "text", "") or ""
        if text:
            self._on_delta(text)

    def on_llm_end(self, response: Any, *, run_id: Any = None, **kwargs: Any) -> None:
        self._runs.discard(str(run_id))


def _env_flag(name: str, *, default: bool) -> bool:
    """Read a boolean env flag (``0/false/off/no/""`` = off)."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "off", "no", "")


#: how many times a crashed turn may be resumed before we give up and only apologise
MAX_RESUME_ATTEMPTS = 2

#: transcript text written when a turn is found unfinished at boot (crash recovery)
INTERRUPTED_TURN_NOTICE = (
    "⚠️ 上一回合在执行中被中断（网关重启或进程崩溃），没有产生回复。如需继续，请再发一次。"
)

#: prefix prepended to the answer when the fallback model had to answer the turn
FALLBACK_NOTICE_TEMPLATE = "🔄 主模型（{primary}）调用失败，本轮由备用模型 {fallback} 回答。\n"

#: answer recorded when the kill switch (``/stop``) aborted a running turn
ABORTED_TURN_NOTICE = (
    "⏹ 已按你的要求中止这一回合（停止开关）。已完成的部分保留在会话里；"
    "发 /pause off 或 /unpause 解除暂停后可以让我接着做。"
)


def _normalise_history(history: list[Any]) -> list[Any]:
    """History may hold plain dicts (the new user msg) + LangChain messages → all messages."""
    from langchain_core.messages import AIMessage, HumanMessage

    norm: list[Any] = []
    for m in history:
        if isinstance(m, dict):
            content = str(m.get("content") or "")
            norm.append(
                AIMessage(content=content)
                if m.get("role") == "assistant"
                else HumanMessage(content=content)
            )
        else:
            norm.append(m)
    return norm


class _TurnInputs(NamedTuple):
    """History + prompt assembled for one turn (``blocked_reply`` short-circuits it)."""

    history: list[Any]
    prompt_text: str
    prior_len: int
    blocked_reply: str | None = None


class _InvokeOutcome(NamedTuple):
    """Agent invoke result and the model that answered (``reply`` = early failure reply)."""

    result: Any
    model_used: str
    reply: str | None = None


@dataclass(slots=True)
class TurnEngineConfig:
    """Options for :class:`TurnEngine` (pass a config object or individual keywords)."""

    model: str | None = None
    memory_bank: str | None = None
    memory_autosave: bool = False
    security: str = "standard"
    output_dir: Path = Path("runs/gateway")
    workspace: Path | None = None
    harness: Path | None = None
    self_dir: Path | None = None
    skills_dir: Path | None = None
    allow_paths: list[Path] | None = None
    substrate_factory: Callable[[str], Any] | None = None
    extra_tools_factory: Callable[[str], list[Any] | None] | None = None
    fallback_model: str | None = None
    fallback_substrate_factory: Callable[[str], Any] | None = None
    self_review: bool | None = None


class TurnEngine:
    """One turn = one deepagents invoke + persistence, serialised per session."""

    def __init__(self, *, config: TurnEngineConfig | None = None, **overrides: Any) -> None:
        cfg = coerce_config(TurnEngineConfig, config, overrides, "TurnEngine")
        self.model = cfg.model or default_model()
        self.memory_bank = cfg.memory_bank
        self.memory_autosave = cfg.memory_autosave
        self.security = validate_security_mode(cfg.security)
        self.self_review = (
            self_review_mod.enabled() if cfg.self_review is None else bool(cfg.self_review)
        )
        self.output_dir = Path(cfg.output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.fixed_workspace = Path(cfg.workspace) if cfg.workspace else None
        self.harness = Path(cfg.harness) if cfg.harness else None
        self_dir = cfg.self_dir
        if self_dir is None and DEFAULT_SELF_DIR.is_dir():
            self_dir = DEFAULT_SELF_DIR
        self.self_dir = Path(self_dir) if self_dir else None
        self.bundled_skills_dir = bundled_skills_dir(self.harness or self.self_dir)
        self.skills_dir = Path(cfg.skills_dir) if cfg.skills_dir else None
        allow_paths = cfg.allow_paths
        if allow_paths is None:
            bin_dir = venv_bin()
            allow_paths = [REPO_ROOT, *([bin_dir] if bin_dir.is_dir() else [])]
        self.allow_paths = list(allow_paths)
        self._substrate_factory = cfg.substrate_factory
        self._extra_tools_factory = cfg.extra_tools_factory
        # reliability: a fallback model (env AGENT3_FALLBACK_MODEL or the shared Hermes
        # config's ``fallback_model`` block — its own provider/credentials included) is
        # tried once when an invoke fails outright; failures never crash the caller.
        fallback_model = cfg.fallback_model
        spec = {} if fallback_model else (fallback_model_spec() or {})
        self.fallback_model = (fallback_model or spec.get("model") or "").strip() or None
        self.fallback_base_url = str(spec.get("base_url") or "").strip()
        self.fallback_api_key = str(spec.get("api_key") or "").strip()
        self._fallback_substrate_factory = cfg.fallback_substrate_factory
        # langgraph tick safety net (AGENT3_RECURSION_LIMIT); the real cap is the per-turn
        # TurnBudget (AGENT3_MAX_TURNS model calls) enforced by the budget middleware.
        self.recursion_limit = recursion_limit()
        self._budgets: dict[str, Any] = {}
        self._guards: dict[str, Any] = {}
        self._bare_models: dict[str, Any] = {}

        self.histories: dict[str, list[Any]] = {}
        self._agents: dict[str, Any] = {}
        self._subs: dict[str, DeepAgentsSubstrate] = {}
        self._turns: dict[str, int] = {}
        self._usage: dict[str, dict[str, int]] = {}
        # tokens burned by delegate_task children, reported through the substrate's
        # usage_sink and folded into the parent turn's usage in _account_usage
        self._child_usage: dict[str, dict[str, int]] = {}
        self._prompts: dict[str, str | None] = {}
        self._mem_ctx: dict[str, str | None] = {}
        self._session_models: dict[str, str] = {}  # per-session /model override
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        # live turn feedback (IM heartbeats + mid-run steering).  These objects are shared
        # with the agent's middleware for the lifetime of the session.
        self._progress_objs: dict[str, Any] = {}
        self._steering_objs: dict[str, Any] = {}
        self._active_turns: set[str] = set()
        self._live_guard = threading.Lock()
        self._queues: dict[str, list[str]] = {}
        self._retry_drafts: dict[str, str] = {}
        # background self-improvement review (out-of-band notice delivery): the review runs
        # in a daemon thread and its notice leaves through the registered sinks, or waits
        # in _pending_notices for take_notices(key) when no sink is attached.
        self._notice_sinks: list[Callable[[str, str], None]] = []
        self._pending_notices: dict[str, list[str]] = {}
        self._review_threads: list[threading.Thread] = []
        # cross-process resume: graph state is mirrored to <session>/graph_state.pkl
        # (AGENT3_TURN_CHECKPOINT=0 turns it off); ``_turn_threads`` is the langgraph
        # thread_id of the turn currently running for a session
        self.checkpoint_enabled = _env_flag("AGENT3_TURN_CHECKPOINT", default=True)
        self._turn_threads: dict[str, str] = {}
        # answer-token streaming (AGENT3_STREAM); gateway attaches a per-turn sink
        self._streaming = _env_flag("AGENT3_STREAM", default=False)
        self._delta_callbacks: dict[str, Callable[[str], None]] = {}

    # -- out-of-band notices (background self-review) ---------------------------
    def add_notice_sink(self, sink: Callable[[str, str], None]) -> None:
        """Register ``sink(key, text)`` for notices produced outside a reply's text."""
        if sink not in self._notice_sinks:
            self._notice_sinks.append(sink)

    def take_notices(self, key: str) -> list[str]:
        """Pop the notices queued for ``key`` (used when no sink could deliver them)."""
        with self._live_guard:
            return self._pending_notices.pop(key, [])

    def wait_for_reviews(self, timeout: float = 30.0) -> None:
        """Join in-flight background reviews (tests + shutdown)."""
        for thread in list(self._review_threads):
            thread.join(timeout)

    def _dispatch_notice(self, key: str, text: str) -> None:
        sinks = list(self._notice_sinks)
        if not sinks:
            with self._live_guard:
                self._pending_notices.setdefault(key, []).append(text)
            return
        for sink in sinks:
            try:
                sink(key, text)
            except Exception:
                log.exception("notice sink failed session=%s", key)

    def _usage_bucket(self, key: str) -> dict[str, int]:
        """Per-session token ledger row (prompt / completion / cache-read)."""
        bucket = self._usage.setdefault(
            key, {"prompt_tokens": 0, "completion_tokens": 0, "cache_read_tokens": 0}
        )
        bucket.setdefault("cache_read_tokens", 0)
        return bucket

    def _add_usage(
        self, key: str, prompt_tokens: int, completion_tokens: int, cache_read_tokens: int = 0
    ) -> None:
        with self._live_guard:
            total = self._usage_bucket(key)
            total["prompt_tokens"] += int(prompt_tokens or 0)
            total["completion_tokens"] += int(completion_tokens or 0)
            total["cache_read_tokens"] += int(cache_read_tokens or 0)
            total["total_tokens"] = total["prompt_tokens"] + total["completion_tokens"]

    # -- paths & per-session state ---------------------------------------------
    def _user_skills_root(self) -> Path:
        """Skill library seeded into each workspace (profile override or global)."""
        return self.skills_dir if self.skills_dir is not None else user_skills_dir()

    def session_dir(self, key: str) -> Path:
        digest = hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()[:12]
        return self.output_dir / "sessions" / digest

    @staticmethod
    def _digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    @staticmethod
    def _seed_file(ws: Path) -> Path:
        return ws / ".agent3" / "seed.json"

    def _read_seed(self, ws: Path) -> dict[str, str]:
        path = self._seed_file(ws)
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        files = data.get("files") if isinstance(data, dict) else None
        return {str(k): str(v) for k, v in files.items()} if isinstance(files, dict) else {}

    def _write_seed(self, ws: Path, files: dict[str, str]) -> None:
        path = self._seed_file(ws)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"files": files}, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    #: seed sentinel for a file the agent (or user) changed: never overwritten upstream
    _SEED_EDITED = "<edited>"

    def _sync_tree(
        self,
        ws: Path,
        source: Path,
        *,
        fresh: bool,
        prefix: str = "",
        session_id: str | None = None,
    ) -> None:
        """Seed ``ws`` from ``source`` and follow upstream edits to files the agent left alone.

        ``.agent3/seed.json`` records the hash of every file last written from ``source``.  A
        file that still matches its seed is unmodified and is upgraded when ``self/`` changes;
        a file whose hash moved was edited in the session workspace and is never touched again.
        Legacy workspaces (no seed file) are adopted once with the old copy kept under
        ``.agent3/seed_backup/``.  With ``prefix="skills"`` the source is the bundled-skills
        root (Hermes-style repo ``skills/``) and its entries are seeded under ``ws/skills``.
        """
        import shutil

        from . import skills as skills_mod

        seed = {} if fresh else self._read_seed(ws)
        legacy = (not fresh) and not self._seed_file(ws).is_file()
        disabled_builtins = configured_disabled_skills()
        opted_out = bundled_opt_out()
        for src in sorted(source.rglob("*")):
            if src.is_symlink() or not src.is_file():
                continue
            rel = src.relative_to(source)
            if not rel.parts:
                continue
            if not prefix:
                if rel.parts[0] == ".agent3":
                    continue
                if (
                    rel.parts[0] == "skills"
                    and len(rel.parts) >= 2
                    and rel.parts[1] in disabled_builtins
                ):
                    continue
                if (
                    opted_out
                    and rel.parts[0] == "skills"
                    and len(rel.parts) >= 2
                    and rel.parts[1] not in ESSENTIAL_SKILLS
                ):
                    continue
                key = rel.as_posix()
                dst = ws / rel
            else:
                if rel.parts[0] in disabled_builtins:
                    continue
                if opted_out and rel.parts[0] not in ESSENTIAL_SKILLS:
                    continue
                key = f"{prefix}/{rel.as_posix()}"
                dst = ws / prefix / rel
            upstream, payload = skills_mod._overlay_payload(
                src,
                dst.parent,
                template_vars=skill_template_vars(),
                session_id=session_id,
            )
            if fresh or not dst.exists():
                skills_mod._write_overlay_payload(src, dst, payload)
                seed[key] = upstream
                continue
            if seed.get(key) == self._SEED_EDITED:
                continue
            current = self._digest(dst)
            if current == upstream:
                seed[key] = upstream
            elif seed.get(key) == current:
                skills_mod._write_overlay_payload(src, dst, payload)
                seed[key] = upstream
            elif legacy:
                backup = ws / ".agent3" / "seed_backup" / rel
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, backup)
                skills_mod._write_overlay_payload(src, dst, payload)
                seed[key] = upstream
            else:
                seed[key] = self._SEED_EDITED
        self._write_seed(ws, seed)

    @staticmethod
    def _overlay_skills(
        ws: Path, source: Path, *, overwrite: bool, session_id: str | None = None
    ) -> None:
        """Overlay the user skill library (``~/.agent3/skills``) into ``ws/skills``.

        Upgrade-safe per file: pristine copies follow library updates, agent edits are
        preserved, and files already present from the builtin harness are never clobbered.
        """
        if not source.is_dir():
            return
        if not overwrite:
            from . import skills as skills_mod

            skills_mod.sync_skill_overlay(
                ws / "skills",
                source,
                ws / ".agent3" / "user_skills_seed.json",
                template_vars=skill_template_vars(),
                session_id=session_id,
            )
            return
        import shutil

        for src in source.rglob("*"):
            if src.is_symlink() or not src.is_file():
                continue
            rel = src.relative_to(source)
            dst = ws / "skills" / rel
            if dst.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    def workspace_for(self, key: str) -> Path:
        """Return the session workspace, seeded from self/harness and following upstream edits."""
        if self.fixed_workspace is not None:
            ws = self.fixed_workspace
        else:
            ws = self.session_dir(key) / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        fresh = not (ws / "systemprompt.md").exists()
        if fresh:
            if self.harness is not None:
                self._sync_tree(ws, self.harness, fresh=True, session_id=key)
            elif self.self_dir is not None:
                self._sync_tree(ws, self.self_dir, fresh=True, session_id=key)
            else:
                (ws / "systemprompt.md").write_text(CHAT_BASE_PROMPT, encoding="utf-8")
        elif self.self_dir is not None:
            self._sync_tree(ws, self.self_dir, fresh=False, session_id=key)
        embedded_skills = (self.harness or self.self_dir) is not None and (
            (self.harness or self.self_dir) / "skills"
        ).is_dir()
        if not embedded_skills and self.bundled_skills_dir.is_dir():
            self._sync_tree(
                ws, self.bundled_skills_dir, fresh=fresh, prefix="skills", session_id=key
            )
        # user-installed skills: add missing files on every access (new skills become visible on
        # the next turn; agent edits and built-in copies are never overwritten)
        self._overlay_skills(ws, self._user_skills_root(), overwrite=False, session_id=key)
        self._overlay_create_skills(ws, session_id=key)
        self._overlay_project_skills(ws)
        self._overlay_external_skills(ws, session_id=key)
        return ws

    @staticmethod
    def _tree_matches(left: Path, right: Path) -> bool:
        from . import skills as skills_mod

        return skills_mod._skill_tree_digests(left) == skills_mod._skill_tree_digests(right)

    @staticmethod
    def _archive_workspace_skill(ws: Path, name: str) -> None:
        import shutil

        dst = ws / "skills" / name
        if not dst.exists():
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = ws / ".agent3" / "seed_backup" / f"{name}-replaced-{stamp}"
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dst), str(backup))

    @staticmethod
    def _copy_skill_tree(src: Path, dst: Path) -> None:
        import shutil

        if dst.exists():
            shutil.rmtree(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst)

    def _overlay_project_skills(self, ws: Path) -> None:
        """Trusted project-local skills (highest tier below session-local edits)."""
        import shutil

        from . import skills as skills_mod

        if not project_skills_discovery():
            return
        root = skills_mod.find_project_root(ws)
        if root is None or not is_project_root_trusted(root):
            return
        dirs = skills_mod.candidate_project_skill_dirs(root)
        if not dirs:
            return
        ws_skills = ws / "skills"
        seed_path = ws / ".agent3" / "project_skills_seed.json"
        seed = skills_mod._load_overlay_seed(seed_path)
        cache_dir = agent3_home() / "cache" / "project_skill_scans"
        user_root = self._user_skills_root()
        self_skills: Path | None = self.bundled_skills_dir
        disabled = configured_disabled_skills() | skills_mod.read_disabled(user_root)
        user_by_name = {info.name: info.root for info in skills_mod.iter_skills(user_root)}
        create_dir = skill_create_dir()
        create_by_name = (
            {info.name: info.root for info in skills_mod.iter_skills(create_dir)}
            if create_dir is not None
            else {}
        )
        external_by_name: dict[str, Path] = {}
        for ext in external_skills_dirs():
            for info in skills_mod.iter_skills(ext):
                external_by_name.setdefault(info.name, info.root)

        def record_seed(name: str, src: Path) -> None:
            prefix = f"skills/{name}/"
            for key in [k for k in seed if k.startswith(prefix)]:
                seed.pop(key, None)
            for rel in sorted(src.rglob("*")):
                if rel.is_symlink() or not rel.is_file():
                    continue
                sub = rel.relative_to(src)
                if any(part in skills_mod.SKIP_PARTS or part.startswith(".") for part in sub.parts):
                    continue
                seed[f"{prefix}{sub.as_posix()}"] = self._digest(rel)

        for project_dir in dirs:
            for info in skills_mod.iter_skills(project_dir):
                scan = skill_guard.scan_skill_cached(info.root, cache_dir)
                if scan.get("verdict") == "dangerous":
                    log.warning(
                        "project skill quarantined (dangerous): %s — %s",
                        info.root,
                        scan.get("findings"),
                    )
                    continue
                target = ws_skills / info.name
                prefix = f"skills/{info.name}/"
                lower_sources: list[Path] = []
                if self_skills is not None and (self_skills / info.name).is_dir():
                    lower_sources.append(self_skills / info.name)
                if info.name in user_by_name:
                    lower_sources.append(user_by_name[info.name])
                if info.name in create_by_name:
                    lower_sources.append(create_by_name[info.name])
                if info.name in external_by_name:
                    lower_sources.append(external_by_name[info.name])
                if info.name in disabled:
                    if target.exists():
                        target_digests = skills_mod._skill_tree_digests(target)
                        project_keys = [k for k in seed if k.startswith(prefix)]
                        pristine_project = (
                            project_keys
                            and target_digests
                            and all(
                                seed.get(f"{prefix}{rel}") == digest
                                for rel, digest in target_digests.items()
                            )
                        )
                        if pristine_project or any(
                            self._tree_matches(target, src) for src in lower_sources
                        ):
                            shutil.rmtree(target)
                            for key in [k for k in seed if k.startswith(prefix)]:
                                seed.pop(key, None)
                    continue
                if target.exists():
                    if self._tree_matches(target, info.root):
                        record_seed(info.name, info.root)
                        continue
                    project_keys = [k for k in seed if k.startswith(prefix)]
                    target_digests = skills_mod._skill_tree_digests(target)
                    if (
                        project_keys
                        and target_digests
                        and all(
                            seed.get(f"{prefix}{rel}") == digest
                            for rel, digest in target_digests.items()
                        )
                    ):
                        # pristine project copy follows upstream project edits
                        self._copy_skill_tree(info.root, target)
                        record_seed(info.name, info.root)
                        continue
                    if any(self._tree_matches(target, src) for src in lower_sources):
                        self._archive_workspace_skill(ws, info.name)
                        self._copy_skill_tree(info.root, target)
                        record_seed(info.name, info.root)
                    # else: agent-edited / workspace-authored copy wins over project tier
                    continue
                existing = next(
                    (s for s in skills_mod.iter_skills(ws_skills) if s.name == info.name), None
                )
                if existing is not None:
                    # same name at another path (user/external copy) keeps precedence below
                    # workspace edits; only replace if it is a pristine lower-tier copy.
                    if any(self._tree_matches(existing.root, src) for src in lower_sources):
                        shutil.rmtree(existing.root)
                        self._copy_skill_tree(info.root, target)
                        record_seed(info.name, info.root)
                    continue
                self._copy_skill_tree(info.root, target)
                record_seed(info.name, info.root)
        skills_mod._save_overlay_seed(seed_path, seed)

    def _overlay_create_skills(self, ws: Path, *, session_id: str | None = None) -> None:
        """Configured ``skills.create_dir`` (between user library and external roots)."""
        from . import skills as skills_mod

        directory = skill_create_dir()
        if directory is None or not directory.is_dir():
            return
        disabled = configured_disabled_skills() | skills_mod.read_disabled(self._user_skills_root())
        skills_mod.sync_skill_overlay(
            ws / "skills",
            directory,
            ws / ".agent3" / "create_skills_seed.json",
            disabled=disabled,
            template_vars=skill_template_vars(),
            session_id=session_id,
        )

    def _overlay_external_skills(self, ws: Path, *, session_id: str | None = None) -> None:
        """Read-only external skill roots (lowest precedence: missing files only)."""
        from . import skills as skills_mod

        disabled = configured_disabled_skills() | skills_mod.read_disabled(self._user_skills_root())
        for index, directory in enumerate(external_skills_dirs()):
            if not directory.is_dir():
                continue
            seed_path = ws / ".agent3" / f"external_skills_seed_{index}.json"
            skills_mod.sync_skill_overlay(
                ws / "skills",
                directory,
                seed_path,
                disabled=disabled,
                template_vars=skill_template_vars(),
                session_id=session_id,
            )

    def lock_for(self, key: str) -> threading.Lock:
        """Per-session mutex: concurrent messages in one session run one at a time."""
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = self._locks[key] = threading.Lock()
            return lock

    # -- live turn feedback ------------------------------------------------------
    def progress_for(self, key: str) -> Any:
        """The session's :class:`agent3.core.progress.TurnProgress` (created once)."""
        with self._live_guard:
            obj = self._progress_objs.get(key)
            if obj is None:
                from .progress import TurnProgress

                obj = self._progress_objs[key] = TurnProgress()
            return obj

    def steering_for(self, key: str) -> Any:
        """The session's :class:`agent3.core.steering.SteeringQueue` (created once)."""
        with self._live_guard:
            obj = self._steering_objs.get(key)
            if obj is None:
                from .steering import SteeringQueue

                obj = self._steering_objs[key] = SteeringQueue()
            return obj

    def any_active(self) -> bool:
        """Whether any session currently has a turn in flight."""
        with self._live_guard:
            return bool(self._active_turns)

    def active_sessions(self) -> list[str]:
        """Session keys that currently have a turn in flight."""
        with self._live_guard:
            return sorted(self._active_turns)

    def is_active(self, key: str) -> bool:
        """True while a turn for ``key`` is in flight (lock held / invoke running)."""
        with self._live_guard:
            return key in self._active_turns

    def steer(self, key: str, text: str) -> bool:
        """Queue ``text`` as a mid-run correction if a turn is active. False when idle."""
        with self._live_guard:
            active = key in self._active_turns
        if not active:
            return False
        cleaned = str(text or "").strip()
        if not cleaned:
            return False
        self.steering_for(key).push(cleaned)
        log.info("steering queued session=%s chars=%d", key, len(cleaned))
        return True

    def abort(self, key: str | None = None, reason: str = "") -> int:
        """Stop the active turn for ``key`` (or every active turn) at its next boundary.

        Cooperative: the progress middleware raises :class:`TurnAborted` at the next
        model or tool call, so a turn blocked inside one long tool waits for that call
        to return.  Returns the number of turns that were asked to stop.
        """
        with self._live_guard:
            keys = (
                list(self._active_turns)
                if key is None
                else ([key] if key in self._active_turns else [])
            )
        for k in keys:
            self.progress_for(k).request_abort(reason)
        if keys:
            log.warning("abort requested sessions=%s reason=%s", ",".join(keys), reason or "-")
        return len(keys)

    def progress_snapshot(self, key: str) -> dict[str, Any]:
        """Current activity snapshot for the session's running turn ({} if none)."""
        with self._live_guard:
            obj = self._progress_objs.get(key)
        return obj.snapshot() if obj is not None else {}

    def take_progress_warning(self, key: str) -> dict[str, Any] | None:
        """Snapshot once per turn when the turn has been idle past the warning threshold.

        Notify-only (Hermes' ``agent.gateway_timeout_warning``): the turn keeps running.
        """
        with self._live_guard:
            obj = self._progress_objs.get(key)
        if obj is None or not obj.warning_due():
            return None
        return obj.snapshot()

    def load_history(self, key: str) -> list[Any]:
        return store.load_history(self.session_dir(key))

    def _mirror_hindsight_turn(
        self, session_dir: Path, turn: int, user: str, assistant: str
    ) -> None:
        """Queue the turn for the Hindsight session mirror (background, never blocks the reply).

        A warm append costs ~1s and the embedded daemon cold-start ~22s, so the write runs on
        the FIFO mirror worker; the JSONL transcript was already written synchronously and
        stays the fallback.  ``session_mirror`` events make the outcome observable.
        """
        if not self.memory_bank:
            return
        from ..infra import config

        if str(config.env("AGENT3_HINDSIGHT_SESSIONS", "1")).lower() in {"0", "false", "off"}:
            return
        obs_dir = obs.current_session_dir()

        def _done(ok: bool) -> None:
            token = obs.set_session_dir(obs_dir)
            try:
                obs.record(
                    "session_mirror",
                    session=session_dir.name,
                    turn=turn,
                    ok=ok,
                    **({} if ok else {"error": "hindsight append failed"}),
                )
            finally:
                obs.reset(token)

        try:
            from ..infra import hindsight_sessions

            hindsight_sessions.submit_turn(
                session_dir,
                turn,
                user,
                assistant,
                bank_id=self.memory_bank,
                on_done=_done,
            )
        except Exception:
            log.warning(
                "Hindsight session mirror failed session=%s", session_dir.name, exc_info=True
            )

    def substrate_for(self, key: str) -> Any:
        if self._substrate_factory is not None:
            return self._substrate_factory(key)
        sub = self._subs.get(key)
        if sub is None:
            sub = DeepAgentsSubstrate(
                model=make_chat_model(
                    self.model_for(key),
                    extra_body=self._provider_extra_body(key),
                    streaming=self._streaming,
                ),
                model_name=self.model_for(key),
                memory_bank=self.memory_bank,
                memory_autosave=self.memory_autosave,
                security=self.security,
                allow_paths=self.allow_paths,
                progress=self.progress_for(key),
                steering=self.steering_for(key),
                usage_sink=lambda usage: self._add_child_usage(key, usage),
                checkpoint_path=self.checkpoint_path_for(key),
            )
            self._subs[key] = sub
        return sub

    def checkpoint_path_for(self, key: str) -> Path | None:
        """Graph-state file for this session (None when turn checkpoints are off)."""
        if not self.checkpoint_enabled:
            return None
        return checkpoint.state_path(self.session_dir(key))

    def _graph_config(self, key: str, *, suffix: str = "") -> dict[str, Any]:
        """Invoke config: recursion limit + the turn's langgraph thread_id (if any)."""
        cfg: dict[str, Any] = {"recursion_limit": self.recursion_limit}
        thread = self._turn_threads.get(key)
        if self.checkpoint_enabled and thread:
            cfg["configurable"] = {"thread_id": thread + suffix}
        return cfg

    def _invoke_kwargs(self, agent: Any) -> dict[str, Any]:
        """Invoke kwargs that make every completed super-step durable before the next one.

        langgraph's default ``durability="async"`` hands checkpoint writes to a background
        thread: a hard kill (SIGKILL / power loss) loses the last super-steps, so the resumed
        turn re-runs tools whose side effects already happened.  ``sync`` waits for the
        checkpoint future after each tick, which is what a crash-safe resume needs.
        """
        if getattr(agent, "checkpointer", None) is None:
            return {}
        return {"durability": "sync"}

    def _discard_turn_checkpoint(self, key: str) -> None:
        """Drop the in-flight graph state once the turn reached a final state."""
        sub = self._subs.get(key)
        saver = getattr(sub, "checkpointer", None)
        if saver is not None and hasattr(saver, "discard"):
            try:
                saver.discard()
            except Exception:
                log.exception("checkpoint discard failed session=%s", key)

    def _add_child_usage(self, key: str, usage: dict[str, int]) -> None:
        """Accumulate delegate_task child tokens for this session's running turn."""
        bucket = self._child_usage.setdefault(
            key, {"prompt_tokens": 0, "completion_tokens": 0, "cache_read_tokens": 0}
        )
        bucket["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        bucket["completion_tokens"] += int(usage.get("completion_tokens") or 0)
        bucket["cache_read_tokens"] += int(usage.get("cache_read_tokens") or 0)

    def take_child_usage(self, key: str) -> dict[str, int]:
        """Drain the delegate child tokens accumulated since the last call."""
        return self._child_usage.pop(key, {})

    def _extra_tools(self, key: str) -> list[Any] | None:
        if self._extra_tools_factory is None:
            return None
        return self._extra_tools_factory(key)

    def _primary_base_url(self, model: str) -> str:
        """Primary endpoint for ``model`` (used to judge whether a fallback can help)."""
        try:
            from . import providers

            return providers.resolve_model_spec(model).base_url
        except Exception:
            return ""

    def _primary_api_key(self, model: str) -> str:
        try:
            from . import providers

            return providers.resolve_model_spec(model).api_key
        except Exception:
            return ""

    def _fallback_agent_for(self, key: str, ws: Path, text: str) -> Any:
        """Build an agent on the fallback model (used once after an invoke failure)."""
        if self._fallback_substrate_factory is not None:
            sub = self._fallback_substrate_factory(key)
        else:
            sub = DeepAgentsSubstrate(
                model=make_chat_model(
                    self.fallback_model,
                    base_url=self.fallback_base_url,
                    api_key=self.fallback_api_key,
                    streaming=self._streaming,
                ),
                model_name=self.fallback_model or "",
                memory_bank=self.memory_bank,
                memory_autosave=self.memory_autosave,
                security=self.security,
                allow_paths=self.allow_paths,
                progress=self.progress_for(key),
                steering=self.steering_for(key),
                usage_sink=lambda usage: self._add_child_usage(key, usage),
            )
        agent = sub.build(
            ws, memory_context=self._mem_ctx.get(key), extra_tools=self._extra_tools(key)
        )
        self._budgets[key] = getattr(sub, "last_budget", None)
        self._guards[key] = getattr(sub, "last_guard", None)
        return agent

    def _reset_budget(self, key: str) -> Any | None:
        """Zero the session's per-turn counters (budget + loop guard) before one turn."""
        budget = self._budgets.get(key)
        if budget is not None:
            budget.reset()
        guard = self._guards.get(key)
        if guard is not None:
            guard.reset()
        return budget

    def _bare_model(self, model_name: str | None = None) -> Any:
        """The chat model without any tool binding (used for a wrap-up call)."""
        name = model_name or self.model
        model = self._bare_models.get(name)
        if model is None:
            model = self._bare_models[name] = make_chat_model(name)
        return model

    def _bare_model_for(self, key: str) -> Any:
        """Bare model for the session's current model (keeps zero-arg monkeypatch compat)."""
        name = self.model_for(key)
        extra = self._provider_extra_body(key)
        if extra:
            cache_key = f"{name}|{json.dumps(extra, sort_keys=True)}"
            model = self._bare_models.get(cache_key)
            if model is None:
                model = self._bare_models[cache_key] = make_chat_model(name, extra_body=extra)
            return model
        if name in self._bare_models:
            return self._bare_models[name]
        if name == self.model and "" in self._bare_models:
            return self._bare_models[""]
        return self._bare_model() if name == self.model else self._bare_model(name)

    # -- persistent per-session goal (/goal) -----------------------------------------
    def _goal_path(self, key: str) -> Path:
        return self.session_dir(key) / "goal.json"

    def goal_for(self, key: str) -> dict[str, Any] | None:
        """The session's persistent goal (``goal.json``), or ``None``."""
        path = self._goal_path(key)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not str(data.get("text") or "").strip():
            return None
        return {
            "text": str(data["text"]).strip(),
            "created_at": float(data.get("created_at") or 0.0),
            "updated_at": float(data.get("updated_at") or 0.0),
            "turns": int(data.get("turns") or 0),
        }

    def set_goal(self, key: str, text: str) -> dict[str, Any]:
        """Set (or replace) the persistent goal; raises ValueError on empty/oversized text."""
        cleaned = str(text or "").strip()
        if not cleaned:
            raise ValueError("goal text is empty")
        if len(cleaned) > 2000:
            raise ValueError(f"goal text too long ({len(cleaned)} chars; max 2000)")
        now = time.time()
        prev = self.goal_for(key)
        goal = {
            "text": cleaned,
            "created_at": (prev or {}).get("created_at") or now,
            "updated_at": now,
            "turns": 0,
        }
        path = self._goal_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        store.atomic_write_json(path, goal)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        obs.record("goal_set", chars=len(cleaned))
        return goal

    def clear_goal(self, key: str) -> dict[str, Any] | None:
        path = self._goal_path(key)
        prev = self.goal_for(key)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        if prev is not None:
            obs.record("goal_cleared", chars=len(prev["text"]))
        return prev

    def note_goal_turn(self, key: str) -> dict[str, Any] | None:
        """Bump the active goal's turn counter at the start of a turn."""
        goal = self.goal_for(key)
        if goal is None:
            return None
        goal["turns"] = int(goal.get("turns") or 0) + 1
        goal["updated_at"] = time.time()
        try:
            store.atomic_write_json(self._goal_path(key), goal)
        except Exception:
            log.debug("goal counter persist failed", exc_info=True)
        return goal

    def goal_context(self, key: str) -> str | None:
        """The per-turn goal note injected into the user message (None when no goal)."""
        goal = self.note_goal_turn(key)
        if goal is None:
            return None
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(goal.get("created_at") or 0))
        return (
            f"[当前目标] {goal['text']}\n"
            f"（这是本会话的持久目标，设置于 {when}，已持续 {goal['turns']} 轮；"
            "若用户本轮另有指示以其为准；用户可用 /goal clear 清除）"
        )

    # -- per-session model override & chat commands --------------------------------
    def model_for(self, key: str) -> str:
        """The model this session uses: a /model override, else the default model."""
        return self._session_models.get(key) or self.model

    def set_model(self, key: str, name: str | None) -> str:
        """Set (or reset with ``None``/``default``) the session model; rebuilds the agent next turn."""
        cleaned = str(name or "").strip()
        if not cleaned or cleaned.lower() in ("reset", "default", "默认"):
            self._session_models.pop(key, None)
        else:
            if len(cleaned) > 120 or any(c.isspace() for c in cleaned):
                raise ValueError(f"invalid model name: {cleaned!r}")
            self._session_models[key] = cleaned
            self._agents.pop(key, None)
            self._subs.pop(key, None)
            self._prompts.pop(key, None)
            self._budgets.pop(key, None)
            self._guards.pop(key, None)
            self._mem_ctx.pop(key, None)
        return self.model_for(key)

    def session_usage(self, key: str) -> dict[str, Any]:
        """Token/cost/turn summary for ``/usage`` (in-memory, falling back to session.json)."""
        usage = dict(self._usage.get(key) or {})
        turns = self._turns.get(key)
        if not usage and turns is None:
            meta = store.load_session_meta(self.session_dir(key)) or {}
            usage = dict(meta.get("usage") or {})
            turns = meta.get("turns")
        pt = int(usage.get("prompt_tokens") or 0)
        ct = int(usage.get("completion_tokens") or 0)
        cr = int(usage.get("cache_read_tokens") or 0)
        model = self.model_for(key)
        history = self.histories.get(key)
        return {
            "session": key,
            "model": model,
            "default_model": self.model,
            "override": key in self._session_models,
            "turns": int(turns or 0),
            "messages": len(history) if history is not None else len(self.load_history(key)),
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "cache_read_tokens": cr,
            "total_tokens": pt + ct,
            "cost_cny": cost_cny(model, pt, ct, cr),
            "memory_bank": self.memory_bank,
        }

    def reset_session(self, key: str) -> dict[str, Any]:
        """``/new``: archive the conversation, clear history + turn/usage counters (workspace kept)."""
        session_dir = self.session_dir(key)
        session_dir.mkdir(parents=True, exist_ok=True)
        history = self.histories.get(key)
        if history is None:
            history = self.load_history(key)
        archived = len(history)
        if history:
            store.archive_messages(session_dir, history)
        store.rewrite_messages(session_dir, [])
        self.histories[key] = []
        self._turns[key] = 0
        self._usage[key] = {"prompt_tokens": 0, "completion_tokens": 0, "cache_read_tokens": 0}
        self.steering_for(key).clear()
        obs.record("session_reset", archived=archived)
        return {"archived": archived, "model": self.model_for(key)}

    def compact_session(self, key: str) -> dict[str, Any]:
        """``/compact``: fold the older history into a summary now (ignores the size threshold)."""
        history = self.histories.get(key)
        if history is None:
            history = self.load_history(key)
        if not history:
            return {"compacted": False, "reason": "empty"}
        try:
            compacted, info = compaction.compact_history(history, self._bare_model_for(key))
        except Exception as exc:
            log.exception("manual compaction failed session=%s", key)
            return {"compacted": False, "reason": "error", "error": f"{type(exc).__name__}: {exc}"}
        if info is None:
            return {"compacted": False, "reason": "too_short", "messages": len(history)}
        session_dir = self.session_dir(key)
        try:
            session_dir.mkdir(parents=True, exist_ok=True)
            store.archive_messages(session_dir, history)
            store.rewrite_messages(session_dir, compacted)
        except Exception:
            log.exception("compaction persistence failed session=%s", key)
        self.histories[key] = compacted
        obs.record("compact", ok=True, manual=True, **info)
        return {"compacted": True, "profile": compaction.settings().profile, **info}

    # -- chat helpers: title / context / undo / export / queue / side question -------
    @staticmethod
    def _msg_role(m: Any) -> str:
        if isinstance(m, dict):
            return str(m.get("role") or "user")
        cls = type(m).__name__.lower()
        if "human" in cls:
            return "user"
        if "ai" in cls:
            return "assistant"
        if "system" in cls:
            return "system"
        if "tool" in cls:
            return "tool"
        return "assistant"

    @staticmethod
    def _msg_text(m: Any) -> str:
        raw = m.get("content") if isinstance(m, dict) else getattr(m, "content", "")
        if isinstance(raw, list):
            parts: list[str] = []
            for item in raw:
                if isinstance(item, dict):
                    parts.append(str(item.get("text") or item.get("content") or ""))
                else:
                    parts.append(str(item))
            return "".join(parts)
        return str(raw or "")

    def _history_for(self, key: str) -> list[Any]:
        history = self.histories.get(key)
        if history is None:
            history = self.load_history(key)
        return history

    BUSY_MODES = ("steer", "queue")

    def _busy_mode_path(self, key: str) -> Path:
        return self.session_dir(key) / "busy.txt"

    def busy_mode(self, key: str) -> str:
        """How plain messages behave while a turn is running: steer (default) or queue."""
        path = self._busy_mode_path(key)
        try:
            raw = path.read_text(encoding="utf-8").strip().lower() if path.is_file() else ""
        except OSError:
            raw = ""
        return raw if raw in self.BUSY_MODES else "steer"

    def set_busy_mode(self, key: str, mode: str) -> str:
        cleaned = str(mode or "").strip().lower()
        aliases = {
            "queue": "queue",
            "排队": "queue",
            "queueing": "queue",
            "steer": "steer",
            "纠正": "steer",
            "默认": "steer",
            "default": "steer",
        }
        if cleaned not in aliases:
            raise ValueError("模式只支持 steer 或 queue")
        value = aliases[cleaned]
        path = self._busy_mode_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + "\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return value

    def _title_path(self, key: str) -> Path:
        return self.session_dir(key) / "title.txt"

    def get_title(self, key: str) -> str:
        path = self._title_path(key)
        try:
            return path.read_text(encoding="utf-8").strip() if path.is_file() else ""
        except OSError:
            return ""

    def set_title(self, key: str, title: str) -> str:
        cleaned = " ".join(str(title or "").split())
        if len(cleaned) > 80:
            raise ValueError("标题过长（最多 80 字）")
        path = self._title_path(key)
        if not cleaned or cleaned.lower() in ("clear", "reset", "清除"):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            return ""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(cleaned + "\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return cleaned

    def context_info(self, key: str) -> dict[str, Any]:
        history = self._history_for(key)
        chars = sum(len(self._msg_text(m)) for m in history)
        usage = self.session_usage(key)
        st = compaction.settings()
        return {
            "session": key,
            "model": self.model_for(key),
            "messages": len(history),
            "user_turns": sum(1 for m in history if self._msg_role(m) == "user"),
            "chars": chars,
            "threshold_chars": st.after_chars,
            "profile": st.profile,
            "last_prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "last_completion_tokens": int(usage.get("completion_tokens") or 0),
            "cache_read_tokens": int(usage.get("cache_read_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
            "cost_cny": float(usage.get("cost_cny") or 0),
            "goal": bool(self.goal_for(key)),
            "title": self.get_title(key),
        }

    def last_user_text(self, key: str) -> str | None:
        for m in reversed(self._history_for(key)):
            if self._msg_role(m) == "user":
                text = self._msg_text(m).strip()
                if text:
                    return text
        return None

    def consume_retry_text(self, key: str) -> str | None:
        """Text for ``/retry``: an undone draft first, else the last user message."""
        draft = self._retry_drafts.pop(key, None)
        if draft:
            return draft
        return self.last_user_text(key)

    def undo_last(self, key: str, n: int = 1) -> dict[str, Any]:
        history = list(self._history_for(key))
        idxs = [i for i, m in enumerate(history) if self._msg_role(m) == "user"]
        if not idxs:
            return {"undone": 0, "removed": 0, "messages": len(history), "last_user": ""}
        n = max(1, min(int(n), len(idxs)))
        cut = idxs[-n]
        removed = history[cut:]
        kept = history[:cut]
        session_dir = self.session_dir(key)
        session_dir.mkdir(parents=True, exist_ok=True)
        if removed:
            store.archive_messages(session_dir, removed)
            store.rewrite_messages(session_dir, kept)
        self.histories[key] = kept
        current_turns = self._turns.get(key)
        if current_turns is None:
            current_turns = int((store.load_session_meta(session_dir) or {}).get("turns") or 0)
        self._turns[key] = max(0, int(current_turns) - n)
        last_user = ""
        for m in reversed(removed):
            if self._msg_role(m) == "user":
                last_user = self._msg_text(m)
                break
        if last_user:
            self._retry_drafts[key] = last_user
        return {"undone": n, "removed": len(removed), "messages": len(kept), "last_user": last_user}

    def export_session(self, key: str, fmt: str = "md", name: str = "") -> Path:
        import re

        fmt = str(fmt or "md").strip().lower()
        ext = {"md": "md", "markdown": "md", "json": "json"}.get(fmt, "")
        if not ext:
            raise ValueError("格式只支持 md 或 json")
        history = self._history_for(key)
        session_dir = self.session_dir(key)
        outdir = session_dir / "exports"
        outdir.mkdir(parents=True, exist_ok=True)
        if name:
            if not re.match(r"^[A-Za-z0-9._-]{1,80}$", name):
                raise ValueError("文件名只允许字母数字 . _ -（≤80）")
            fname = name if name.endswith("." + ext) else f"{name}.{ext}"
        else:
            fname = f"session-{time.strftime('%Y%m%d-%H%M%S')}.{ext}"
        path = (outdir / fname).resolve()
        if outdir.resolve() not in path.parents:
            raise ValueError("非法导出路径")
        rows = [{"role": self._msg_role(m), "content": self._msg_text(m)} for m in history]
        if ext == "json":
            import json as _json

            payload = {
                "session": key,
                "title": self.get_title(key),
                "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "messages": rows,
            }
            store.atomic_write_text(path, _json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        else:
            lines = [f"# Session {key}", ""]
            title = self.get_title(key)
            if title:
                lines += [f"_{title}_", ""]
            for row in rows:
                lines += [f"## {row['role']}", "", row["content"], ""]
            store.atomic_write_text(path, "\n".join(lines).rstrip() + "\n")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return path

    def queue_add(self, key: str, text: str) -> int:
        cleaned = str(text or "").strip()
        if not cleaned:
            raise ValueError("排队内容为空")
        if len(cleaned) > 4000:
            raise ValueError("排队内容过长（最多 4000 字）")
        queue = self._queues.setdefault(key, [])
        if len(queue) >= 10:
            raise ValueError("排队已满（最多 10 条）")
        queue.append(cleaned)
        return len(queue)

    def queue_list(self, key: str) -> list[str]:
        return list(self._queues.get(key) or [])

    def queue_pop(self, key: str) -> str | None:
        queue = self._queues.get(key)
        if not queue:
            return None
        item = queue.pop(0)
        if not queue:
            self._queues.pop(key, None)
        return item

    def queue_clear(self, key: str) -> int:
        queue = self._queues.pop(key, None) or []
        return len(queue)

    def side_question(self, key: str, question: str) -> str:
        question = str(question or "").strip()
        if not question:
            raise ValueError("缺少问题")
        from langchain_core.messages import HumanMessage, SystemMessage

        recent: list[str] = []
        for m in self._history_for(key)[-8:]:
            text = self._msg_text(m).strip()
            if text:
                if len(text) > 1500:
                    text = text[:1500] + "…"
                recent.append(f"[{self._msg_role(m)}] {text}")
        prompt = (
            "Conversation so far:\n"
            + ("\n\n".join(recent) if recent else "(no history)")
            + "\n\nSide question (answer concisely; this exchange is NOT added to the conversation):\n"
            + question
        )
        model_name = self.model_for(key)
        response = self._bare_model_for(key).invoke(
            [
                SystemMessage(
                    content=(
                        "You answer a side question about the current conversation. "
                        "Do not call tools. Be concise and accurate."
                    )
                ),
                HumanMessage(content=prompt),
            ]
        )
        text = str(getattr(response, "content", "") or "").strip()
        usage = getattr(response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        cr = cache_read_of(usage)
        total = self._usage_bucket(key)
        total["prompt_tokens"] += pt
        total["completion_tokens"] += ct
        total["cache_read_tokens"] += cr
        total["total_tokens"] = total["prompt_tokens"] + total["completion_tokens"]
        obs.record(
            "btw",
            prompt_tokens=pt,
            completion_tokens=ct,
            cache_read_tokens=cr,
            cost_cny=cost_cny(model_name, pt, ct, cr),
        )
        return text or "(no answer)"

    def review_recent(self, key: str, instructions: str = "") -> dict[str, Any]:
        """``/review``: one independent, tool-less model pass over the recent work.

        Fresh context (no history carried from the main agent) so it can catch mistakes
        the working agent rationalised; never modifies the conversation or workspace.
        """
        from langchain_core.messages import HumanMessage, SystemMessage

        history = self._history_for(key)
        if not history:
            raise ValueError("当前没有对话可审查")
        lines: list[str] = []
        budget = 12_000
        for m in history[-24:]:
            role = self._msg_role(m)
            if role in ("tool", "system"):
                continue
            text = self._msg_text(m).strip()
            if not text:
                continue
            if len(text) > 1_500:
                text = text[:1500] + "…"
            chunk = f"[{role}] {text}"
            if sum(len(x) for x in lines) + len(chunk) > budget:
                break
            lines.append(chunk)
        transcript = "\n\n".join(lines) or "(no text turns)"
        extra = str(instructions or "").strip()
        prompt = (
            "Transcript of the work discussed (most recent last):\n\n"
            + transcript
            + (
                "\n\nReviewer instructions from the user:\n" + extra
                if extra
                else "\n\nNo extra instructions: give a general review."
            )
        )
        response = self._bare_model_for(key).invoke(
            [
                SystemMessage(
                    content=(
                        "You are an independent reviewer. You have NO prior context beyond the "
                        "transcript below. Review the work: correctness, bugs, risks, missing "
                        "tests/checks, and whether the claimed results actually follow from what "
                        "was shown. Be concrete and do not invent facts not in the transcript. "
                        "Answer in the same language as the transcript."
                    )
                ),
                HumanMessage(content=prompt),
            ]
        )
        text = str(getattr(response, "content", "") or "").strip()
        usage = getattr(response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        cr = cache_read_of(usage)
        model_name = self.model_for(key)
        cost = self._record_aux_tokens(
            key,
            model_name,
            pt,
            ct,
            "review",
            cache_read_tokens=cr,
            instructions_chars=len(extra),
        )
        return {
            "text": text or "(空回复)",
            "model": model_name,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "cache_read_tokens": cr,
            "cost_cny": cost,
        }

    def refine_now(self, key: str) -> Any:
        """Run the post-turn self-improvement review on demand (``/refine``)."""
        history = self._history_for(key)
        if not history:
            raise ValueError("当前没有对话可复盘")
        ws = self.workspace_for(key)
        outcome = self_review_mod.run_review(
            model=self._bare_model_for(key),
            workspace=ws,
            messages=history,
            extra_roots=[self._user_skills_root()],
        )
        review_model = self.model_for(key)
        review_cache = int(getattr(outcome, "cache_read_tokens", 0) or 0)
        review_cost = cost_cny(
            review_model, outcome.prompt_tokens, outcome.completion_tokens, review_cache
        )
        total = self._usage_bucket(key)
        total["prompt_tokens"] += outcome.prompt_tokens
        total["completion_tokens"] += outcome.completion_tokens
        total["cache_read_tokens"] += review_cache
        total["total_tokens"] = total["prompt_tokens"] + total["completion_tokens"]
        session_dir = self.session_dir(key)
        try:
            session_dir.mkdir(parents=True, exist_ok=True)
            with (session_dir / "self_review.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "ts": round(time.time(), 3),
                            "turn": self._turns.get(key, 0),
                            "trigger": "refine",
                            "changes": [
                                {"op": c.op, "name": c.name, "reason": c.reason}
                                for c in outcome.changes
                            ],
                            "notice": outcome.notice,
                            "error": outcome.error,
                            "prompt_tokens": outcome.prompt_tokens,
                            "completion_tokens": outcome.completion_tokens,
                            "cache_read_tokens": int(getattr(outcome, "cache_read_tokens", 0) or 0),
                            "cost_cny": review_cost,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except Exception:
            log.exception("refine log write failed session=%s", key)
        obs.record(
            "self_review",
            trigger="refine",
            changes=len(outcome.changes),
            notice=outcome.notice,
            error=outcome.error,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            cache_read_tokens=int(getattr(outcome, "cache_read_tokens", 0) or 0),
            cost_cny=review_cost,
        )
        return outcome

    def _record_aux_tokens(
        self,
        key: str,
        model_name: str,
        pt: int,
        ct: int,
        event: str,
        cache_read_tokens: int = 0,
        **fields: Any,
    ) -> float:
        cr = int(cache_read_tokens or 0)
        total = self._usage_bucket(key)
        total["prompt_tokens"] += int(pt or 0)
        total["completion_tokens"] += int(ct or 0)
        total["cache_read_tokens"] += cr
        total["total_tokens"] = total["prompt_tokens"] + total["completion_tokens"]
        cost = cost_cny(model_name, int(pt or 0), int(ct or 0), cr)
        obs.record(
            event,
            prompt_tokens=int(pt or 0),
            completion_tokens=int(ct or 0),
            cache_read_tokens=cr,
            cost_cny=cost,
            **fields,
        )
        return cost

    def learn_skill(self, key: str, description: str) -> Any:
        """Create/patch a skill from a description (``/learn``)."""
        text = str(description or "").strip()
        if not text:
            raise ValueError("缺少要学习的内容")
        ws = self.workspace_for(key)
        outcome = self_review_mod.learn_from_text(
            model=self._bare_model_for(key),
            workspace=ws,
            description=text,
            extra_roots=[self._user_skills_root()],
        )
        model_name = self.model_for(key)
        cost = self._record_aux_tokens(
            key,
            model_name,
            outcome.prompt_tokens,
            outcome.completion_tokens,
            "learn",
            cache_read_tokens=int(getattr(outcome, "cache_read_tokens", 0) or 0),
            changes=len(outcome.changes),
            error=outcome.error,
        )
        session_dir = self.session_dir(key)
        try:
            session_dir.mkdir(parents=True, exist_ok=True)
            with (session_dir / "self_review.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "ts": round(time.time(), 3),
                            "turn": self._turns.get(key, 0),
                            "trigger": "learn",
                            "changes": [
                                {"op": c.op, "name": c.name, "reason": c.reason}
                                for c in outcome.changes
                            ],
                            "notice": outcome.notice,
                            "error": outcome.error,
                            "prompt_tokens": outcome.prompt_tokens,
                            "completion_tokens": outcome.completion_tokens,
                            "cost_cny": cost,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except Exception:
            log.exception("learn log write failed session=%s", key)
        return outcome

    def plan_task(self, key: str, request: str) -> dict[str, Any]:
        """Write a markdown implementation plan without executing anything (``/plan``)."""
        request = str(request or "").strip()
        if not request:
            raise ValueError("用法：`/plan <任务描述>`")
        from langchain_core.messages import HumanMessage, SystemMessage

        recent: list[str] = []
        for m in self._history_for(key)[-6:]:
            text = self._msg_text(m).strip()
            if text:
                if len(text) > 1200:
                    text = text[:1200] + "…"
                recent.append(f"[{self._msg_role(m)}] {text}")
        prompt = (
            "Write a concise markdown implementation plan for this request, using the "
            "conversation context when relevant. Do NOT execute anything or call tools. "
            "Output only the plan markdown (goal, steps, files, verification/risks).\n\n"
            "## Conversation context\n"
            + ("\n\n".join(recent) if recent else "(none)")
            + "\n\n## Request\n"
            + request
        )
        model_name = self.model_for(key)
        started = time.time()
        response = self._bare_model_for(key).invoke(
            [
                SystemMessage(content="You write implementation plans only; no tool use."),
                HumanMessage(content=prompt),
            ]
        )
        plan = str(getattr(response, "content", "") or "").strip()
        usage = getattr(response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        cr = cache_read_of(usage)
        cost = self._record_aux_tokens(
            key,
            model_name,
            pt,
            ct,
            "plan",
            cache_read_tokens=cr,
            elapsed_s=round(time.time() - started, 2),
        )
        ws = self.workspace_for(key)
        outdir = ws / ".agent3" / "plans"
        outdir.mkdir(parents=True, exist_ok=True)
        path = outdir / f"plan-{time.strftime('%Y%m%d-%H%M%S')}.md"
        store.atomic_write_text(
            path,
            f"# Plan: {request[:120]}\n\n_Generated {time.strftime('%Y-%m-%d %H:%M:%S')}_\n\n{plan}\n",
        )
        try:
            path.chmod(0o600)
        except OSError:
            pass
        obs.record("plan_saved", session=key, chars=len(plan))
        return {
            "path": str(path),
            "plan": plan,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "cost_cny": cost,
        }

    def generate_blueprint(self, key: str, request: str) -> dict[str, Any]:
        """``/blueprint``: multi-step automation blueprint (markdown, no execution)."""
        request = str(request or "").strip()
        if not request:
            raise ValueError("用法：`/blueprint <自动化任务描述>`")
        from langchain_core.messages import HumanMessage, SystemMessage

        recent: list[str] = []
        for m in self._history_for(key)[-6:]:
            text = self._msg_text(m).strip()
            if text:
                if len(text) > 1000:
                    text = text[:1000] + "…"
                recent.append(f"[{self._msg_role(m)}] {text}")
        prompt = (
            "Write a concise markdown **automation blueprint** for the request below. "
            "Do NOT execute anything or call tools. Include: Goal, Trigger (manual/cron/event), "
            "Inputs, Steps (numbered), Tools/Skills needed, Validation/checks, Failure handling, "
            "and Risks. Output only the blueprint markdown.\n\n"
            "## Conversation context\n"
            + ("\n\n".join(recent) if recent else "(none)")
            + "\n\n## Request\n"
            + request
        )
        model_name = self.model_for(key)
        started = time.time()
        response = self._bare_model_for(key).invoke(
            [
                SystemMessage(content="You write automation blueprints only; no tool use."),
                HumanMessage(content=prompt),
            ]
        )
        text = str(getattr(response, "content", "") or "").strip()
        usage = getattr(response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        cr = cache_read_of(usage)
        cost = self._record_aux_tokens(
            key,
            model_name,
            pt,
            ct,
            "blueprint",
            cache_read_tokens=cr,
            elapsed_s=round(time.time() - started, 2),
        )
        outdir = self.workspace_for(key) / ".agent3" / "blueprints"
        outdir.mkdir(parents=True, exist_ok=True)
        path = outdir / f"blueprint-{time.strftime('%Y%m%d-%H%M%S')}.md"
        store.atomic_write_text(
            path,
            f"# Blueprint: {request[:120]}\n\n_Generated {time.strftime('%Y-%m-%d %H:%M:%S')}_\n\n{text}\n",
        )
        try:
            path.chmod(0o600)
        except OSError:
            pass
        obs.record("blueprint_saved", session=key, chars=len(text))
        return {
            "path": str(path),
            "blueprint": text,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "cost_cny": cost,
        }

    # -- /rollback: workspace checkpoints ---------------------------------------
    def _checkpoints_root(self, key: str) -> Path:
        return self.session_dir(key) / "checkpoints"

    def create_checkpoint(self, key: str, label: str = "turn") -> dict[str, Any]:
        """Snapshot the session workspace (kept: last 10 checkpoints)."""
        import shutil

        ws = self.workspace_for(key)
        root = self._checkpoints_root(key)
        root.mkdir(parents=True, exist_ok=True)
        turn = int(self._turns.get(key) or 0) + 1
        ts = time.time()
        base_id = f"{turn:04d}-{int(ts)}"
        cp_id = base_id
        seq = 1
        while (root / cp_id).exists():
            seq += 1
            cp_id = f"{base_id}-{seq}"
        dest = root / cp_id
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            ws,
            dest / "workspace",
            dirs_exist_ok=True,
            symlinks=True,
            ignore=shutil.ignore_patterns(*WORKSPACE_IGNORE_PATTERNS),
        )
        files = sum(1 for p in (dest / "workspace").rglob("*") if p.is_file())
        meta = {"id": cp_id, "turn": turn, "label": label, "ts": ts, "files": files}
        store.atomic_write_json(dest / "meta.json", meta)
        try:
            (dest / "meta.json").chmod(0o600)
        except OSError:
            pass
        # prune to newest 10 by checkpoint timestamp, not by directory name:
        # turn numbers can restart at 1 in a long-lived session, and ``0001-...``
        # sorts before older ``0158-...`` names (so the just-created checkpoint would
        # be deleted immediately).
        entries: list[tuple[float, Path]] = []
        for d in root.iterdir():
            meta_file = d / "meta.json" if d.is_dir() else None
            if meta_file is None or not meta_file.is_file():
                continue
            try:
                ts_value = float(json.loads(meta_file.read_text(encoding="utf-8")).get("ts") or 0)
            except (OSError, ValueError, TypeError):
                ts_value = d.stat().st_mtime
            entries.append((ts_value, d))
        entries.sort(key=lambda item: item[0])
        for _ts, old in entries[:-10]:
            shutil.rmtree(old, ignore_errors=True)
        obs.record("checkpoint", turn=turn, files=files, cp=cp_id)
        return meta

    def list_checkpoints(self, key: str) -> list[dict[str, Any]]:
        root = self._checkpoints_root(key)
        if not root.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for d in sorted(root.iterdir()):
            meta_path = d / "meta.json"
            if not d.is_dir() or not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            meta["id"] = d.name
            out.append(meta)
        return out

    def _find_checkpoint(self, key: str, target: str) -> dict[str, Any]:
        cps = self.list_checkpoints(key)
        raw = str(target or "").strip()
        if not raw:
            raise ValueError("用法：/rollback <检查点> [--all]")
        for cp in reversed(cps):
            if str(cp.get("id")) == raw:
                return cp
        if raw.isdigit():
            idx = int(raw) - 1
            if 0 <= idx < len(cps):
                return cps[idx]
        raise ValueError(f"没有检查点 {raw!r}（用 /rollback 查看列表）")

    def rollback_checkpoint(
        self, key: str, target: str, *, all_files: bool = False
    ) -> dict[str, Any]:
        """Restore workspace files from a checkpoint (default keeps hand-edits; --all overrides)."""
        cp = self._find_checkpoint(key, target)
        src_root = self._checkpoints_root(key) / str(cp["id"]) / "workspace"
        if not src_root.is_dir():
            raise ValueError("检查点内容缺失")
        ws = self.workspace_for(key)
        # latest snapshot is the reference for "what the workspace looked like last time"
        cps = self.list_checkpoints(key)
        latest_root = None
        if cps:
            cand = self._checkpoints_root(key) / str(cps[-1]["id"]) / "workspace"
            if cand.is_dir():
                latest_root = cand
        restored = skipped = deleted = 0
        wanted = {p.relative_to(src_root) for p in src_root.rglob("*") if p.is_file()}
        for rel in sorted(wanted):
            src = src_root / rel
            dst = ws / rel
            try:
                target_bytes = src.read_bytes()
                current = dst.read_bytes() if dst.is_file() else None
                if (
                    not all_files
                    and current is not None
                    and current != target_bytes
                    and latest_root is not None
                ):
                    latest_file = latest_root / rel
                    if latest_file.is_file() and current != latest_file.read_bytes():
                        skipped += 1  # looks hand-edited since the latest checkpoint
                        continue
                if current != target_bytes:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(target_bytes)
                    restored += 1
            except OSError:
                continue
        if all_files and ws.is_dir():
            for p in sorted(ws.rglob("*"), reverse=True):
                if p.is_file():
                    rel = p.relative_to(ws)
                    if rel not in wanted:
                        try:
                            p.unlink()
                            deleted += 1
                        except OSError:
                            pass
        obs.record(
            "rollback", cp=str(cp["id"]), restored=restored, skipped=skipped, deleted=deleted
        )
        return {"id": cp["id"], "restored": restored, "skipped": skipped, "deleted": deleted}

    # -- /moa: mixture of agents (multi-model propose + synthesize) --------------
    def moa_models(self, key: str) -> list[str]:
        """Models for /moa: ``AGENT3_MOA_MODELS`` (comma list) or current + fallback."""
        raw = str(os.environ.get("AGENT3_MOA_MODELS") or "").strip()
        names = [m.strip() for m in raw.split(",") if m.strip()] if raw else []
        if not names:
            names = [self.model_for(key)]
            if self.fallback_model and self.fallback_model not in names:
                names.append(self.fallback_model)
        out: list[str] = []
        for n in names:
            if n not in out:
                out.append(n)
        return out[:5]

    def run_moa(self, key: str, prompt: str) -> dict[str, Any]:
        """``/moa <prompt>``: run several models, then synthesize one answer."""
        text_prompt = str(prompt or "").strip()
        if not text_prompt:
            raise ValueError("用法：`/moa <提示词>`")
        models = self.moa_models(key)
        if len(models) < 2:
            raise ValueError(
                "MoA 需要至少两个模型：设置环境变量 AGENT3_MOA_MODELS=modelA,modelB（或配置不同的回退模型）"
            )
        from langchain_core.messages import HumanMessage, SystemMessage

        proposals: list[str] = []
        total_pt = 0
        total_ct = 0
        total_cost = 0.0
        per_model: list[dict[str, Any]] = []
        for name in models:
            model = self._bare_model(name)
            try:
                response = model.invoke(
                    [
                        SystemMessage(
                            content=(
                                "You are one expert in a mixture-of-agents panel. Answer the "
                                "user request directly and concisely; no tool calls."
                            )
                        ),
                        HumanMessage(content=text_prompt),
                    ]
                )
            except Exception as exc:
                obs.record("moa_proposer_error", model=name, error=f"{type(exc).__name__}: {exc}")
                per_model.append({"model": name, "ok": False, "error": type(exc).__name__})
                continue
            content = str(getattr(response, "content", "") or "").strip()
            usage = getattr(response, "usage_metadata", None) or {}
            pt = int(usage.get("input_tokens") or 0)
            ct = int(usage.get("output_tokens") or 0)
            cost = self._record_aux_tokens(
                key,
                name,
                pt,
                ct,
                "moa_proposer",
                cache_read_tokens=cache_read_of(usage),
                model=name,
            )
            total_pt += pt
            total_ct += ct
            total_cost += cost
            proposals.append(f"[{name}]\n{content}")
            per_model.append({"model": name, "ok": True, "tokens": pt + ct})
        if not proposals:
            raise ValueError("MoA 所有提议模型都失败了")
        synth_prompt = (
            "Combine the candidate answers below into one best final answer. Resolve "
            "disagreements, keep facts consistent, be concise.\n\n"
            "## User request\n"
            + text_prompt
            + "\n\n## Candidate answers\n"
            + "\n\n".join(proposals)
        )
        synth_name = self.model_for(key)
        synth_response = self._bare_model_for(key).invoke(
            [
                SystemMessage(content="You synthesize a mixture-of-agents answer; no tool calls."),
                HumanMessage(content=synth_prompt),
            ]
        )
        final = str(getattr(synth_response, "content", "") or "").strip()
        usage = getattr(synth_response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        total_cost += self._record_aux_tokens(
            key,
            synth_name,
            pt,
            ct,
            "moa_synth",
            cache_read_tokens=cache_read_of(usage),
            model=synth_name,
        )
        total_pt += pt
        total_ct += ct
        return {
            "text": final or "(empty)",
            "models": models,
            "per_model": per_model,
            "prompt_tokens": total_pt,
            "completion_tokens": total_ct,
            "cost_cny": total_cost,
        }

    # -- suggestions (/suggestions) ---------------------------------------------
    _SUGGESTION_CATALOG = (
        {
            "title": "每日早报",
            "description": "每天早上汇总进展并提醒待办",
            "schedule": "daily 09:00",
            "prompt": "总结近期进展与未完成事项，给出今天的三条优先行动。",
        },
        {
            "title": "每周复盘",
            "description": "每周五晚回顾本周工作并给出下周计划",
            "schedule": "0 18 * * 5",
            "prompt": "回顾本周完成与未完成的工作、暴露的风险，并列出下周计划。",
        },
        {
            "title": "待办巡检",
            "description": "每 4 小时巡检一次工作区看板并汇报阻塞项",
            "schedule": "every 4h",
            "prompt": "查看工作区看板与待办，汇报进行中/阻塞的任务并建议下一步。",
        },
    )

    def _suggestions_path(self, key: str) -> Path:
        return self.workspace_for(key) / ".agent3" / "suggestions.json"

    def _load_suggestions(self, key: str) -> dict[str, Any]:
        path = self._suggestions_path(key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"next_id": 1, "items": []}
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            return {"next_id": 1, "items": []}
        data.setdefault("next_id", len(data["items"]) + 1)
        return data

    def _save_suggestions(self, key: str, data: dict[str, Any]) -> None:
        path = self._suggestions_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        store.atomic_write_json(path, data)
        try:
            path.chmod(0o600)
        except OSError:
            pass

    def suggestions_list(self, key: str, *, include_resolved: bool = False) -> list[dict[str, Any]]:
        items = self._load_suggestions(key).get("items") or []
        out = [dict(it) for it in items if include_resolved or it.get("status") == "pending"]
        return out

    def seed_suggestions(self, key: str) -> list[dict[str, Any]]:
        """Seed curated starter automations (``/suggestions catalog``); returns newly added."""
        data = self._load_suggestions(key)
        items = data.setdefault("items", [])
        existing = {str(it.get("title")) for it in items}
        added: list[dict[str, Any]] = []
        nid = int(data.get("next_id") or 1)
        for spec in self._SUGGESTION_CATALOG:
            if spec["title"] in existing:
                continue
            item = {
                "id": f"s{nid}",
                "title": spec["title"],
                "description": spec["description"],
                "schedule": spec["schedule"],
                "prompt": spec["prompt"],
                "status": "pending",
                "created_at": time.time(),
            }
            nid += 1
            items.append(item)
            added.append(item)
        data["next_id"] = nid
        if added:
            self._save_suggestions(key, data)
        return added

    def resolve_suggestion(self, key: str, target: str, action: str) -> dict[str, Any] | None:
        """Accept/dismiss a pending suggestion by id (``s1``) or pending list index (1-based)."""
        data = self._load_suggestions(key)
        items = data.get("items") or []
        pending = [it for it in items if it.get("status") == "pending"]
        raw = str(target or "").strip().lower()
        match = None
        if raw.startswith("s") and raw[1:].isdigit():
            match = next((it for it in items if str(it.get("id")) == raw), None)
        elif raw.isdigit():
            idx = int(raw) - 1
            if 0 <= idx < len(pending):
                match = pending[idx]
        if match is None or match.get("status") != "pending":
            return None
        match["status"] = "accepted" if action == "accept" else "dismissed"
        match["resolved_at"] = time.time()
        self._save_suggestions(key, data)
        return match

    def clear_resolved_suggestions(self, key: str) -> int:
        data = self._load_suggestions(key)
        items = data.get("items") or []
        kept = [it for it in items if it.get("status") == "pending"]
        removed = len(items) - len(kept)
        data["items"] = kept
        if removed:
            self._save_suggestions(key, data)
        return removed

    def curator_status(self, key: str) -> dict[str, Any]:
        """``/curator status``: workspace + user-library skill inventory (read-only)."""
        from . import skills as skills_mod

        ws = self.workspace_for(key)
        roots = [("workspace", ws / "skills"), ("user", self._user_skills_root())]
        items: list[dict[str, Any]] = []
        for source, root in roots:
            if not root.is_dir():
                continue
            items.extend(
                {"name": info.name, "source": source, "description": info.description[:80]}
                for info in skills_mod.iter_skills(root)
            )
        # last self-review event (audit file), if any
        last_review = ""
        audit = self.session_dir(key) / "self_review.jsonl"
        if audit.is_file():
            try:
                lines = audit.read_text(encoding="utf-8").strip().splitlines()
                if lines:
                    doc = json.loads(lines[-1])
                    last_review = time.strftime(
                        "%m-%d %H:%M", time.localtime(float(doc.get("ts") or 0))
                    )
            except Exception:
                pass
        return {
            "skills": items,
            "count": len(items),
            "workspace_count": sum(1 for x in items if x["source"] == "workspace"),
            "user_count": sum(1 for x in items if x["source"] == "user"),
            "last_review": last_review,
        }

    def _maybe_compact(self, key: str, history: list[Any]) -> list[Any]:
        """Fold an oversized history into a summary (best effort — never fails the turn).

        Without this the whole session history is re-sent every turn: the QQ session reached
        429 messages / 672 k characters, so a 4-character question cost ~352 k prompt tokens.
        """
        if not history or not compaction.should_compact(history):
            return history
        before = compaction.history_chars(history)
        try:
            compacted, info = compaction.compact_history(history, self._bare_model_for(key))
        except Exception:
            log.exception("context compaction failed session=%s", key)
            obs.record("compact", ok=False, chars_before=before)
            return history
        if info is None:
            return history
        session_dir = self.session_dir(key)
        try:
            session_dir.mkdir(parents=True, exist_ok=True)
            store.archive_messages(session_dir, history)  # nothing is thrown away
            store.rewrite_messages(session_dir, compacted)
        except Exception:
            log.exception("compaction persistence failed session=%s", key)
        obs.record("compact", ok=True, **info)
        trace.record_span("compact", "compact", status="ok", **info)
        log.info("compacted session=%s %s", key, info)
        return compacted

    def _recover_turn(
        self, key: str, history: list[Any], exc: BaseException
    ) -> dict[str, Any] | None:
        """Hermes-style graceful wrap-up when langgraph's tick limit is hit.

        ``GraphRecursionError`` throws the partial turn away, so make one tool-less call
        asking for a summary and hand back a result shaped like ``agent.invoke``'s.
        Returns ``None`` for any other failure (the caller falls back / records it).
        """
        if type(exc).__name__ != "GraphRecursionError":
            return None
        log.warning("turn hit the langgraph recursion limit session=%s — requesting a summary", key)
        obs.record("budget_exhausted", error_type="GraphRecursionError", limit=self.recursion_limit)
        from langchain_core.messages import HumanMessage

        messages: list[Any] = [*_normalise_history(history), HumanMessage(content=WRAPUP_NUDGE)]
        response: Any = None
        try:
            recover_model = self.model_for(key)
            with trace.span("llm", recover_model, purpose="recover_wrapup") as sp:
                response = self._bare_model_for(key).invoke(messages)
                usage = getattr(response, "usage_metadata", None) or {}
                pt = int(usage.get("input_tokens") or 0)
                ct = int(usage.get("output_tokens") or 0)
                cr = cache_read_of(usage)
                sp.fields.update(
                    {
                        "prompt_tokens": pt,
                        "completion_tokens": ct,
                        "cache_read_tokens": cr,
                        "cost_cny": cost_cny(recover_model, pt, ct, cr),
                    }
                )
        except Exception:
            log.exception("wrap-up call failed session=%s", key)
            return None
        if not str(getattr(response, "content", "") or "").strip():
            return None
        return {"messages": [*messages[:-1], response]}

    def _note_breaker_failure(self, err: str) -> None:
        """Feed one failed turn to the circuit breaker (auto-pauses the gateway)."""
        try:
            from . import switch

            st = switch.note_failure(err)
            if st.paused and st.by == "breaker":
                log.warning("circuit breaker tripped: %s", st.reason)
        except Exception:
            log.exception("breaker bookkeeping failed")

    def _record_failure(
        self,
        key: str,
        ws: Path,
        text: str,
        history: list[Any],
        exc: BaseException,
        started: float,
        notice: str | None = None,
    ) -> str:
        """Persist a failed turn (user message + error notice) and return the notice."""
        from langchain_core.messages import AIMessage

        err = f"{type(exc).__name__}: {exc}"
        answer = notice or f"⚠️ 本回合失败：{err[:600]}"
        messages = [*_normalise_history(history), AIMessage(content=answer)]
        budget = self._budgets.get(key)
        turn_usage = (
            budget.usage()
            if budget is not None
            else {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cache_read_tokens": 0,
                "total_tokens": 0,
            }
        )
        self.histories[key] = messages
        self._turns[key] = self._turns.get(key, 0) + 1
        turn = self._turns[key]
        total = self._usage_bucket(key)
        total["prompt_tokens"] = total.get("prompt_tokens", 0) + turn_usage.get("prompt_tokens", 0)
        total["completion_tokens"] = total.get("completion_tokens", 0) + turn_usage.get(
            "completion_tokens", 0
        )
        total["cache_read_tokens"] = total.get("cache_read_tokens", 0) + turn_usage.get(
            "cache_read_tokens", 0
        )
        total["total_tokens"] = total["prompt_tokens"] + total["completion_tokens"]
        self._usage[key] = total
        session_dir = self.session_dir(key)
        session_dir.mkdir(parents=True, exist_ok=True)
        store.append_transcript(session_dir, turn, text, answer)
        self._mirror_hindsight_turn(session_dir, turn, text, answer)
        try:
            store.append_messages(session_dir, messages[-2:])
        except Exception:
            log.exception("messages persistence failed session=%s", key)
        fail_model = self.model_for(key)
        store.save_session_meta(
            session_dir,
            {
                "session": key,
                "model": fail_model,
                "turns": turn,
                "usage": total,
                "cost_cny": cost_cny(
                    fail_model,
                    total.get("prompt_tokens", 0),
                    total.get("completion_tokens", 0),
                    total.get("cache_read_tokens", 0),
                ),
                "security": self.security,
                "updated_at": time.time(),
            },
        )
        elapsed = round(time.time() - started, 2)
        fail_cost = cost_cny(
            fail_model,
            turn_usage.get("prompt_tokens", 0),
            turn_usage.get("completion_tokens", 0),
            turn_usage.get("cache_read_tokens", 0),
        )
        log.error("turn failed session=%s after %.2fs: %s", key, elapsed, err[:300])
        self._note_breaker_failure(err)
        obs.record(
            "turn_error",
            turn=turn,
            error_type=type(exc).__name__,
            error=err[:500],
            elapsed_s=elapsed,
            prompt_tokens=turn_usage.get("prompt_tokens", 0),
            completion_tokens=turn_usage.get("completion_tokens", 0),
            cache_read_tokens=turn_usage.get("cache_read_tokens", 0),
            cost_cny=fail_cost,
        )
        trace.record_span(
            "turn",
            fail_model,
            turn=turn,
            duration_ms=round(elapsed * 1000),
            prompt_tokens=turn_usage.get("prompt_tokens", 0),
            completion_tokens=turn_usage.get("completion_tokens", 0),
            cache_read_tokens=turn_usage.get("cache_read_tokens", 0),
            cost_cny=fail_cost,
            status="error",
            error=err[:300],
        )
        manifest = ledger.build_manifest(
            session=key,
            turn=turn,
            model=fail_model,
            provider=provider_for_model(fail_model),
            security=self.security,
            workspace=ws,
            prompt=text,
            usage=turn_usage,
            cost_cny=fail_cost,
            elapsed_s=elapsed,
            tool_calls=0,
            messages=2,
            model_calls=0,
            memory_bank=self.memory_bank,
            harness_sha=self._prompts.get(key),
            error=err,
        )
        ledger.write_manifest(session_dir, manifest)
        ledger.record(self.output_dir, manifest)
        return answer

    def _maybe_self_review(
        self, key: str, ws: Path, turn: int, messages: list[Any], *, inline: bool = True
    ) -> Any:
        """Run the opt-in post-turn review; never lets a review failure break the turn.

        ``inline`` runs the review now and returns its outcome (the caller appends
        ``notice`` to the answer text).  Otherwise the review runs in a daemon thread —
        the reply is not delayed and the notice is pushed later as its own message.
        """
        from .self_review import ReviewOutcome

        if not self.self_review:
            return ReviewOutcome()
        if inline:
            outcome = self._run_review(key, ws, messages)
            self._finish_review(key, turn, outcome, account=False, notify=False)
            return outcome
        snapshot = list(messages)
        # A new thread starts with an empty context; copy this turn's context so the
        # review sees the routed profile's home/credentials/env policy.
        review_context = contextvars.copy_context()
        thread = threading.Thread(
            target=review_context.run,
            args=(self._background_review, key, ws, turn, snapshot),
            name="agent3-self-review",
            daemon=True,
        )
        self._review_threads = [t for t in self._review_threads if t.is_alive()]
        self._review_threads.append(thread)
        thread.start()
        return ReviewOutcome()

    def _background_review(self, key: str, ws: Path, turn: int, messages: list[Any]) -> None:
        token = trace.set_dir(self.session_dir(key))
        obs_token = obs.set_session_dir(self.session_dir(key))
        try:
            outcome = self._run_review(key, ws, messages)
            self._finish_review(key, turn, outcome, account=True, notify=True)
        except Exception:
            log.exception("background self-review failed session=%s", key)
        finally:
            obs.reset(obs_token)
            trace.reset(token)

    def _run_review(self, key: str, ws: Path, messages: list[Any]) -> Any:
        from .self_review import ReviewOutcome

        try:
            return self_review_mod.run_review(
                model=self._bare_model_for(key),
                workspace=ws,
                messages=messages,
                extra_roots=[self._user_skills_root()],
            )
        except Exception as exc:
            log.warning("self-review wrapper failed session=%s: %s", key, type(exc).__name__)
            return ReviewOutcome(error=type(exc).__name__)

    def _finish_review(
        self, key: str, turn: int, outcome: Any, *, account: bool, notify: bool
    ) -> None:
        """Audit + account + (optionally) dispatch the notice of one finished review."""
        review_model = self.model_for(key)
        review_cost = cost_cny(
            review_model,
            outcome.prompt_tokens,
            outcome.completion_tokens,
            int(getattr(outcome, "cache_read_tokens", 0) or 0),
        )
        try:
            session_dir = self.session_dir(key)
            session_dir.mkdir(parents=True, exist_ok=True)
            with (session_dir / "self_review.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "ts": round(time.time(), 3),
                            "turn": turn,
                            "changes": [
                                {"op": c.op, "name": c.name, "reason": c.reason}
                                for c in outcome.changes
                            ],
                            "notice": outcome.notice,
                            "error": outcome.error,
                            "prompt_tokens": outcome.prompt_tokens,
                            "completion_tokens": outcome.completion_tokens,
                            "cache_read_tokens": int(getattr(outcome, "cache_read_tokens", 0) or 0),
                            "cost_cny": review_cost,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except Exception:
            log.exception("self-review log write failed session=%s", key)
        obs.record(
            "self_review",
            turn=turn,
            changes=len(outcome.changes),
            notice=outcome.notice,
            error=outcome.error,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            cache_read_tokens=int(getattr(outcome, "cache_read_tokens", 0) or 0),
            cost_cny=review_cost,
        )
        trace.record_span(
            "self_review",
            review_model,
            turn=turn,
            duration_ms=0,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            cache_read_tokens=int(getattr(outcome, "cache_read_tokens", 0) or 0),
            cost_cny=review_cost,
            status="error" if outcome.error else "ok",
            changes=len(outcome.changes),
        )
        log.info(
            "self-review session=%s turn=%s changes=%s%s",
            key,
            turn,
            len(outcome.changes),
            f" error={outcome.error}" if outcome.error else "",
        )
        if account:
            # background review: the turn already accounted its own usage
            self._add_usage(
                key,
                outcome.prompt_tokens,
                outcome.completion_tokens,
                int(getattr(outcome, "cache_read_tokens", 0) or 0),
            )
        if notify and outcome.notice:
            self._dispatch_notice(key, outcome.notice)

    def _agent_for(self, key: str, ws: Path, sub: Any, text: str) -> Any:
        """Return the live agent, rebuilding it when the harness tree changed."""
        agent = self._agents.get(key)
        snapshot = fingerprint_tree(ws)
        if agent is None:
            memory_context = None
            if self.memory_bank:
                from ..tools.memory import recall_text

                try:
                    memory_context = recall_text(text, bank_id=self.memory_bank, max_tokens=768)
                except Exception:
                    memory_context = None
            self._mem_ctx[key] = memory_context
            agent = sub.build(ws, memory_context=memory_context, extra_tools=self._extra_tools(key))
            self._agents[key] = agent
            self._prompts[key] = snapshot
        elif self._prompts.get(key) != snapshot:
            log.info("harness changed session=%s — rebuilding agent", key)
            agent = sub.build(
                ws, memory_context=self._mem_ctx.get(key), extra_tools=self._extra_tools(key)
            )
            self._agents[key] = agent
            self._prompts[key] = snapshot
        self._budgets[key] = getattr(sub, "last_budget", None)
        self._guards[key] = getattr(sub, "last_guard", None)
        return agent

    # -- voice reply mode (/voice) ---------------------------------------------
    _VOICE_MODES = ("off", "voice_only", "all")

    def voice_mode(self, key: str) -> str:
        """Whether replies also get a TTS audio note: off | voice_only | all."""
        path = self.session_dir(key) / "voice.txt"
        try:
            raw = path.read_text(encoding="utf-8").strip().lower()
        except OSError:
            raw = ""
        return raw if raw in self._VOICE_MODES else "off"

    def set_voice_mode(self, key: str, mode: str) -> str:
        cleaned = str(mode or "").strip().lower()
        aliases = {
            "off": "off",
            "disable": "off",
            "关": "off",
            "关闭": "off",
            "on": "voice_only",
            "enable": "voice_only",
            "开": "voice_only",
            "开启": "voice_only",
            "voice_only": "voice_only",
            "voice": "voice_only",
            "tts": "all",
            "all": "all",
            "both": "all",
            "语音+文字": "all",
        }
        if cleaned not in aliases:
            raise ValueError("模式只支持 on / off / tts / status")
        value = aliases[cleaned]
        path = self.session_dir(key) / "voice.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + "\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return value

    # -- session branches (/branch) --------------------------------------------
    _BRANCH_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")

    def _branches_root(self, key: str) -> Path:
        return self.session_dir(key) / "branches"

    def _branch_path(self, key: str, name: str) -> Path:
        name = str(name or "").strip()
        if not self._BRANCH_NAME_RE.match(name):
            raise ValueError("分支名只能用字母/数字/-/_（1-32 字符）")
        return self._branches_root(key) / f"{name}.json"

    def _branch_history(self, key: str) -> list[Any]:
        history = self.histories.get(key)
        if history is None:
            history = self.load_history(key)
        return list(history or [])

    def save_branch(self, key: str, name: str = "") -> dict[str, Any]:
        """Snapshot the current conversation under a branch name (``/branch [name]``)."""
        from langchain_core.messages import messages_to_dict

        history = self._branch_history(key)
        if not history:
            raise ValueError("当前对话为空，没有可保存的分支")
        root = self._branches_root(key)
        name = str(name or "").strip()
        if not name:
            i = 1
            while (root / f"branch-{i}.json").exists():
                i += 1
            name = f"branch-{i}"
        path = self._branch_path(key, name)
        usage = dict(self._usage.get(key) or {})
        snapshot = {
            "v": 1,
            "name": name,
            "ts": time.time(),
            "turns": int(self._turns.get(key) or len(history) // 2),
            "usage": usage,
            "messages": messages_to_dict(history),
        }
        from . import guard

        path.parent.mkdir(parents=True, exist_ok=True)
        store.atomic_write_json(path, guard.scrub_value(snapshot, pii=False))
        try:
            path.chmod(0o600)
        except OSError:
            pass
        obs.record("branch_save", name=name, messages=len(history), turns=snapshot["turns"])
        return {
            "name": name,
            "messages": len(history),
            "turns": snapshot["turns"],
            "path": str(path),
        }

    def list_branches(self, key: str) -> list[dict[str, Any]]:
        root = self._branches_root(key)
        if not root.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for path in sorted(root.glob("*.json")):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(doc, dict):
                continue
            msgs = doc.get("messages")
            out.append(
                {
                    "name": str(doc.get("name") or path.stem),
                    "messages": len(msgs) if isinstance(msgs, list) else 0,
                    "turns": int(doc.get("turns") or 0),
                    "ts": float(doc.get("ts") or 0),
                }
            )
        out.sort(key=lambda b: b["ts"])
        return out

    def use_branch(self, key: str, name: str) -> dict[str, Any]:
        """Replace the current conversation with a saved branch snapshot (``/branch use``)."""
        from langchain_core.messages import messages_from_dict

        path = self._branch_path(key, name)
        if not path.is_file():
            raise ValueError(f"没有分支 {name!r}（用 /branch list 查看）")
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"分支 {name!r} 无法读取：{exc}") from exc
        raw = doc.get("messages") if isinstance(doc, dict) else None
        if not isinstance(raw, list):
            raise ValueError(f"分支 {name!r} 内容损坏")
        messages = messages_from_dict(raw)
        session_dir = self.session_dir(key)
        current = self._branch_history(key)
        if current:
            store.archive_messages(session_dir, current)
        store.rewrite_messages(session_dir, messages)
        self.histories[key] = messages
        turns = int(doc.get("turns") or len(messages) // 2)
        self._turns[key] = turns
        if isinstance(doc.get("usage"), dict):
            restored = dict(doc["usage"])
            restored.setdefault("cache_read_tokens", 0)
            self._usage[key] = restored
        self.steering_for(key).clear()
        obs.record("branch_use", name=name, messages=len(messages), turns=turns)
        return {"name": name, "messages": len(messages), "turns": turns}

    def delete_branch(self, key: str, name: str) -> bool:
        path = self._branch_path(key, name)
        if not path.is_file():
            raise ValueError(f"没有分支 {name!r}")
        path.unlink()
        obs.record("branch_delete", name=name)
        return True

    # -- /init: generate AGENTS.md from a workspace scan ------------------------
    def init_agents_md(self, key: str, notes: str = "") -> dict[str, Any]:
        """``/init``: model-generated AGENTS.md describing this session workspace."""
        from langchain_core.messages import HumanMessage, SystemMessage

        from . import guard

        ws = self.workspace_for(key)
        files: list[str] = []
        for path in sorted(ws.rglob("*")):
            rel = path.relative_to(ws)
            if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
                continue
            if path.is_file():
                files.append(f"{rel} ({path.stat().st_size}B)")
            if len(files) >= 120:
                break
        existing = ""
        target = ws / "AGENTS.md"
        if target.is_file():
            try:
                existing = guard.redact_secrets(target.read_text(encoding="utf-8"))[:4000]
            except OSError:
                existing = ""
        extra = str(notes or "").strip()
        prompt = (
            "Workspace files:\n"
            + ("\n".join(f"- {f}" for f in files) or "(empty)")
            + (
                "\n\nExisting AGENTS.md (update it, keep what is still true):\n" + existing
                if existing
                else ""
            )
            + ("\n\nUser notes:\n" + extra if extra else "")
            + "\n\nWrite a concise AGENTS.md (markdown, max ~2000 words) describing this project: "
            "purpose, layout, conventions, commands/gates, and pitfalls. Output only the file content, "
            "no code fences and no commentary."
        )
        response = self._bare_model_for(key).invoke(
            [
                SystemMessage(
                    content=(
                        "You generate AGENTS.md project instructions for an agent workspace. "
                        "Only state what is evidenced by the listed files/notes; do not invent commands."
                    )
                ),
                HumanMessage(content=prompt),
            ]
        )
        text = str(getattr(response, "content", "") or "").strip()
        if text.startswith("```"):
            text = text.strip("`").split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        text = guard.redact_secrets(text)[:12000]
        if not text:
            raise ValueError("模型没有返回 AGENTS.md 内容")
        target.write_text(text + "\n", encoding="utf-8")
        try:
            target.chmod(0o600)
        except OSError:
            pass
        usage = getattr(response, "usage_metadata", None) or {}
        pt = int(usage.get("input_tokens") or 0)
        ct = int(usage.get("output_tokens") or 0)
        cost = self._record_aux_tokens(
            key,
            self.model_for(key),
            pt,
            ct,
            "init",
            cache_read_tokens=cache_read_of(usage),
            bytes=len(text),
        )
        return {
            "path": str(target),
            "text": text,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "cost_cny": cost,
        }

    # -- /reasoning + /fast: per-session provider parameter pass-through ---------
    _REASONING_LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")

    def reasoning_effort(self, key: str) -> str:
        path = self.session_dir(key) / "reasoning.txt"
        try:
            raw = path.read_text(encoding="utf-8").strip().lower()
        except OSError:
            raw = ""
        return raw if raw in self._REASONING_LEVELS else ""

    def set_reasoning_effort(self, key: str, value: str) -> str:
        raw = str(value or "").strip().lower()
        if raw in ("", "off", "default", "关", "关闭"):
            level = ""
        elif raw in self._REASONING_LEVELS:
            level = raw
        else:
            raise ValueError("推理强度仅支持 none/minimal/low/medium/high/xhigh/max/ultra 或 off")
        path = self.session_dir(key) / "reasoning.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text((level or "off") + "\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        self._invalidate_agent(key)
        return level

    def fast_mode(self, key: str) -> bool:
        path = self.session_dir(key) / "fast.txt"
        try:
            return path.read_text(encoding="utf-8").strip().lower() == "on"
        except OSError:
            return False

    def set_fast_mode(self, key: str, enabled: bool) -> bool:
        path = self.session_dir(key) / "fast.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("on\n" if enabled else "off\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        self._invalidate_agent(key)
        return bool(enabled)

    def _invalidate_agent(self, key: str) -> None:
        self._subs.pop(key, None)
        self._agents.pop(key, None)
        self._prompts.pop(key, None)

    def _provider_extra_body(self, key: str) -> dict[str, Any]:
        """Provider request fields for this session's /reasoning and /fast settings."""
        body: dict[str, Any] = {}
        level = self.reasoning_effort(key)
        if level:
            body["reasoning_effort"] = level
        if self.fast_mode(key):
            body["service_tier"] = "priority"
        return body

    # -- /personality: per-session personality overlay -------------------------
    def personality_text(self, key: str) -> str:
        path = self.workspace_for(key) / "PERSONALITY.md"
        try:
            return path.read_text(encoding="utf-8").strip() if path.is_file() else ""
        except OSError:
            return ""

    def list_personalities(self, key: str) -> list[dict[str, Any]]:
        dirs = [self.workspace_for(key) / "personalities"]
        if self.self_dir is not None:
            dirs.append(self.self_dir / "personalities")
        dirs.append(Path.home() / ".agent3" / "personalities")
        found: dict[str, Path] = {}
        for d in dirs:
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*.md")):
                if p.is_file() and p.stem not in found:
                    found[p.stem] = p
        out: list[dict[str, Any]] = []
        for name, p in sorted(found.items()):
            try:
                preview = " ".join(p.read_text(encoding="utf-8").split())[:80]
            except OSError:
                preview = ""
            out.append({"name": name, "preview": preview, "path": str(p)})
        return out

    def set_personality(self, key: str, value: str) -> dict[str, Any]:
        raw = str(value or "").strip()
        if not raw:
            raise ValueError("用法：/personality <名字|文本> 或 /personality none")
        if raw.lower() in ("none", "clear", "reset", "无", "默认", "清除"):
            path = self.workspace_for(key) / "PERSONALITY.md"
            removed = path.is_file()
            if removed:
                path.unlink()
            obs.record("personality", action="clear", removed=removed)
            return {"name": "none", "text": "", "removed": removed}
        path = self.workspace_for(key) / "PERSONALITY.md"
        # preset name wins over literal text when a matching preset exists
        presets = {p["name"]: p["path"] for p in self.list_personalities(key)}
        if raw in presets and len(raw) <= 64:
            try:
                text = Path(presets[raw]).read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ValueError(f"读取人格预设失败：{exc}") from exc
            name = raw
        else:
            text = raw
            name = "custom"
        if not text:
            raise ValueError("人格内容为空")
        if len(text) > 3000:
            raise ValueError("人格内容过长（最多 3000 字）")
        from . import guard

        text = guard.redact_secrets(text)
        path.write_text(text + "\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        # force the next turn to rebuild the agent so the new identity block is used
        self._agents.pop(key, None)
        self._prompts.pop(key, None)
        obs.record("personality", action="set", name=name, chars=len(text))
        return {"name": name, "text": text, "removed": False}

    def _apply_turn_scope(self, sub: Any, text: str) -> None:
        """Look/check/status requests get a hard read-only policy for this turn."""
        try:
            from .security import is_read_only_request

            policy = getattr(sub, "last_policy", None)
            if policy is not None:
                policy.read_only = is_read_only_request(text)
        except Exception:
            log.exception("turn scope detection failed")

    # -- /discard: drop the last interrupted-turn transcript row ---------------
    def discard_last_interrupted(self, key: str) -> dict[str, Any]:
        """Remove the most recent interrupted-turn notice row from transcript.jsonl."""
        session_dir = self.session_dir(key)
        path = session_dir / store.TRANSCRIPT_FILE
        rows = store.read_jsonl(path)
        if not rows:
            return {"discarded": False, "reason": "empty"}
        idx = None
        for i in range(len(rows) - 1, -1, -1):
            row = rows[i]
            if isinstance(row, dict) and str(row.get("assistant") or "") == INTERRUPTED_TURN_NOTICE:
                idx = i
                break
        if idx is None:
            return {"discarded": False, "reason": "no_interrupted"}
        row = rows.pop(idx)
        store.atomic_write_text(
            path,
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows if isinstance(r, dict)),
        )
        obs.record("discard_interrupted", turn=int(row.get("turn") or 0))
        return {"discarded": True, "turn": int(row.get("turn") or 0), "remaining": len(rows)}

    # -- conversation recall (/resume) -----------------------------------------
    @staticmethod
    def _archive_rows(key: str, session_dir: Path) -> list[dict[str, Any]]:
        rows = store.read_jsonl(session_dir / store.ARCHIVE_FILE)
        return [r for r in rows if isinstance(r, dict)]

    def list_archives(self, key: str) -> list[dict[str, Any]]:
        """Archived conversation snapshots from ``messages.archive.jsonl`` (``/resume``)."""
        from langchain_core.messages import messages_from_dict

        session_dir = self.session_dir(key)
        out: list[dict[str, Any]] = []
        for idx, row in enumerate(self._archive_rows(key, session_dir), 1):
            raw = row.get("messages")
            if not isinstance(raw, list) or not raw:
                continue
            try:
                parsed = messages_from_dict(raw)
            except Exception:  # noqa: S112  (corrupt archive row: skip it)
                continue
            preview = ""
            for m in parsed:
                if self._msg_role(m) == "user":
                    preview = " ".join(self._msg_text(m).split())[:80]
                    if preview:
                        break
            out.append(
                {
                    "index": idx,
                    "messages": len(parsed),
                    "turns": len(parsed) // 2,
                    "ts": float(row.get("ts") or 0),
                    "preview": preview,
                }
            )
        return out

    def resume_archive(self, key: str, index: int) -> dict[str, Any]:
        """Replace current history with one archived conversation snapshot (``/resume #N``)."""
        from langchain_core.messages import messages_from_dict

        session_dir = self.session_dir(key)
        rows = self._archive_rows(key, session_dir)
        if index < 1 or index > len(rows):
            raise ValueError(f"没有归档 #{index}（用 /resume 查看可召回的会话）")
        raw = rows[index - 1].get("messages")
        if not isinstance(raw, list) or not raw:
            raise ValueError(f"归档 #{index} 是空的")
        try:
            messages = messages_from_dict(raw)
        except Exception as exc:
            raise ValueError(f"归档 #{index} 无法读取：{exc}") from exc
        current = self._branch_history(key)
        if current:
            store.archive_messages(session_dir, current)
        store.rewrite_messages(session_dir, messages)
        self.histories[key] = messages
        self._turns[key] = len(messages) // 2
        self.steering_for(key).clear()
        obs.record("resume_archive", index=index, messages=len(messages))
        return {
            "kind": "archive",
            "name": f"#{index}",
            "messages": len(messages),
            "turns": len(messages) // 2,
        }

    def search_conversations(self, key: str, query: str) -> list[dict[str, Any]]:
        """Case-insensitive substring search over branch snapshots and archived conversations."""
        from langchain_core.messages import messages_from_dict

        q = str(query or "").strip().lower()
        if not q:
            return []
        hits: list[dict[str, Any]] = []
        session_dir = self.session_dir(key)
        for b in self.list_branches(key):
            path = self._branches_root(key) / f"{b['name']}.json"
            hay = b["name"].lower()
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
                msgs = messages_from_dict(doc.get("messages") or [])
                hay += " " + " ".join(self._msg_text(m) for m in msgs).lower()
            except Exception:
                pass
            if q in hay:
                hits.append(
                    {
                        "kind": "branch",
                        "name": b["name"],
                        "messages": b["messages"],
                        "turns": b["turns"],
                        "preview": "",
                    }
                )
        for a in self.list_archives(key):
            row = self._archive_rows(key, session_dir)[a["index"] - 1]
            try:
                msgs = messages_from_dict(row.get("messages") or [])
                hay = " ".join(self._msg_text(m) for m in msgs).lower()
            except Exception:
                hay = ""
            if q in hay or q in a.get("preview", "").lower():
                hits.append(
                    {
                        "kind": "archive",
                        "name": f"#{a['index']}",
                        "messages": a["messages"],
                        "turns": a["turns"],
                        "preview": a["preview"],
                    }
                )
        return hits[:20]

    def resume_conversation(self, key: str, target: str) -> dict[str, Any]:
        """Switch current conversation to a branch name or archive ``#N`` (``/resume``)."""
        raw = str(target or "").strip()
        if not raw:
            raise ValueError("用法：/resume <分支名|#归档序号>")
        if raw.startswith("#") or raw.isdigit():
            idx_raw = raw.lstrip("#")
            if not idx_raw.isdigit():
                raise ValueError(f"无法识别的会话 {raw!r}")
            return self.resume_archive(key, int(idx_raw))
        try:
            res = self.use_branch(key, raw)
        except ValueError as exc:
            raise ValueError(f"没有找到会话 {raw!r}（用 /resume 查看可召回的会话）") from exc
        return {"kind": "branch", **res}

    def reload_skills(self, key: str) -> dict[str, Any]:
        """Re-read the skill list for one session (``/reload skills``).

        Re-overlays missing files from the user library (agent edits are kept), drops the
        cached agent/prompt snapshot so the next turn rebuilds the skills middleware, and
        reports the skill names now visible in the workspace.
        """
        from . import skills as skills_mod

        ws = self.workspace_for(key)
        before = self._prompts.get(key)
        self._agents.pop(key, None)
        self._prompts.pop(key, None)
        names: list[str] = []
        errors: list[str] = []
        skills_root = ws / "skills"
        if skills_root.is_dir():
            try:
                names = [s.name for s in skills_mod.iter_skills(skills_root)]
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
        return {
            "session": key,
            "skills": names,
            "count": len(names),
            "rebuilt": before is not None,
            "errors": errors,
        }

    # -- one turn ---------------------------------------------------------------
    def footer_enabled(self, key: str) -> bool:
        """Whether this session wants the runtime-metadata footer on replies."""
        path = self.session_dir(key) / "footer.txt"
        try:
            return path.read_text(encoding="utf-8").strip().lower() == "on"
        except OSError:
            return False

    def set_footer(self, key: str, enabled: bool) -> None:
        path = self.session_dir(key) / "footer.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("on\n" if enabled else "off\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass

    def run_turn(
        self,
        key: str,
        text: str,
        *,
        inline_notices: bool | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> str:
        """Run one turn for ``key`` (serialised per session).

        ``inline_notices``: ``True`` appends a self-review notice to the reply text,
        ``False`` runs the review in a background thread and delivers the notice
        out-of-band through the notice sinks, ``None`` (default) picks ``False`` when a
        sink is registered (the IM gateway) and ``True`` otherwise.
        """
        if inline_notices is None:
            inline_notices = not self._notice_sinks
        if on_delta is not None:
            self._delta_callbacks[key] = on_delta
        try:
            return self._serialised(
                key, lambda: self._run_turn_locked(key, text, inline_notices=inline_notices)
            )
        finally:
            if on_delta is not None:
                self._delta_callbacks.pop(key, None)

    def resume_turn(
        self, key: str, rec: dict[str, Any], *, inline_notices: bool | None = None
    ) -> str:
        """Continue a turn that died mid-flight from its on-disk graph checkpoint.

        ``rec`` is the boot-recovery record (``session``/``turn``/``user``): the agent
        thread of that turn already holds every completed super-step, so only the
        interrupted step runs again.
        """
        if inline_notices is None:
            inline_notices = not self._notice_sinks
        return self._serialised(
            key, lambda: self._resume_turn_locked(key, rec, inline_notices=inline_notices)
        )

    def _serialised(self, key: str, body: Callable[[], str]) -> str:
        """Run ``body`` under the session lock with obs/trace bound to the session dir."""
        lock = self.lock_for(key)
        waited = not lock.acquire(blocking=False)
        if waited:
            log.info("session busy session=%s — waiting for the previous turn", key)
            lock.acquire()
        with self._live_guard:
            self._active_turns.add(key)
        token = obs.set_session_dir(self.session_dir(key))
        trace_token = trace.set_dir(self.session_dir(key))
        try:
            return body()
        finally:
            steering = self.steering_for(key)
            pending = steering.pending_count()
            if pending:
                log.warning("dropping %d unconsumed steering message(s) session=%s", pending, key)
            steering.clear()
            with self._live_guard:
                self._active_turns.discard(key)
            obs.reset(token)
            trace.reset(trace_token)
            lock.release()

    def _continue_with_steering(
        self, key: str, agent: Any, result: dict[str, Any]
    ) -> dict[str, Any]:
        """Re-invoke when a steering correction arrived too late for the last model call.

        Middleware drains corrections at model-call boundaries; anything left in the queue
        after ``invoke`` returns arrived while the final response was being produced.  It
        must not be silently dropped (the user was already told "已重定向"), so append it as
        a user message and let the agent answer once more.
        """
        from langchain_core.messages import HumanMessage

        steering = self.steering_for(key)
        for i in range(5):
            pending = steering.take_pending()
            if not pending:
                break
            from .steering import steering_message_text

            msgs = [
                *list(result.get("messages", [])),
                HumanMessage(content=steering_message_text(pending)),
            ]
            obs.record("steering", applied=len(pending), mode="followup")
            log.info("steering follow-up session=%s corrections=%d", key, len(pending))
            try:
                result = agent.invoke(
                    {"messages": msgs},
                    self._graph_config(key, suffix=f"#followup{i}"),
                    **self._invoke_kwargs(agent),
                )
            except Exception:
                log.exception("steering follow-up invoke failed session=%s", key)
                break
        return result

    def _run_turn_locked(self, key: str, text: str, *, inline_notices: bool = True) -> str:
        """Run the turn body with a write-ahead marker so a crash is visible at boot."""
        session_dir = self.session_dir(key)
        session_dir.mkdir(parents=True, exist_ok=True)
        # turn number: the in-memory counter may still be empty right after a restart, so
        # fall back to the persisted session.json before assuming "1" (the marker lands in
        # the transcript of a crashed turn — a wrong number would look like a rewrite)
        done = self._turns.get(key)
        if done is None:
            done = int((store.load_session_meta(session_dir) or {}).get("turns") or 0)
        store.write_inflight(
            session_dir,
            {
                "session": key,
                "turn": done + 1,
                "thread": f"{key}#{done + 1}",
                "user": text,
                "model": self.model_for(key),
                "ts": round(time.time(), 3),
            },
        )
        try:
            return self._exec_turn(key, text, inline_notices=inline_notices)
        finally:
            store.clear_inflight(session_dir)
            self._discard_turn_checkpoint(key)

    def recover_interrupted(self) -> list[dict[str, Any]]:
        """Turn leftover ``inflight.json`` markers (crashed turns) into transcript rows.

        Called once at boot.  A turn killed by ``kill -9`` / OOM / a hard restart never
        reached its transcript write, so the user message would vanish silently; here we
        append an explicit "interrupted" row and hand the records back so the gateway can
        tell those chats what happened.  Returns ``[{session, turn, user, ts, resumable}]``:
        a record with ``resumable=True`` still has a graph checkpoint, so the gateway
        continues that turn with :meth:`resume_turn` instead of only apologising.
        """
        sessions = self.output_dir / "sessions"
        if not sessions.is_dir():
            return []
        from ..infra import store as _store

        recovered: list[dict[str, Any]] = []
        for d in sorted(sessions.iterdir()):
            if not d.is_dir():
                continue
            rec = _store.read_inflight(d)
            if not rec:
                continue
            key = str(
                rec.get("session") or (_store.load_session_meta(d) or {}).get("session") or d.name
            )
            turn = int(rec.get("turn") or 0)
            user = str(rec.get("user") or "")
            thread = str(rec.get("thread") or f"{key}#{turn}")
            # a checkpoint from that thread means the agent's completed steps are on disk:
            # keep the marker + state so the gateway can resume instead of only apologising
            # (``resumed`` caps a crash loop: a turn that dies twice is not resumed again)
            if (
                self.checkpoint_enabled
                and int(rec.get("resumed") or 0) < MAX_RESUME_ATTEMPTS
                and checkpoint.has_resume_state(d, thread)
            ):
                recovered.append(
                    {
                        "session": key,
                        "turn": turn,
                        "user": user,
                        "ts": rec.get("ts"),
                        "resumable": True,
                    }
                )
                log.warning("resumable interrupted turn session=%s turn=%s", key, turn)
                continue
            try:
                _store.append_transcript(d, turn, user, INTERRUPTED_TURN_NOTICE)
            except Exception:
                log.exception("interrupted-turn transcript write failed dir=%s", d)
            _store.clear_inflight(d)
            recovered.append(
                {
                    "session": key,
                    "turn": turn,
                    "user": user,
                    "ts": rec.get("ts"),
                    "resumable": False,
                }
            )
            log.warning("recovered interrupted turn session=%s turn=%s", key, turn)
        return recovered

    def _autosave_memory(self, key: str, text: str, answer: str, turn: int) -> None:
        """Retain a turn summary in Hindsight in the background (auto memory extraction)."""
        if not (self.memory_bank and self.memory_autosave) or not str(answer or "").strip():
            return
        from ..tools.memory import retain_text

        content = (
            f"Task: {str(text or '').strip()[:500]}\nAnswer: {str(answer or '').strip()[:1500]}"
        )

        session_dir = obs.current_session_dir()

        def _work() -> None:
            obs_token = obs.set_session_dir(session_dir)
            try:
                retain_text(
                    content,
                    bank_id=self.memory_bank,
                    context=f"session={key} turn={turn}",
                )
                obs.record("memory_autosave", session=key, turn=turn, ok=True)
            except Exception as exc:
                log.warning("memory autosave failed session=%s: %s", key, exc)
                obs.record(
                    "memory_autosave",
                    session=key,
                    turn=turn,
                    ok=False,
                    error=f"{type(exc).__name__}: {exc}"[:200],
                )
            finally:
                obs.reset(obs_token)

        threading.Thread(target=_work, name="agent3-mem-autosave", daemon=True).start()

    def _turn_inputs(self, key: str, ws: Path, text: str) -> _TurnInputs:
        """Restore history, compact if needed, run UserPromptSubmit hooks, add goal notes."""
        history = self.histories.get(key)
        if history is None:
            history = self.load_history(key)
            if history:
                self._turns.setdefault(key, len(history) // 2)
                log.info("restored history session=%s messages=%d", key, len(history))
        history = self._maybe_compact(key, history)
        from .hooks import dispatch as _dispatch_hooks

        hook_pre = _dispatch_hooks("UserPromptSubmit", {"prompt": text}, ws)
        if hook_pre.blocked:
            obs.record("hook", event="UserPromptSubmit", blocked=True, reason=hook_pre.reason)
            return _TurnInputs(
                history,
                "",
                0,
                blocked_reply=f"Blocked by hook (UserPromptSubmit): {hook_pre.reason}",
            )
        hook_note = hook_pre.text()
        notes: list[str] = []
        if hook_note:
            notes.append(f"[hook context] {hook_note}")
        goal_note = self.goal_context(key)
        if goal_note:
            notes.append(goal_note)
        prompt_text = "\n\n".join([*notes, text]) if notes else text
        prior_len = len(history)
        history = [*history, {"role": "user", "content": prompt_text}]
        return _TurnInputs(history, prompt_text, prior_len)

    def _invoke_agent(
        self,
        key: str,
        ws: Path,
        text: str,
        agent: Any,
        history: list[Any],
        *,
        started: float,
        active_model: str,
        timeout: float,
        resume: bool = False,
    ) -> _InvokeOutcome:
        """Invoke the agent; abort/timeout/error are recorded as failures or recovered here.

        ``resume`` continues a previously checkpointed thread: the input is ``None`` so
        langgraph replays from the last completed super-step instead of the start.
        """
        model_used = active_model
        payload: Any = None if resume else {"messages": history}
        cfg = self._graph_config(key)
        sink = self._delta_callbacks.get(key)
        if sink is not None and self._streaming:
            cfg["callbacks"] = [_TokenStreamHandler(sink)]
        try:
            result = agent.invoke(payload, cfg, **self._invoke_kwargs(agent))
        except Exception as exc:
            if type(exc).__name__ == "TurnAborted":
                log.warning("turn aborted by the kill switch session=%s", key)
                obs.record("turn_aborted")
                reply = self._record_failure(
                    key, ws, text, history, exc, started, notice=ABORTED_TURN_NOTICE
                )
                return _InvokeOutcome(None, model_used, reply=reply)
            if type(exc).__name__ == "TurnTimeout":
                log.warning("turn watchdog fired session=%s timeout=%ss", key, timeout)
                snap = self.progress_snapshot(key)
                obs.record(
                    "turn_timeout", timeout=timeout, idle=round(float(snap.get("idle") or 0))
                )
                minutes = max(1, int(timeout // 60))
                step = str(snap.get("activity") or "").strip()
                step_note = f"（最后一步：{step}）" if step else ""
                reply = self._record_failure(
                    key,
                    ws,
                    text,
                    history,
                    exc,
                    started,
                    notice=(
                        f"⏱ 本回合已经 {minutes} 分钟没有任何进展{step_note}"
                        "（AGENT3_TURN_TIMEOUT_SECONDS），我中止了这一轮。"
                        "可以让我接着做，或把范围说小一点。"
                    ),
                )
                return _InvokeOutcome(None, model_used, reply=reply)
            log.exception("turn invoke failed session=%s", key)
            result = self._recover_turn(key, history, exc)
            if result is None:
                fb = self.fallback_model
                allowed, why = error_triage.fallback_verdict(
                    exc,
                    primary_model=active_model,
                    fallback_model=fb or "",
                    primary_base_url=self._primary_base_url(active_model),
                    fallback_base_url=self.fallback_base_url,
                    primary_api_key=self._primary_api_key(active_model),
                    fallback_api_key=self.fallback_api_key,
                )
                if not fb or not allowed:
                    if fb:
                        obs.record(
                            "fallback_skipped",
                            from_model=active_model,
                            to_model=fb,
                            error_class=error_triage.error_class(exc),
                            reason=why,
                        )
                        log.warning("fallback skipped session=%s: %s", key, why)
                    reply = self._record_failure(key, ws, text, history, exc, started)
                    return _InvokeOutcome(None, model_used, reply=reply)
                exc_msg = f"{type(exc).__name__}: {str(exc)[:300]}"
                obs.record(
                    "fallback",
                    from_model=active_model,
                    to_model=fb,
                    error=exc_msg,
                    error_class=error_triage.error_class(exc),
                )
                log.warning("falling back to model %s session=%s", fb, key)
                try:
                    fb_agent = self._fallback_agent_for(key, ws, text)
                    self._last_fallback_agent = fb_agent
                    self._reset_budget(key)
                    result = fb_agent.invoke(
                        {"messages": history},
                        {"recursion_limit": self.recursion_limit},
                        **self._invoke_kwargs(fb_agent),
                    )
                    model_used = fb
                except Exception as exc2:
                    log.exception("fallback model %s failed session=%s", fb, key)
                    result = self._recover_turn(key, history, exc2)
                    if result is None:
                        reply = self._record_failure(key, ws, text, history, exc2, started)
                        return _InvokeOutcome(None, model_used, reply=reply)
        return _InvokeOutcome(result, model_used)

    def _active_agent(self, agent: Any, active_model: str, model_used: str) -> Any:
        active_agent = (
            getattr(self, "_last_fallback_agent", None) if model_used != active_model else agent
        )
        return active_agent if active_agent is not None else agent

    def _messages_with_steering(self, key: str, result: Any) -> list[Any]:
        """Collect the result messages and splice in mid-run corrections that were consumed."""
        messages: list[Any] = list(result.get("messages", []))
        consumed = self.steering_for(key).take_consumed()
        if consumed:
            from langchain_core.messages import HumanMessage

            steer_msgs: list[Any] = [
                HumanMessage(content=f"[用户中途补充的修正] {c}") for c in consumed
            ]
            messages = (messages[:-1] + steer_msgs + messages[-1:]) if messages else steer_msgs
        return messages

    def _account_usage(
        self, key: str, messages: list[Any], prior_len: int, review: Any
    ) -> tuple[dict[str, int], dict[str, int]]:
        # token usage of THIS turn only (history carries earlier AIMessage usage_metadata)
        turn_usage = _usage_from_messages(messages[prior_len:])
        child = self.take_child_usage(key)
        turn_usage["prompt_tokens"] += int(child.get("prompt_tokens") or 0)
        turn_usage["completion_tokens"] += int(child.get("completion_tokens") or 0)
        turn_usage["cache_read_tokens"] = (
            int(turn_usage.get("cache_read_tokens") or 0)
            + int(child.get("cache_read_tokens") or 0)
            + int(getattr(review, "cache_read_tokens", 0) or 0)
        )
        turn_usage["prompt_tokens"] = (
            int(turn_usage.get("prompt_tokens") or 0) + review.prompt_tokens
        )
        turn_usage["completion_tokens"] = (
            int(turn_usage.get("completion_tokens") or 0) + review.completion_tokens
        )
        turn_usage["total_tokens"] = turn_usage["prompt_tokens"] + turn_usage["completion_tokens"]
        total = self._usage_bucket(key)
        total["prompt_tokens"] += turn_usage.get("prompt_tokens", 0)
        total["completion_tokens"] += turn_usage.get("completion_tokens", 0)
        total["cache_read_tokens"] += turn_usage.get("cache_read_tokens", 0)
        total["total_tokens"] = total["prompt_tokens"] + total["completion_tokens"]
        return turn_usage, dict(total)

    def _persist_turn(
        self,
        key: str,
        text: str,
        answer: str,
        messages: list[Any],
        prior_len: int,
        turn: int,
        model_used: str,
        usage: dict[str, int],
    ) -> Path:
        """Transcript, message archive and session metadata for one finished turn."""
        session_dir = self.session_dir(key)
        session_dir.mkdir(parents=True, exist_ok=True)
        store.append_transcript(session_dir, turn, text, answer)
        self._mirror_hindsight_turn(session_dir, turn, text, answer)
        try:
            store.append_messages(session_dir, messages[prior_len:])
        except Exception:
            log.exception("messages persistence failed session=%s", key)
        store.save_session_meta(
            session_dir,
            {
                "session": key,
                "model": model_used,
                "turns": turn,
                "usage": usage,
                "cost_cny": cost_cny(
                    model_used,
                    usage.get("prompt_tokens", 0),
                    usage.get("completion_tokens", 0),
                    usage.get("cache_read_tokens", 0),
                ),
                "security": self.security,
                "updated_at": time.time(),
            },
        )
        return session_dir

    def _finish_turn(
        self,
        key: str,
        ws: Path,
        text: str,
        answer: str,
        messages: list[Any],
        prior_len: int,
        turn: int,
        model_used: str,
        turn_usage: dict[str, int],
        started: float,
    ) -> str:
        """Footer, observability span, ledger manifest and circuit-breaker reset."""
        elapsed = round(time.time() - started, 2)
        turn_cost = cost_cny(
            model_used,
            turn_usage.get("prompt_tokens", 0),
            turn_usage.get("completion_tokens", 0),
            turn_usage.get("cache_read_tokens", 0),
        )
        new_messages = messages[prior_len:]
        tool_calls = sum(len(getattr(m, "tool_calls", None) or []) for m in new_messages)
        if self.footer_enabled(key):
            from ..channels.chatops import format_runtime_footer

            footer = format_runtime_footer(
                model=model_used,
                elapsed_s=elapsed,
                prompt_tokens=int(turn_usage.get("prompt_tokens") or 0),
                completion_tokens=int(turn_usage.get("completion_tokens") or 0),
                cache_read_tokens=int(turn_usage.get("cache_read_tokens") or 0),
                cost_cny=turn_cost,
                turns=turn,
                tool_calls=tool_calls,
            )
            if footer:
                answer = f"{answer}\n\n{footer}" if answer else footer
        obs.record(
            "turn",
            turn=turn,
            elapsed_s=elapsed,
            prompt_tokens=turn_usage.get("prompt_tokens", 0),
            completion_tokens=turn_usage.get("completion_tokens", 0),
            cache_read_tokens=turn_usage.get("cache_read_tokens", 0),
            cost_cny=turn_cost,
            tool_calls=tool_calls,
            chars_in=len(text),
            chars_out=len(answer),
            model=model_used,
            model_calls=(b.used if (b := self._budgets.get(key)) is not None else None),
        )
        trace.record_span(
            "turn",
            model_used,
            turn=turn,
            duration_ms=round(elapsed * 1000),
            prompt_tokens=turn_usage.get("prompt_tokens", 0),
            completion_tokens=turn_usage.get("completion_tokens", 0),
            cache_read_tokens=turn_usage.get("cache_read_tokens", 0),
            cost_cny=turn_cost,
            tool_calls=tool_calls,
            status="ok",
        )
        manifest = ledger.build_manifest(
            session=key,
            turn=turn,
            model=model_used,
            provider=provider_for_model(model_used),
            security=self.security,
            workspace=ws,
            prompt=text,
            usage=turn_usage,
            cost_cny=turn_cost,
            elapsed_s=elapsed,
            tool_calls=tool_calls,
            messages=len(new_messages),
            model_calls=int(
                getattr(self._budgets.get(key), "used", 0) or 0
                if self._budgets.get(key) is not None
                else 0
            ),
            memory_bank=self.memory_bank,
            harness_sha=self._prompts.get(key),
        )
        session_dir = self.session_dir(key)
        ledger.write_manifest(session_dir, manifest)
        ledger.record(self.output_dir, manifest)
        try:  # OTLP export of this turn, when AGENT3_OTEL_EXPORT=1 + an endpoint is set
            from ..infra import otel

            otel.export_turn(session_dir, manifest)
        except Exception:
            log.debug("otel export scheduling failed session=%s", key)
        try:
            from . import switch

            switch.note_success()
        except Exception:
            log.exception("breaker reset failed")
        return answer or "(no answer)"

    def _begin_turn(self, key: str, turn: int) -> tuple[float, str]:
        """Bind the turn's checkpoint thread and reset per-turn counters.

        Returns ``(timeout, active_model)``.
        """
        self._turn_threads[key] = f"{key}#{turn}"
        active_model = self.model_for(key)
        self._reset_budget(key)
        self._child_usage.pop(key, None)  # delegate tokens belong to the turn that spent them
        from .progress import turn_timeout_seconds, turn_timeout_warning_seconds

        timeout = turn_timeout_seconds()
        self.progress_for(key).reset(
            int(getattr(self._budgets.get(key), "max_turns", 0) or 0),
            timeout,
            turn_timeout_warning_seconds(),
        )
        return timeout, active_model

    def _exec_turn(self, key: str, text: str, *, inline_notices: bool = True) -> str:
        started = time.time()
        ws = self.workspace_for(key)
        try:
            self.create_checkpoint(key)
        except Exception:
            log.exception("checkpoint creation failed session=%s", key)
        sub = self.substrate_for(key)
        agent = self._agent_for(key, ws, sub, text)
        self._apply_turn_scope(sub, text)

        inputs = self._turn_inputs(key, ws, text)
        if inputs.blocked_reply is not None:
            return inputs.blocked_reply
        turn = self._turns.get(key)
        if not turn:
            done = int((store.load_session_meta(self.session_dir(key)) or {}).get("turns") or 0)
            turn = done + 1
        else:
            turn += 1
        timeout, active_model = self._begin_turn(key, turn)
        outcome = self._invoke_agent(
            key,
            ws,
            text,
            agent,
            inputs.history,
            started=started,
            active_model=active_model,
            timeout=timeout,
        )
        if outcome.reply is not None:
            return outcome.reply
        return self._complete_turn(
            key,
            ws,
            text,
            agent,
            outcome,
            started=started,
            prior_len=inputs.prior_len,
            active_model=active_model,
            inline_notices=inline_notices,
            turn=turn,
        )

    def _resume_turn_locked(
        self, key: str, rec: dict[str, Any], *, inline_notices: bool = True
    ) -> str:
        """Body of :meth:`resume_turn` (locked): invoke the saved thread with ``None`` input."""
        text = str(rec.get("user") or "")
        started = time.time()
        ws = self.workspace_for(key)
        turn = int(rec.get("turn") or 0)
        if turn <= 0:
            done = self._turns.get(key)
            if done is None:
                done = int((store.load_session_meta(self.session_dir(key)) or {}).get("turns") or 0)
            turn = done + 1
        sub = self.substrate_for(key)
        agent = self._agent_for(key, ws, sub, text)
        self._apply_turn_scope(sub, text)
        history = self.histories.get(key)
        if history is None:
            history = self.load_history(key)
        self._turns[key] = turn - 1
        timeout, active_model = self._begin_turn(key, turn)
        obs.record("turn_resume", session=key, turn=turn, messages=len(history))
        log.info("resuming interrupted turn session=%s turn=%s", key, turn)
        try:
            outcome = self._invoke_agent(
                key,
                ws,
                text,
                agent,
                history,
                started=started,
                active_model=active_model,
                timeout=timeout,
                resume=True,
            )
            if outcome.reply is not None:
                return outcome.reply
            return self._complete_turn(
                key,
                ws,
                text,
                agent,
                outcome,
                started=started,
                prior_len=len(history),
                active_model=active_model,
                inline_notices=inline_notices,
                turn=turn,
            )
        finally:
            # the gateway clears the marker in its own wrapper, but a caller that resumes
            # through the engine directly (CLI / TUI / A2A) must not leave it behind: the
            # next boot would read it as a fresh crash and append a bogus "interrupted" row
            store.clear_inflight(self.session_dir(key))
            self._discard_turn_checkpoint(key)

    def _complete_turn(
        self,
        key: str,
        ws: Path,
        text: str,
        agent: Any,
        outcome: _InvokeOutcome,
        *,
        started: float,
        prior_len: int,
        active_model: str,
        inline_notices: bool = True,
        turn: int | None = None,
    ) -> str:
        """Post-invoke pipeline shared by a fresh turn and a resumed one."""
        model_used = outcome.model_used
        active_agent = self._active_agent(agent, active_model, model_used)
        result = self._continue_with_steering(key, active_agent, outcome.result)
        messages = self._messages_with_steering(key, result)
        self.histories[key] = messages
        turn = self._turns.get(key, 0) + 1 if turn is None else turn
        self._turns[key] = turn
        answer = str(getattr(messages[-1], "content", "") or "")
        if model_used != active_model and answer:
            # tell the user (and the transcript) that a different model answered this turn
            answer = (
                FALLBACK_NOTICE_TEMPLATE.format(primary=active_model, fallback=model_used) + answer
            )
        review = self._maybe_self_review(key, ws, turn, messages, inline=inline_notices)
        if review.notice and inline_notices:
            answer = f"{answer}\n\n{review.notice}" if answer else review.notice
        turn_usage, usage = self._account_usage(key, messages, prior_len, review)
        self._persist_turn(key, text, answer, messages, prior_len, turn, model_used, usage)
        try:
            self._autosave_memory(key, text, answer, turn)
        except Exception:
            log.exception("memory autosave scheduling failed session=%s", key)
        return self._finish_turn(
            key, ws, text, answer, messages, prior_len, turn, model_used, turn_usage, started
        )
