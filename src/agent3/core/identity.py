"""Identity files — optional ``SOUL.md`` / ``USER.md`` / ``MEMORY.md`` from the harness tree.

Hermes keeps a stable persona (SOUL.md), a profile of the user (USER.md) and standing notes
(MEMORY.md) in the system prompt of every turn.  agent³'s harness editor (Harness²) optimises
task files (systemprompt / guardrails / skills / scripts), so identity is deliberately NOT part
of that editable surface: these files are read from the workspace when present and prepended
verbatim, so the optimiser cannot rewrite who the agent is by accident.

Long-term episodic memory stays in Hindsight (``memory_recall`` / ``memory_save``); these files
are stable identity / standing conventions, injected every turn.
"""

from __future__ import annotations

from pathlib import Path

#: file name → heading used when prepending into the system prompt
IDENTITY_FILES: tuple[tuple[str, str], ...] = (
    ("SOUL.md", "Identity / soul"),
    ("PERSONALITY.md", "Personality override"),
    ("USER.md", "About the user"),
    ("MEMORY.md", "Standing notes"),
)

#: hard cap for the whole identity block (protects the prompt budget from a runaway file)
MAX_IDENTITY_CHARS = 12_000


def identity_block(tree_dir: Path | str, *, max_chars: int = MAX_IDENTITY_CHARS) -> str:
    """Concatenate existing identity files from ``tree_dir``; '' when none exist (never raises)."""
    root = Path(tree_dir)
    parts: list[str] = []
    for filename, label in IDENTITY_FILES:
        p = root / filename
        try:
            if not p.is_file():
                continue
            text = p.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if text:
            parts.append(f"# {label} ({filename})\n\n{text}")
    if not parts:
        return ""
    block = "\n\n".join(parts)
    if len(block) > max_chars:
        block = block[: max(0, max_chars - 24)].rstrip() + "\n…(identity truncated)"
    return block
