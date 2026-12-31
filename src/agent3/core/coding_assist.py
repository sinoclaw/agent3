"""Coding-assist middleware: post-write lint + read tracking / stale-write guard.

Mirrors Hermes' ``file_operations_lint`` and ``file_tools_read_tracking`` tiers in a
small, dependency-free LangChain agent middleware:

* after a successful ``write_file`` / ``edit_file`` / ``patch`` the written file is
  syntax-checked in-process (``.py`` ``.json`` ``.yaml/.yml`` ``.toml``) and any
  errors are appended to the tool result (the model sees them immediately);
* ``edit_file`` / ``patch`` on an existing file requires that file to have been
  read first in this agent session (``read_file`` records mtime+size);
* a write/edit is refused when the file changed on disk since it was read
  (stale-write guard).

Env switches (for tests / debugging): ``AGENT3_CODE_GUARDS=off`` disables the
read/stale guards; ``AGENT3_CODE_LINT=off`` disables post-write lint.
"""

from __future__ import annotations

import ast
import json
import logging
import os
import tomllib
from pathlib import Path
from typing import Any

log = logging.getLogger("agent3.coding")

LINT_EXTS = {".py", ".json", ".yaml", ".yml", ".toml"}


def _env_on(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "off", "false", "no")


def lint_text(path: str | Path, content: str) -> list[str]:
    """In-process syntax lint for common text formats; returns list of messages."""
    ext = Path(str(path)).suffix.lower()
    if ext not in LINT_EXTS:
        return []
    try:
        if ext == ".py":
            ast.parse(content)
        elif ext == ".json":
            json.loads(content)
        elif ext == ".toml":
            tomllib.loads(content)
        elif ext in (".yaml", ".yml"):
            try:
                import yaml
            except Exception:  # noqa: BLE001  (optional dependency)
                return []
            yaml.safe_load(content)
    except SyntaxError as exc:
        return [f"syntax error line {exc.lineno}: {exc.msg}"]
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        line = getattr(exc, "lineno", None)
        if line:
            return [f"syntax error line {line}: {msg}"]
        return [f"syntax error: {msg}"]
    return []


def lint_file(path: str | Path) -> list[str]:
    p = Path(path)
    try:
        content = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return lint_text(p, content)


def _resolve(workspace: Path, raw: Any) -> Path | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    root = workspace.resolve()
    text = raw.strip()
    # deepagents virtual paths: "/x.py" means <workspace>/x.py
    if text.startswith("/"):
        candidate = (root / text.lstrip("/")).resolve()
    else:
        candidate = (root / text).resolve()
    return candidate


def _stat_key(p: Path) -> tuple[int, int] | None:
    try:
        st = p.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


def make_coding_assist_middleware(workspace: Path | str):  # noqa: ANN201
    """AgentMiddleware: read tracking + stale-write guard + post-write lint."""
    from langchain.agents.middleware.types import AgentMiddleware
    from langchain_core.messages import ToolMessage

    ws = Path(workspace)

    class CodingAssistMiddleware(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__()
            self.tools = []
            self.seen: dict[str, tuple[int, int]] = {}
            self.guards = _env_on("AGENT3_CODE_GUARDS", True)
            self.lint = _env_on("AGENT3_CODE_LINT", True)

        @staticmethod
        def _err(tool_name: str, tool_call_id: str, text: str) -> ToolMessage:
            return ToolMessage(
                content=text, tool_call_id=tool_call_id, name=tool_name, status="error"
            )

        def wrap_tool_call(self, request, handler):  # noqa: ANN001, ANN202
            tool_call = request.tool_call
            name = tool_call.get("name", "")
            args = tool_call.get("args") or {}
            path = _resolve(ws, args.get("file_path"))
            key = str(path) if path is not None else ""

            if self.guards and name in ("write_file", "edit_file", "patch") and path is not None:
                current = _stat_key(path) if path.is_file() else None
                tracked = self.seen.get(key)
                if current is not None:
                    if tracked is None:
                        try:
                            from ..infra import obs

                            obs.record("code_guard_block", tool=name, reason="unread", path=key)
                        except Exception:  # noqa: BLE001
                            pass
                        return self._err(
                            name,
                            tool_call.get("id", ""),
                            f"Blocked by agent3 coding guard: {args.get('file_path')} already exists "
                            "but has not been read in this session. Call read_file first, then "
                            "edit/write it (or create a new file).",
                        )
                    if tracked != current:
                        try:
                            from ..infra import obs

                            obs.record("code_guard_block", tool=name, reason="stale", path=key)
                        except Exception:  # noqa: BLE001
                            pass
                        return self._err(
                            name,
                            tool_call.get("id", ""),
                            f"Blocked by agent3 coding guard: {args.get('file_path')} changed on "
                            "disk since it was read. Call read_file again before editing.",
                        )

            result = handler(request)
            if getattr(result, "status", "success") == "error":
                return result

            if name == "read_file" and path is not None:
                st = _stat_key(path)
                if st is not None:
                    self.seen[key] = st
                return result

            if name in ("write_file", "edit_file", "patch") and path is not None:
                st = _stat_key(path)
                if st is not None:
                    self.seen[key] = st
                if self.lint:
                    issues = lint_file(path)
                    if issues and isinstance(getattr(result, "content", None), str):
                        text = "\n".join(f"- {i}" for i in issues)
                        note = (
                            f"\n\n[agent3 lint] {args.get('file_path')} written with errors:\n{text}\n"
                            "Fix these before continuing."
                        )
                        try:
                            result.content = str(result.content) + note
                        except Exception:  # noqa: BLE001
                            pass
                        try:
                            from ..infra import obs

                            obs.record(
                                "code_lint", path=key, ok=False, errors=issues[:5]
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    elif path.suffix.lower() in LINT_EXTS:
                        try:
                            from ..infra import obs

                            obs.record("code_lint", path=key, ok=True, errors=[])
                        except Exception:  # noqa: BLE001
                            pass
            return result

    return CodingAssistMiddleware()
