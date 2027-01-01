"""Run ledger + per-turn manifest.

Every turn appends one manifest row to ``<output_dir>/ledger.jsonl`` and refreshes
``<session_dir>/manifest.json``.  The manifest is the reproducible record of a run:
code commit (and dirty flag), model id, security mode, harness tree digest, prompt
digest, token usage, cost, elapsed time and tool-call count.

Everything here is tolerant: a ledger failure must never fail a turn.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import store
from .config import REPO_ROOT, coerce_config

LEDGER_FILE = "ledger.jsonl"
MANIFEST_FILE = "manifest.json"


@lru_cache(maxsize=1)
def repo_commit() -> str | None:
    """Git HEAD of the source checkout (None when not a git checkout)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        return out.stdout.strip() or None
    except Exception:
        return None


def repo_dirty() -> bool | None:
    """True when the checkout has uncommitted changes (None if git is unavailable)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        return bool(out.stdout.strip())
    except Exception:
        return None


def digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tree_digest(tree: dict[str, str]) -> str:
    """Digest of a harness tree (surface path -> content), independent of dict order."""
    h = hashlib.sha256()
    for name in sorted(tree):
        h.update(name.encode("utf-8"))
        h.update(b"\0")
        h.update(str(tree[name]).encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def run_manifest(**extra: Any) -> dict[str, Any]:
    """Provenance header written into a report file (eval / optimize / repeat).

    Same three fields a turn manifest carries — code commit, dirty flag, python — plus
    whatever the run names (model, tasks_dir, base harness).  ``None`` extras are dropped.
    A ``dirty`` checkout means the report cannot be reproduced from the commit alone.
    """
    out: dict[str, Any] = {
        "ts": round(time.time(), 3),
        "commit": repo_commit(),
        "dirty": repo_dirty(),
        "python": platform.python_version(),
    }
    out.update({k: v for k, v in extra.items() if v is not None})
    return out


def prompt_digest(text: str) -> str:
    return digest_bytes(text.encode("utf-8"))


def harness_digest(workspace: Path | str) -> str:
    """Digest of the editable harness tree in a session workspace."""
    from ..core.substrate import fingerprint_tree

    return fingerprint_tree(Path(workspace))


@dataclass(slots=True)
class ManifestFields:
    """Inputs of one manifest row (pass a config object or individual keywords)."""

    session: str = ""
    turn: int = 0
    model: str = ""
    provider: str = ""
    security: str = ""
    workspace: Path | str = ""
    prompt: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    cost_cny: float = 0.0
    elapsed_s: float = 0.0
    tool_calls: int = 0
    messages: int = 0
    model_calls: int = 0
    memory_bank: str | None = None
    harness_sha: str | None = None
    error: str | None = None


def build_manifest(*, config: ManifestFields | None = None, **overrides: Any) -> dict[str, Any]:
    """One ledger row = one completed turn (``error`` set when the turn failed)."""
    f = coerce_config(ManifestFields, config, overrides, "build_manifest")
    entry = {
        "ts": round(time.time(), 3),
        "session": f.session,
        "turn": f.turn,
        "model": f.model,
        "security": f.security,
        "memory_bank": f.memory_bank,
        "prompt_sha256": prompt_digest(f.prompt),
        "harness_sha256": f.harness_sha or harness_digest(f.workspace),
        "commit": repo_commit(),
        "dirty": repo_dirty(),
        "python": platform.python_version(),
        "prompt_tokens": int(f.usage.get("prompt_tokens") or 0),
        "completion_tokens": int(f.usage.get("completion_tokens") or 0),
        "cache_read_tokens": int(f.usage.get("cache_read_tokens") or 0),
        "cost_cny": round(float(f.cost_cny or 0.0), 6),
        "elapsed_s": round(float(f.elapsed_s or 0.0), 3),
        "tool_calls": int(f.tool_calls or 0),
        "messages": int(f.messages or 0),
        "model_calls": int(f.model_calls or 0),
    }
    if f.provider:
        entry["provider"] = f.provider
    if f.error:
        entry["error"] = str(f.error)[:500]
    return entry


def record(output_dir: Path | str, entry: dict[str, Any]) -> None:
    """Append a manifest row to ``<output_dir>/ledger.jsonl`` (never raises)."""
    try:
        store.append_jsonl(Path(output_dir) / LEDGER_FILE, entry)
    except Exception:
        pass


def write_manifest(session_dir: Path | str, entry: dict[str, Any]) -> None:
    """Atomically refresh ``<session_dir>/manifest.json`` with the latest turn."""
    try:
        store.atomic_write_json(Path(session_dir) / MANIFEST_FILE, entry)
    except Exception:
        pass


def read_ledger(output_dir: Path | str) -> list[dict[str, Any]]:
    """Read all ledger rows for an output dir (tolerant of partial lines)."""
    path = Path(output_dir) / LEDGER_FILE
    if not path.is_file():
        return []
    return store.read_jsonl(path)


def summarize(rows: list[dict[str, Any]], *, sessions: int = 0) -> dict[str, Any]:
    """Aggregate ledger rows: totals + per-session stats."""
    per: dict[str, dict[str, Any]] = {}
    total = {
        "turns": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cache_read_tokens": 0,
        "cost_cny": 0.0,
        "tool_calls": 0,
        "model_calls": 0,
        "errors": 0,
    }
    for r in rows:
        key = str(r.get("session") or "?")
        s = per.setdefault(
            key,
            {
                "turns": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cache_read_tokens": 0,
                "cost_cny": 0.0,
                "tool_calls": 0,
                "model_calls": 0,
                "errors": 0,
                "model": r.get("model"),
                "last_ts": 0.0,
                "last_commit": r.get("commit"),
            },
        )
        s["turns"] += 1
        s["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
        s["completion_tokens"] += int(r.get("completion_tokens") or 0)
        s["cache_read_tokens"] += int(r.get("cache_read_tokens") or 0)
        s["cost_cny"] = round(s["cost_cny"] + float(r.get("cost_cny") or 0.0), 6)
        s["tool_calls"] += int(r.get("tool_calls") or 0)
        s["model_calls"] += int(r.get("model_calls") or 0)
        s["errors"] += 1 if r.get("error") else 0
        s["model"] = r.get("model") or s["model"]
        s["last_ts"] = max(float(s["last_ts"]), float(r.get("ts") or 0.0))
        s["last_commit"] = r.get("commit") or s["last_commit"]
        total["turns"] += 1
        total["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
        total["completion_tokens"] += int(r.get("completion_tokens") or 0)
        total["cache_read_tokens"] += int(r.get("cache_read_tokens") or 0)
        total["cost_cny"] = round(total["cost_cny"] + float(r.get("cost_cny") or 0.0), 6)
        total["tool_calls"] += int(r.get("tool_calls") or 0)
        total["model_calls"] += int(r.get("model_calls") or 0)
        total["errors"] += 1 if r.get("error") else 0
    ordered = dict(sorted(per.items(), key=lambda kv: kv[1]["last_ts"], reverse=True))
    return {"sessions": ordered, "total": total}


def json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, default=str)
