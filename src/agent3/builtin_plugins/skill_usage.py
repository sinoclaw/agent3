"""Track skill reads (read_file on skills/<name>/SKILL.md) into .usage.json."""

from __future__ import annotations

import re

_SKILL_READ_RE = re.compile(r"(?:^|/)([A-Za-z0-9][A-Za-z0-9_-]{0,63})/SKILL\.md$")


def _record_from_payload(payload: dict) -> None:
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return
    raw_path = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("file") or ""
    path = str(raw_path).replace("\\", "/")
    match = _SKILL_READ_RE.search(path)
    if not match:
        return
    name = match.group(1)
    try:
        from agent3.core.skills import record_skill_use
        from agent3.infra.config import user_skills_dir

        record_skill_use(user_skills_dir(), name)
    except Exception:
        return


def register(api) -> None:
    api.on("PostToolUse", _record_from_payload, matcher="read_file")
