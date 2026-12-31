"""``patch`` — fuzzy text replacement tool (Hermes-style patch).

deepagents' ``edit_file`` requires an exact, unique ``old_string``.  This tool
adds tolerant matching for real-world model edits:

1. exact substring match
2. trailing-whitespace-insensitive line match
3. indentation-insensitive line match (each line compared after ``strip()``)

Writes are atomic and preserve the file's existing permission bits.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

MAX_FILE_BYTES = 2 * 1024 * 1024


def _resolve(workspace: Path, raw: str) -> Path:
    root = workspace.resolve()
    text = str(raw or "").strip()
    p = (root / text.lstrip("/")) if text.startswith("/") else (root / text)
    resolved = p.resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError(f"path escapes the workspace: {raw!r}")
    return resolved


def patch_text(
    content: str, old_string: str, new_string: str, *, replace_all: bool = False
) -> tuple[str, str]:
    """Apply one edit; returns (new_content, strategy). Raises ValueError if not applicable."""
    if not old_string:
        raise ValueError("old_string cannot be empty")
    if old_string == new_string:
        raise ValueError("old_string and new_string are identical")
    count = content.count(old_string)
    if count:
        if count > 1 and not replace_all:
            raise ValueError(
                f"old_string matches {count} times; provide more context or replace_all=True"
            )
        return content.replace(old_string, new_string, -1 if replace_all else 1), "exact"

    lines = content.splitlines(keepends=True)
    old_lines = old_string.splitlines()
    if old_lines:
        strategies = (
            ("fuzzy-whitespace", lambda a, b: a.rstrip() == b.rstrip()),
            ("fuzzy-indent", lambda a, b: a.strip() == b.strip()),
        )
        for strategy, eq in strategies:
            matches: list[int] = []
            width = len(old_lines)
            for i in range(0, len(lines) - width + 1):
                block = [ln.rstrip("\n") for ln in lines[i : i + width]]
                if all(eq(block[k], old_lines[k]) for k in range(width)):
                    matches.append(i)
            if not matches:
                continue
            if len(matches) > 1 and not replace_all:
                raise ValueError(
                    f"old_string fuzzy-matches {len(matches)} times; provide more context"
                )
            new_lines = new_string.splitlines(keepends=True)
            # keep the file shape: if the replaced block's last line ended with a
            # newline, the replacement must too (else the next line gets glued on
            # and the file loses its trailing newline).
            if (
                new_lines
                and not new_lines[-1].endswith("\n")
                and lines[matches[0] + width - 1].endswith("\n")
            ):
                new_lines[-1] += "\n"
            targets = matches if replace_all else matches[:1]
            for idx in reversed(targets):
                lines[idx : idx + width] = new_lines
            return "".join(lines), strategy
    raise ValueError(
        "old_string not found (tried exact, trailing-whitespace, indentation-tolerant matching)"
    )


def patch_file(
    workspace: Path | str,
    file_path: str,
    old_string: str,
    new_string: str,
    *,
    replace_all: bool = False,
) -> dict[str, Any]:
    path = _resolve(Path(workspace), file_path)
    if not path.is_file():
        raise ValueError(f"file not found: {file_path}")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"file too large to patch (> {MAX_FILE_BYTES} bytes): {file_path}")
    mode = 0o644
    try:
        mode = path.stat().st_mode & 0o777
    except OSError:
        pass
    content = path.read_text(encoding="utf-8")
    updated, strategy = patch_text(content, old_string, new_string, replace_all=replace_all)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(updated)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return {
        "path": str(path),
        "strategy": strategy,
        "replacements": updated.count(new_string) if new_string else 0,
        "bytes": len(updated.encode("utf-8")),
    }


def make_patch_tool(workspace: Path | str) -> Any:
    """LangChain tool ``patch(file_path, old_string, new_string, replace_all=False)``."""
    from langchain_core.tools import tool

    ws = Path(workspace)

    @tool
    def patch(file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> str:
        """Fuzzy edit a file: replace old_string with new_string. Tolerates trailing-whitespace and indentation differences; old_string must be unique unless replace_all=True. Read the file first."""
        try:
            res = patch_file(ws, file_path, old_string, new_string, replace_all=bool(replace_all))
        except Exception as exc:
            return f"error: {type(exc).__name__}: {exc}"
        return f"patched {file_path} ({res['strategy']}) -> {res['path']}"

    return patch
