"""Stage-2 eval set v1: small auto-graded task set for harness optimisation.

Each task lives in ``<tasks_dir>/<task_id>/``:

    task.json   {"prompt": "...", "domain": "..."}
    files/...   input files copied into the rollout workspace
    check.py    ``python3 check.py <workspace>`` → one JSON line
                {"n_passed": int, "n_criteria": int, "all_pass": bool}

The harness is a minimal base tree (a plain system prompt, no skills/scripts);
``agent3 eval`` runs the base rollout per task so we can see whether the task
has headroom (i.e. the bare model fails some of them).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from harness2.core import tree
from harness2.core.spec import BenchPrompts, BenchSpec, ChannelSpec

from ..core.lsp_client import close_lsp_sessions
from ..core.substrate import DeepAgentsSubstrate, render_trajectory

BASE_PROMPT = (
    "You are an agent working in a workspace with file tools.\n\n"
    "Read the task files in the workspace root, do the work, and write the requested\n"
    "deliverable to `answer.txt` in the workspace root (unless the task says otherwise).\n"
)


#: Eval rollouts get file tools (+ memory tools when a bank is set) and nothing else: no web,
#: browser, A2A peers, MCP servers or cognition/world/workflow tools. A benchmark run must not
#: reach out to another agent or the internet — it makes the numbers incomparable and the runs
#: slow and expensive.
HERMETIC_TOOLS: dict[str, Any] = {
    "web": False,
    "browser": False,
    "vision": False,
    "tts": False,
    "stt": False,
    "video": False,
    "imagegen": False,
    "a2a_client": False,
    "mcp_servers": False,
    "cognition": False,
    "worldgraph": False,
    "workflow": False,
}


def _count_tool_calls(messages: list[Any], name: str) -> int:
    """Count tool calls named ``name`` in a rendered message list."""
    n = 0
    for m in messages:
        for tc in getattr(m, "tool_calls", None) or []:
            if isinstance(tc, dict):
                if tc.get("name") == name:
                    n += 1
            elif getattr(tc, "name", "") == name:
                n += 1
    return n


def _content_hashes(root: Path) -> dict[str, str]:
    """Short content hash per file staged into a rollout workspace."""
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            out[p.relative_to(root).as_posix()] = hashlib.sha1(
                p.read_bytes(), usedforsecurity=False
            ).hexdigest()[:16]
    return out


class Agent3EvalAdapter:
    """BenchmarkAdapter for the small auto-graded agent3 eval set."""

    # see Agent3LedgerAdapter.substrate: the harness2 protocol member is invariant
    substrate: Any

    def __init__(
        self,
        root: Path,
        tasks_dir: Path,
        model: Any = None,
        memory_bank: str | None = None,
        memory_autosave: bool = False,
        security: str = "standard",
        approver: Any = None,
        hermetic: bool = True,
        recursion_limit: int = 64,
        base_harness_dir: Path | None = None,
    ):
        self.root = Path(root)
        self.tasks_dir = Path(tasks_dir)
        self.memory_bank = memory_bank
        self.recursion_limit = recursion_limit
        # Seed the optimization baseline from a real harness tree (e.g. the production
        # ``self/``) instead of the minimal eval prompt, so base -> chosen edits describe the
        # prompt the agent actually runs and can be promoted without a merge conflict.
        self.base_harness_dir = Path(base_harness_dir) if base_harness_dir else None
        self.substrate = DeepAgentsSubstrate(
            model=model,
            memory_bank=memory_bank,
            memory_autosave=memory_autosave,
            security=security,
            approver=approver,
            **(HERMETIC_TOOLS if hermetic else {}),
        )
        self.total_usage = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cache_read_tokens": 0,
            "total_tokens": 0,
        }
        channel = ChannelSpec("openai", "local/deterministic")
        self.spec = BenchSpec(
            name="agent3-eval",
            runs_root=self.root / "runs",
            install_mode="deepagents",
            prompts=BenchPrompts(work="complete the task using the files in the workspace"),
            channels={"proposer": channel, "selector": channel},
            leak_globs=("check.py", "task.json"),
        )
        self.execution_count = 0
        self._write_base()

    # -- harness / task material ------------------------------------------------
    def base_harness(self) -> Path:
        return self.root / "base"

    def _write_base(self) -> None:
        surface = self.substrate.surface()
        if self.base_harness_dir is not None:
            base = tree.read_tree(surface, self.base_harness_dir)
            if not str(base.get("systemprompt.md", "")).strip():
                raise ValueError(
                    f"base harness {self.base_harness_dir} has no systemprompt.md on the surface"
                )
        else:
            base = dict.fromkeys(surface.always_on, "")
            base["systemprompt.md"] = BASE_PROMPT
        tree.write_tree(surface, base, self.base_harness(), stubs=False)

    def _task_dir(self, task_id: str) -> Path:
        return self.tasks_dir / task_id

    def _task_meta(self, task_id: str) -> dict:
        return json.loads((self._task_dir(task_id) / "task.json").read_text(encoding="utf-8"))

    # -- BenchmarkAdapter protocol ---------------------------------------------
    def tasks(self, split: str = "all") -> list[str]:
        return sorted(p.name for p in self.tasks_dir.iterdir() if (p / "task.json").is_file())

    def domain_of(self, task_id: str) -> str:
        return str(self._task_meta(task_id).get("domain") or "misc")

    def tier_of(self, task_id: str) -> str:
        """Difficulty tier from task.json (``easy`` when unset; ``hard`` / ``hidden`` …)."""
        return str(self._task_meta(task_id).get("tier") or "easy")

    def task_prompt(self, task_id: str) -> str:
        return str(self._task_meta(task_id)["prompt"])

    def task_files(self, task_id: str) -> Path:
        return self._task_dir(task_id) / "files"

    def validate_tree(self, tree: tree.Tree) -> None:
        return None

    def execute(
        self,
        task_id: str,
        harness_dir: Path | None,
        run_id: str,
        *,
        timeout: int | None = None,
    ) -> Path:
        self.execution_count += 1
        run_dir = self.root / "executions" / run_id
        ws = run_dir / "workspace"
        if ws.exists():
            shutil.rmtree(ws)
        run_dir.mkdir(parents=True, exist_ok=True)

        surface = self.substrate.surface()
        harness_tree = tree.read_tree(surface, harness_dir or self.base_harness())
        tree.write_tree(surface, harness_tree, ws, stubs=True)
        src = self.task_files(task_id)
        if src.is_dir():
            shutil.copytree(src, ws, dirs_exist_ok=True)
        # What the solver was handed (harness tree + task material); `deliverable_files` uses
        # this to report only what the rollout actually wrote or changed.
        initial = _content_hashes(ws)

        from ..infra import trace

        t0 = time.time()
        error = ""
        tok = trace.set_dir(run_dir)  # per-call spans land next to the rollout
        try:
            messages = self.substrate.run_agent(
                ws,
                self.task_prompt(task_id),
                timeout=timeout or 300,
                recursion_limit=self.recursion_limit,
            )
            error = self.substrate.last_error or ""
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            messages = []
        finally:
            try:
                trace.reset(tok)
            finally:
                close_lsp_sessions(ws)
        wall_s = round(time.time() - t0, 3)
        spans = trace.summarize(trace.read_spans(run_dir))
        usage = dict(self.substrate.last_usage or {})
        for k in self.total_usage:
            self.total_usage[k] += int(usage.get(k, 0))
        (run_dir / "trajectory.md").write_text(render_trajectory(messages), encoding="utf-8")
        answer = str(messages[-1].content) if messages else ""
        (run_dir / "answer.txt").write_text(answer, encoding="utf-8")
        from ..infra import ledger as _ledger

        (run_dir / "meta.json").write_text(
            json.dumps(
                {
                    "task": task_id,
                    "run_id": run_id,
                    # provenance: which code, which harness tree, which model produced this
                    "ts": round(t0, 3),
                    "model": self.substrate.model_name or None,
                    "commit": _ledger.repo_commit(),
                    "dirty": _ledger.repo_dirty(),
                    "harness_sha256": _ledger.tree_digest(harness_tree)[:32],
                    "wall_s": wall_s,
                    "usage": usage,
                    "memory_bank": self.memory_bank,
                    "memory_context": (self.substrate.last_memory_context or "")[:2000] or None,
                    "memory_recall_calls": _count_tool_calls(messages, "memory_recall"),
                    "memory_save_calls": _count_tool_calls(messages, "memory_save"),
                    "llm_calls": spans["llm_calls"],
                    "tool_call_spans": spans["tool_calls"],
                    "llm_ms": spans["llm_ms"],
                    "tool_ms": spans["tool_ms"],
                    "prompt_tokens": spans["prompt_tokens"],
                    "completion_tokens": spans["completion_tokens"],
                    "cache_read_tokens": spans["cache_read_tokens"],
                    "cost_cny": spans["cost_cny"],
                    "harness": str(harness_dir) if harness_dir else None,
                    "error": error or None,
                    "initial": initial,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return run_dir

    def delivered(self, run_dir: Path) -> bool:
        ws = Path(run_dir) / "workspace"
        return (ws / "answer.txt").is_file() or (Path(run_dir) / "answer.txt").is_file()

    def trajectory(self, run_dir: Path, *, obs_trunc: int) -> str:
        return (Path(run_dir) / "trajectory.md").read_text(encoding="utf-8")[:obs_trunc]

    def deliverable_text(self, run_dir: Path) -> str:
        ws_answer = Path(run_dir) / "workspace" / "answer.txt"
        if ws_answer.is_file():
            return ws_answer.read_text(encoding="utf-8")
        return (Path(run_dir) / "answer.txt").read_text(encoding="utf-8")

    def deliverable_files(self, run_dir: Path) -> dict[str, str]:
        """The files the rollout produced: everything it wrote, plus inputs it edited.

        Files staged into the workspace and left byte-identical (the harness tree, the task's
        source material) are not artifacts of the run — listing them buried the real answer
        under a dozen unchanged harness files in the proposer's evidence tree.
        """
        out = {"answer.txt": self.deliverable_text(run_dir)}
        ws = Path(run_dir) / "workspace"
        try:
            meta = json.loads((Path(run_dir) / "meta.json").read_text(encoding="utf-8"))
            initial = dict(meta.get("initial") or {})
        except (OSError, ValueError):
            initial = {}
        for p in sorted(ws.rglob("*")):
            if p.is_file() and p.suffix in {".py", ".json", ".txt", ".md", ".csv"}:
                rel = p.relative_to(ws).as_posix()
                if rel in out or rel.startswith("skills/") or rel.startswith("scripts/"):
                    continue
                try:
                    if (
                        initial.get(rel)
                        == (hashlib.sha1(p.read_bytes(), usedforsecurity=False).hexdigest()[:16])
                    ):
                        continue
                    out[rel] = p.read_text(encoding="utf-8")[:4000]
                except OSError:
                    continue
        return out

    def candidate_gate(self, harness_dir: Path) -> dict | None:
        """Dry-run promoting a candidate harness into the production ``self/`` tree.

        Read by the harness2 schedule at the selection stage: a candidate whose edits
        could never be promoted (a ``prompt-check`` violation, a merge conflict against
        the live prompt) is dropped from the pool *before* the selector is called, so the
        loop stops paying for a winner it cannot adopt.  ``None`` = no gate configured.
        """
        from ..core import promote as promote_mod
        from ..infra import config

        if not self.base_harness_dir:
            return None
        target = config.REPO_ROOT / "self"
        if not target.is_dir():
            return None
        return promote_mod.preview(
            self.substrate.surface(), self.base_harness(), harness_dir, target
        )

    def score(self, run_dir: Path, task_id: str) -> dict | None:
        check = self._task_dir(task_id) / "check.py"
        if not check.is_file():
            return None
        try:
            p = subprocess.run(
                ["python3", str(check), str(Path(run_dir) / "workspace")],
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
        except Exception:
            return None
        for raw in reversed(p.stdout.strip().splitlines()):
            line = raw.strip()
            if line.startswith("{"):
                try:
                    d = json.loads(line)
                    d.setdefault("n_criteria", 1)
                    d["n_passed"] = int(d.get("n_passed", 0))
                    d["all_pass"] = bool(d.get("all_pass", d["n_passed"] >= d["n_criteria"]))
                    return d
                except Exception:  # noqa: S112  (non-JSON line: keep looking)
                    continue
        return None
