"""Coding-context awareness: project instructions, managers, verify commands, git state.

Mirrors Hermes' ``agent/coding_context.py`` (prompt-only posture for now):

* detects a code workspace from project markers, agent instruction files, or a git
  repo containing source files;
* loads ``AGENTS.md`` / ``CLAUDE.md`` / ``.cursorrules`` from the workspace root
  (bounded, 6k chars per file / 12k total);
* infers the package manager from lockfiles and extracts verify commands from
  ``package.json`` scripts + ``Makefile`` targets (and standard Python/Go/Rust
  commands when the manifest exists);
* probes git branch/dirty state (2s timeout, never fails the turn).

The result is a markdown block appended to the system prompt
(``## Coding workspace context``). Read-only; never modifies the workspace.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

PROJECT_MARKERS = (
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "package.json",
    "tsconfig.json",
    "go.mod",
    "Cargo.toml",
    "Makefile",
    "Dockerfile",
    "pom.xml",
    "build.gradle",
    "Gemfile",
    "composer.json",
)
CONTEXT_FILES = ("AGENTS.md", "CLAUDE.md", ".cursorrules")
CODE_EXTS = {
    ".py",
    ".pyi",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".c",
    ".h",
    ".cc",
    ".cpp",
    ".hpp",
    ".cs",
    ".rb",
    ".php",
    ".swift",
    ".sh",
    ".sql",
    ".vue",
    ".svelte",
    ".lua",
}
SCAN_SKIP = {
    ".git",
    "node_modules",
    "venv",
    ".venv",
    "__pycache__",
    "dist",
    "build",
    "target",
    ".next",
    "vendor",
}
SCAN_MAX = 500
MAX_FILE_CHARS = 6000
MAX_TOTAL_CHARS = 12000
VERIFY_KEYS = ("test", "tests", "lint", "typecheck", "check", "build", "fmt", "format")
PY_LOCK = (("uv.lock", "uv"), ("poetry.lock", "poetry"), ("Pipfile.lock", "pipenv"))
JS_LOCK = (
    ("pnpm-lock.yaml", "pnpm"),
    ("bun.lockb", "bun"),
    ("bun.lock", "bun"),
    ("yarn.lock", "yarn"),
    ("package-lock.json", "npm"),
)


def _read_bounded(path: Path, limit: int = MAX_FILE_CHARS) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if len(text) > limit:
        return text[:limit].rstrip() + "\n… (truncated)"
    return text


def _has_code_files(ws: Path) -> bool:
    seen = 0
    try:
        for p in ws.rglob("*"):
            if any(part in SCAN_SKIP for part in p.parts):
                continue
            seen += 1
            if seen > SCAN_MAX:
                break
            if p.is_file() and p.suffix.lower() in CODE_EXTS:
                return True
    except OSError:
        return False
    return False


def _package_manager(ws: Path) -> str:
    for name, mgr in PY_LOCK:
        if (ws / name).is_file():
            return mgr
    for name, mgr in JS_LOCK:
        if (ws / name).is_file():
            return mgr
    if (ws / "pyproject.toml").is_file() or (ws / "requirements.txt").is_file():
        return "pip"
    if (ws / "Cargo.toml").is_file():
        return "cargo"
    if (ws / "go.mod").is_file():
        return "go"
    return ""


def _verify_commands(ws: Path) -> list[str]:
    cmds: list[str] = []

    def add(cmd: str) -> None:
        if cmd and len(cmds) < 8 and cmd not in cmds:
            cmds.append(cmd)

    pkg = ws / "package.json"
    if pkg.is_file():
        try:
            scripts = (json.loads(pkg.read_text(encoding="utf-8")) or {}).get("scripts") or {}
        except (OSError, ValueError):
            scripts = {}
        mgr = ""
        for name, m in JS_LOCK:
            if (ws / name).is_file():
                mgr = m
                break
        mgr = mgr or "npm"
        for key in VERIFY_KEYS:
            if isinstance(scripts, dict) and key in scripts:
                add(
                    f"{mgr} run {key}"
                    if mgr != "npm"
                    else "npm test"
                    if key == "test"
                    else f"npm run {key}"
                )
    makefile = ws / "Makefile"
    if makefile.is_file():
        text = _read_bounded(makefile, 40_000)
        for target in VERIFY_KEYS:
            if re.search(rf"^{re.escape(target)}\s*:", text, re.M):
                add(f"make {target}")
    if (
        (ws / "pyproject.toml").is_file()
        or (ws / "setup.py").is_file()
        or (ws / "setup.cfg").is_file()
    ):
        text = (
            _read_bounded(ws / "pyproject.toml", 40_000)
            if (ws / "pyproject.toml").is_file()
            else ""
        )
        if "[tool.pytest" in text or (ws / "tests").is_dir():
            add("python -m pytest -q")
        if "[tool.ruff" in text or (ws / "ruff.toml").is_file() or (ws / ".ruff.toml").is_file():
            add("ruff check .")
    if (ws / "go.mod").is_file():
        add("go test ./...")
    if (ws / "Cargo.toml").is_file():
        add("cargo test")
    return cmds


def run_verify(workspace: Path | str, command: str = "", timeout: float = 120.0) -> dict[str, Any]:
    """Run one detected verify command in ``workspace`` with bounded output/time.

    ``command`` must be empty (pick the first detected command) or one of the
    commands detected from project manifests.  Never accepts arbitrary shell.
    """
    ws = Path(workspace)
    info = collect_coding_context(ws)
    commands = list((info or {}).get("verify_commands") or [])
    if not commands:
        return {"ok": False, "error": "no verify commands detected in this workspace"}
    chosen = command.strip() or commands[0]
    if chosen not in commands:
        return {
            "ok": False,
            "error": f"command not allowed; discovered verify commands: {commands}",
        }
    tout = max(1.0, min(float(timeout), 300.0))
    try:
        r = subprocess.run(  # noqa: S602 - chosen is strictly from detected verify_commands
            chosen,
            cwd=str(ws),
            shell=True,
            capture_output=True,
            text=True,
            timeout=tout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        out = ((exc.stdout or "") + (exc.stderr or "")) if isinstance(exc.stdout, str) else ""
        return {
            "ok": False,
            "command": chosen,
            "returncode": None,
            "error": f"timed out after {tout:g}s",
            "output": out[:4000],
            "truncated": len(out) > 4000,
        }
    except OSError as exc:
        return {"ok": False, "command": chosen, "error": str(exc)}
    out = "\n".join(x for x in (r.stdout or "", r.stderr or "") if x).strip()
    return {
        "ok": r.returncode == 0,
        "command": chosen,
        "returncode": r.returncode,
        "output": out[:4000],
        "truncated": len(out) > 4000,
    }


def _git_state(ws: Path) -> str:
    if not (ws / ".git").exists():
        return ""
    try:
        r = subprocess.run(
            ["git", "-C", str(ws), "status", "--short", "--branch"],
            capture_output=True,
            text=True,
            timeout=2.5,
            check=False,
        )
    except Exception:
        return ""
    if r.returncode != 0:
        return ""
    lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
    if not lines:
        return ""
    head = lines[0]
    dirty = max(0, len(lines) - 1)
    return f"{head}" + (f" · {dirty} dirty file(s)" if dirty else " · clean")


def collect_coding_context(workspace: Path | str) -> dict[str, Any] | None:
    """Inspect the workspace; returns a dict when it looks like a code project, else None."""
    ws = Path(workspace)
    if not ws.is_dir():
        return None
    markers = [m for m in PROJECT_MARKERS if (ws / m).is_file()]
    context_files = [c for c in CONTEXT_FILES if (ws / c).is_file()]
    has_git = (ws / ".git").exists()
    has_code = bool(has_git and _has_code_files(ws)) or _has_code_files(ws)
    if not (markers or context_files or has_git):
        return None
    # skill-only workspaces (markdown/scripts) without a manifest/context file aren't code projects
    if not markers and not context_files and not has_code:
        return None
    contents: list[tuple[str, str]] = []
    budget = MAX_TOTAL_CHARS
    for name in context_files:
        text = _read_bounded(ws / name)
        if not text.strip():
            continue
        if len(text) > budget:
            text = text[:budget].rstrip() + "\n… (truncated)"
        budget -= len(text)
        if budget <= 0:
            break
        contents.append((name, text))
    return {
        "workspace": str(ws),
        "markers": markers,
        "context_files": contents,
        "package_manager": _package_manager(ws),
        "verify_commands": _verify_commands(ws),
        "git": _git_state(ws),
        "has_git": has_git,
        "has_code": has_code,
    }


def render_coding_context(info: dict[str, Any] | None) -> str:
    """Markdown prompt block from ``collect_coding_context`` ('' when not a code project)."""
    if not info:
        return ""
    lines = ["## Coding workspace context", f"Workspace: `{info.get('workspace', '')}`"]
    if info.get("markers"):
        lines.append("Project files: " + ", ".join(f"`{m}`" for m in info["markers"]))
    if info.get("package_manager"):
        lines.append(f"Package manager: `{info['package_manager']}`")
    cmds = info.get("verify_commands") or []
    if cmds:
        lines.append("Verify commands (run after edits when relevant):")
        lines.extend(f"- `{c}`" for c in cmds)
    if info.get("git"):
        lines.append(f"Git: {info['git']}")
    for name, text in info.get("context_files") or []:
        lines.append("")
        lines.append(f"### Project instructions ({name})")
        lines.append(text.strip())
    lines.append("")
    lines.append(
        "Follow the project's documented conventions; prefer the verify commands above over guessing."
    )
    return "\n".join(lines)
