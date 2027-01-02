"""Lightweight project-wide code outline (repo map) without external deps.

Python files are parsed with ``ast`` for classes/functions/methods; other common
languages use conservative line regexes.  The tool is read-only and bounded by
file count/size so it can safely run in an agent turn.
"""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from typing import Any

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    "target",
    ".next",
    "vendor",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
}
CODE_SUFFIXES = {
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
    ".php",
    ".rb",
    ".swift",
    ".vue",
    ".svelte",
}
MAX_FILES = 600
MAX_FILE_BYTES = 300_000
MAX_SYMBOLS_PER_FILE = 80

_RE_PATTERNS: dict[str, list[tuple[re.Pattern[str], str]]] = {
    "js": [
        (
            re.compile(
                r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)"
            ),
            "function",
        ),
        (
            re.compile(
                r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)"
            ),
            "class",
        ),
        (re.compile(r"^\s*(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)"), "interface"),
        (re.compile(r"^\s*(?:export\s+)?type\s+([A-Za-z_$][\w$]*)\s*="), "type"),
        (
            re.compile(
                r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)"
            ),
            "const",
        ),
    ],
    "go": [
        (re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\("), "func"),
        (re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+(?:struct|interface)\b"), "type"),
    ],
    "rust": [
        (re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)"), "fn"),
        (
            re.compile(
                r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|union|mod)\s+([A-Za-z_]\w*)"
            ),
            "type",
        ),
        (re.compile(r"^\s*impl(?:<[^>]*>)?\s+([^\s{]+)"), "impl"),
    ],
    "c": [
        (re.compile(r"^\s*(?:class|struct|enum|union|namespace)\s+([A-Za-z_]\w*)"), "type"),
    ],
}


def _line_of(node: ast.AST) -> int:
    return int(getattr(node, "lineno", 0) or 0)


def _python_symbols(text: str) -> list[tuple[int, int, str, str]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    out: list[tuple[int, int, str, str]] = []

    def walk(body: list[ast.stmt], depth: int) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append((_line_of(node), depth, node.name, "def"))
                walk(node.body, depth + 1)
            elif isinstance(node, ast.ClassDef):
                out.append((_line_of(node), depth, node.name, "class"))
                walk(node.body, depth + 1)

    walk(tree.body, 0)
    return out


def _suffix_family(suffix: str) -> str:
    if suffix in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte"}:
        return "js"
    if suffix == ".go":
        return "go"
    if suffix == ".rs":
        return "rust"
    return "c"


def _generic_symbols(text: str, suffix: str) -> list[tuple[int, int, str, str]]:
    family = _suffix_family(suffix)
    patterns = _RE_PATTERNS.get(family, _RE_PATTERNS["c"])
    out: list[tuple[int, int, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        code = line.split("//", 1)[0]
        for regex, kind in patterns:
            m = regex.match(code)
            if m:
                out.append((lineno, 0, m.group(1), kind))
                break
    return out


def _iter_files(ws: Path) -> list[Path]:
    files: list[Path] = []
    for root, dirs, names in os.walk(ws):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            p = Path(root) / name
            try:
                if p.is_symlink() or not p.is_file():
                    continue
                if p.suffix.lower() not in CODE_SUFFIXES:
                    continue
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            files.append(p)
            if len(files) >= MAX_FILES:
                return files
    return files


def collect_repo_symbols(workspace: str | Path) -> list[dict[str, Any]]:
    ws = Path(workspace)
    if not ws.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in _iter_files(ws):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        suffix = p.suffix.lower()
        syms = (
            _python_symbols(text) if suffix in {".py", ".pyi"} else _generic_symbols(text, suffix)
        )
        if not syms:
            continue
        try:
            rel = str(p.relative_to(ws))
        except ValueError:
            rel = str(p)
        for lineno, depth, name, kind in syms[:MAX_SYMBOLS_PER_FILE]:
            out.append(
                {
                    "file": rel,
                    "line": lineno,
                    "depth": depth,
                    "name": name,
                    "kind": kind,
                }
            )
    return out


def build_repo_map(
    workspace: str | Path, query: str = "", limit: int = 80, *, max_files: int = 600
) -> str:
    """Return a compact symbol outline, optionally filtered by a case-insensitive query."""
    ws = Path(workspace)
    syms = collect_repo_symbols(ws)
    q = (query or "").strip().lower()
    if q:
        syms = [s for s in syms if q in s["name"].lower() or q in s["file"].lower()]
    total = len(syms)
    lim = max(1, min(int(limit), 300))
    shown = syms[:lim]
    if not shown:
        return f"repo_map: no symbols found{' for ' + repr(query) if q else ''}"
    lines = [f"repo_map: {len(shown)}/{total} symbol(s)" + (f" matching {query!r}" if q else "")]
    current = ""
    for s in shown:
        if s["file"] != current:
            current = s["file"]
            lines.append(current)
        indent = "  " * (int(s["depth"]) + 1)
        lines.append(f"{indent}L{s['line']} {s['kind']} {s['name']}")
    if total > len(shown):
        lines.append(f"... ({total - len(shown)} more; narrow with query or raise limit)")
    return "\n".join(lines)
