"""DeepAgentsSubstrate — Harness²'s Substrate protocol on LangChain deepagents.

Stage-0 scope: deterministic execution via :class:`ScriptedHarnessModel` (no API
cost).  A real model swaps in by passing ``model=`` to :func:`build_agent`.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harness2.substrate.base import Install
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from .surface import DEEPAGENTS_SURFACE

MAX_PLUGIN_PROMPT_CHARS = 12000
MAX_AUTO_LOAD_CHARS = 12000

_RUN_LINE = re.compile(r"^RUN:\s*(.+)$", re.M)
_DEFAULT_COMMAND = "python3 scripts/summarize.py ledger.csv"

#: transient workspace dirs that must not affect harness fingerprints or checkpoints
WORKSPACE_IGNORE_PATTERNS = (
    "__pycache__",
    "*.pyc",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "pytest-of-*",
)
_EPHEMERAL_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}


def is_ephemeral_workspace_rel(rel: Path) -> bool:
    """True for pytest/cache artifacts that churn every turn but are not harness edits."""
    return (
        any(part in _EPHEMERAL_DIRS or part.startswith("pytest-of-") for part in rel.parts)
        or rel.suffix == ".pyc"
    )


def compose_system_prompt(tree_dir: Path) -> str:
    """Join the identity files + always-on harness files into one system prompt."""
    from .identity import identity_block

    parts: list[str] = []
    ident = identity_block(tree_dir)
    if ident:
        parts.append(ident)
    for name in DEEPAGENTS_SURFACE.always_on:
        p = Path(tree_dir) / name
        if p.is_file():
            text = p.read_text(encoding="utf-8").strip()
            if text:
                parts.append(text)
    return "\n\n".join(parts)


def fingerprint_tree(tree_dir: Path) -> str:
    """sha256 over the editable files of a harness tree (sorted rel path + bytes)."""
    h = hashlib.sha256()
    root = Path(tree_dir)
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if is_ephemeral_workspace_rel(rel):
            continue
        h.update(str(rel).encode())
        h.update(b"\0")
        h.update(p.read_bytes())
    return h.hexdigest()


class ScriptedHarnessModel(BaseChatModel):
    """Deterministic stand-in for a chat model (stage-0 only, zero API cost).

    Reads a ``RUN: <command>`` line from the harness system prompt, calls the
    ``execute`` tool with it, then reports the ``Total:`` line from the tool
    result.  This exercises the real deepagents tool loop without a model.
    """

    @property
    def _llm_type(self) -> str:
        return "agent3-scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        system = next((str(m.content) for m in messages if getattr(m, "type", "") == "system"), "")
        m = _RUN_LINE.search(system)
        command = m.group(1).strip() if m else _DEFAULT_COMMAND

        tool_msgs = [m for m in messages if getattr(m, "type", "") == "tool"]
        if not tool_msgs:
            msg = AIMessage(
                content="",
                tool_calls=[{"name": "execute", "args": {"command": command}, "id": "call_1"}],
            )
        else:
            out = str(tool_msgs[-1].content)
            answer = ""
            for line in reversed(out.splitlines()):
                s = line.strip()
                if s.startswith("Total:"):
                    answer = s
                    break
            msg = AIMessage(content=answer or out.strip()[-500:])
        return ChatResult(generations=[ChatGeneration(message=msg)])


def shell_env() -> dict[str, str]:
    """Environment for shell commands (LocalShellBackend defaults to an EMPTY env).

    Put the running interpreter's bin dir first on PATH and add the vendored
    harness2 to PYTHONPATH, so ``python -m pytest /data/agent3/tests`` works.
    """
    import os
    import sys

    repo = Path(__file__).resolve().parents[3]  # src/agent3/core/substrate.py → repo root
    venv_bin = str(Path(sys.executable).parent)
    path = ":".join(
        [venv_bin, "/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin"]
    )
    env = {
        "PATH": path,
        "HOME": os.environ.get("HOME", "/root"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": "C.UTF-8",
    }
    harness2 = repo / "third_party" / "harness2"
    if harness2.is_dir():
        env["PYTHONPATH"] = str(harness2)
    return env


def _install_skills_index_limit() -> None:
    """Wrap deepagents SkillsMiddleware.format_skills_list to honor skills.index_desc_limit."""
    try:
        from deepagents.middleware.skills import SkillsMiddleware
    except Exception:
        return
    current = SkillsMiddleware.format_skills_list
    if getattr(current, "_agent3_desc_limit", False):
        return

    def format_skills_list(self: Any, skills: list[Any]) -> str:
        from ..infra import config

        limit = config.skill_index_desc_limit()
        clipped = [
            {**skill, "description": str(skill.get("description", ""))[:limit]} for skill in skills
        ]
        return current(self, clipped)

    format_skills_list._agent3_desc_limit = True  # type: ignore[attr-defined]
    SkillsMiddleware.format_skills_list = format_skills_list


def build_agent_with_prompt(
    workspace: Path,
    system_prompt: str,
    model: Any | None = None,
    skills: list[str] | None = None,
    tools: list[Any] | None = None,
    middleware: list[Any] | None = None,
    backend: Any | None = None,
    subagents: list[dict[str, Any]] | None = None,
    checkpointer: Any | None = None,
) -> Any:
    """Create a deepagents agent with an explicit system prompt (proposer sessions)."""
    from deepagents import create_deep_agent
    from deepagents.backends.local_shell import LocalShellBackend

    _install_skills_index_limit()
    if backend is None:
        backend = LocalShellBackend(root_dir=str(workspace), virtual_mode=True, env=shell_env())
    kwargs: dict[str, Any] = {
        "model": model if model is not None else ScriptedHarnessModel(),
        "system_prompt": system_prompt,
        "backend": backend,
    }
    if skills:
        kwargs["skills"] = skills
    if tools:
        kwargs["tools"] = tools
    if middleware:
        kwargs["middleware"] = list(middleware)
    if subagents:
        kwargs["subagents"] = list(subagents)
    if checkpointer is not None:
        kwargs["checkpointer"] = checkpointer
    return create_deep_agent(**kwargs)


#: Tools deepagents adds itself (filesystem / shell / subagents / compaction).
#: Plugin tools with these names would shadow or duplicate core capabilities, so
#: they are rejected before the agent is built.
DEEPAGENTS_BUILTIN_TOOL_NAMES = frozenset(
    {
        "ls",
        "read_file",
        "write_file",
        "edit_file",
        "delete",
        "glob",
        "grep",
        "execute",
        "task",
        "write_todos",
        "compact_conversation",
        "start_async_task",
        "check_async_task",
        "list_async_tasks",
        "update_async_task",
        "cancel_async_task",
        "rubric_grader",
    }
)


CHAT_BASE_PROMPT = (
    "You are agent³, a helpful agent working in a workspace directory with file tools.\n"
    "Answer the user directly; use tools when needed (you can read/write files inside the workspace).\n"
    "Do not create files unless the user asks for one or the task requires it.\n"
)


HOOKS_NOTE = (
    "\n\n## Hooks and plugins (your editable extension points)\n"
    "Your workspace's harness surface includes two extensions that act inside the tool loop:\n"
    '- `hooks.json` — command hooks, shape: {"hooks": {"PreToolUse": [{"matcher": "execute", "hooks": '
    '[{"type": "command", "command": "python3 scripts/guard.py"}]}]}}. Events: PreToolUse, PostToolUse, '
    "UserPromptSubmit. The hook gets the event JSON on stdin; exit code 2 blocks the call (stderr = reason), "
    'exit 0 + stdout JSON {"decision":"block","reason":...}/{"tool_input":{...}} blocks or rewrites it.\n'
    "- `plugin/<name>.py` — a Python plugin: `def register(api): api.on('PreToolUse', fn)` (or define `HOOKS` / "
    '`pre_tool_use` / `post_tool_use`). `fn(payload)` returns None, {"decision":"block","reason":...}, '
    '{"tool_input":{...}} (rewrite args) or {"systemMessage":...} (extra context). '
    "Plugins may also call `api.register_shell_backend(name, factory)` to provide an alternative "
    "`execute` backend selected with `AGENT3_SHELL_BACKEND=name`; the factory gets "
    "{workspace, root_dir, env, virtual_mode, extra_rw, security} and returns a deepagents-compatible backend; "
    "api.register_tool(tool) adds a LangChain tool when AGENT3_PLUGIN_TOOLS=1; "
    "api.register_prompt(text) adds a short instruction block to your system prompt while the plugin is loaded; "
    "api.register_middleware(mw, default_on=True, anchor=...) adds a LangChain middleware, where anchor is "
    "`after_security` (default), `after_budget`, `after_steering`, or `innermost`; slots `budget`, `hooks`, "
    "`paths` and `outermost` are reserved for builtin plugins. Non-builtin plugin middleware ALWAYS sits inside "
    "the core SecurityMiddleware, so it can narrow behavior but never widen what security allows.\n"
    "Both are read from the workspace on every tool call (hot-reloadable) and rebuilt with the agent. "
    "Use them when a rule must be enforced no matter what the model decides, not just written in a prompt.\n"
)


A2A_CLIENT_NOTE = (
    "\n\n## A2A peers\n"
    "`a2a_peers()` lists other A2A agents you can call (e.g. Hermes); `a2a_call(agent, message, context_id?)` sends "
    "a task and returns its reply (same context_id = same conversation on their side); `a2a_discover(url)` reads a "
    "peer's Agent Card. Use it when the user asks you to hand work to Hermes or another agent.\n"
)


IMAGE_NOTE = (
    "\n\n## Image generation\n"
    "`generate_image(prompt, size)` creates a picture from a text prompt and returns a line `MEDIA:<path>`. "
    "Put that line in your reply to send the picture in chat (it is stripped and sent as an image attachment).\n"
)


SESSIONS_NOTE = (
    "\n\n## Past conversations\n"
    "`session_search(query)` greps transcripts of past conversations (other IM chats / A2A tasks); all "
    "space-separated terms must match. `session_read(session, limit)` shows the last turns of one session "
    "(empty session = this conversation). Use them when the user refers to something discussed earlier.\n"
)


STT_NOTE = (
    "\n\n## Speech-to-text (STT)\n"
    "`transcribe_audio(path, language?)` transcribes a local audio file (voice note/recording, max 25 MB) "
    "to text through the configured OpenAI-compatible transcription endpoint. "
    "Use it when the user references a voice note / audio file.\n"
)

VIDEO_NOTE = (
    "\n\n## Video generation\n"
    "`generate_video(prompt, image_url?, duration?, aspect_ratio?, resolution?, model?)` creates a video "
    "(text-to-video or image-to-video) through the configured video endpoint and returns a line "
    "`MEDIA:<path>`. Put that line in your reply to send the video in chat.\n"
)

COMPUTER_USE_NOTE = (
    "\n\n## Desktop control (computer_use)\n"
    "`computer_use(action, args?, screenshot_path?)` drives the local desktop via cua-driver "
    "(list_apps/list_windows/get_window_state/click/type_text/key_press/scroll/drag). "
    "Input actions require user approval; pass screenshot_path inside the workspace to get MEDIA:<path>.\n"
)

TTS_NOTE = (
    "\n\n## Speech (TTS)\n"
    "`text_to_speech(text, voice?, rate?)` synthesises an MP3 (edge-tts, free) and returns a line "
    "`MEDIA:<path>`. Put that line in your reply to send the voice message to the user in chat "
    "(keep your text answer too — the MEDIA line is stripped and sent as an audio attachment).\n"
)


VISION_NOTE = (
    "\n\n## Vision\n"
    "`vision_analyze(image, question, region?)` looks at an image (local path, URL, or data URI) with a vision model "
    "and answers `question`. `region=[x1,y1,x2,y2]` crops in original pixels when you need to read small text. "
    "Images sent by the user in chat are saved under the session's `images/` folder and referenced in the prompt — "
    "call `vision_analyze` on that path to see them.\n"
)


BROWSER_NOTE = (
    "\n\n## Browser\n"
    "You have headless-Chromium browser tools: `browser_navigate(url)` opens a page and returns its title/text; "
    "`browser_snapshot`, `browser_click(target)` (CSS selector or visible text), `browser_type(selector, text, submit)`, "
    "`browser_press(key)`, `browser_links`, `browser_eval(js)`, `browser_screenshot(path)`, `browser_back`, `browser_close`. "
    "Use them for JS-heavy pages, logins/forms and screenshots — plain text pages are cheaper with web_extract.\n"
)


WEB_NOTE = (
    "\n\n## Web access\n"
    "You have two extra tools: `web_search(query, top_k)` searches the web (Baidu) and "
    "`web_extract(url)` fetches a page as readable text. Use them for current facts, "
    "docs, versions and anything you cannot know from the workspace.\n"
)


CODE_EXEC_NOTE = (
    "\n\n## Code execution (execute_code) — preferred for file work\n"
    "`execute_code(code)` runs Python in this workspace's persistent kernel (variables and imports survive "
    "between calls) and returns stdout/stderr. **Use it as the default for reading, writing, editing, "
    "searching and inspecting files, and whenever a task needs 2+ tool operations with logic between them.** "
    "Batch multiple file/search operations into one Python script instead of issuing one shell command per step. "
    "Tools are plain functions taking keyword arguments: read_file(file_path=…), write_file(file_path=…, "
    "content=…), edit_file(…), patch(file_path=…, old_string=…, new_string=…), ls(path=…), "
    "glob(pattern=…), grep(pattern=…, path=…), web_search(query=…), web_extract(url=…), "
    "memory_recall(query=…), memory_save(content=…). "
    "There is no shell in execute_code: use `execute` only for real shell commands (pytest, git, pip, "
    "systemctl, curl, daemons). Combine multiple shell steps into one `execute` command with `&&` or a "
    "script file. Never use shell `cat`/`head`/`tail`/`sed -n`/`grep`/`ls` merely to read or edit files — "
    "use execute_code's file tools. Never block a turn with `sleep` inside execute; run long work with "
    "`process_start` or a background process, or report status and check later.\n"
)


KANBAN_NOTE = (
    "\n\n## Kanban board\n"
    "This session has a small task board: `kanban_add(title, description, status, priority, tags, assignee)`, "
    "`kanban_list(status, limit)`, `kanban_show(task_id)`, `kanban_update(task_id, status, …)` (status: "
    "todo|doing|review|done|blocked), `kanban_comment(task_id, text)`. Use it for multi-step work that must "
    "survive a long turn or a restart: one card per work item, move it as you go, comment real findings. "
    "The board lives in this workspace (`.agent3/kanban.json`).\n"
)


MEMORY_NOTE = (
    "\n\n## Long-term memory (Hindsight)\n"
    "Tools: `memory_recall(query, budget, types, tags, include_entities)` searches long-term memory; "
    "`memory_save(content, context, tags, document_id)` stores a durable fact or lesson; "
    "`memory_reflect(query, budget, tags)` synthesises an answer from memory; "
    "`memory_list(query, limit, type, state, tags)` lists stored memories; "
    "`memory_search_pages(query)` / `memory_list_pages()` / `memory_read_page(page_id)` browse "
    "Hindsight knowledge pages; `memory_export_pages(path)` exports them. "
    "`memory_ingest_file(path)` retains workspace files; `memory_ingest_knowledge_file(path)` "
    "uploads files to the Hindsight knowledge bank (`<bank>-kb`); "
    "`memory_search_knowledge(query)` searches that knowledge bank with citations "
    "(document_id/filename) and `memory_list_knowledge_files()` lists its documents; "
    "`memory_export_bank(path)` / `memory_import_bank(path)` back up and restore a bank. "
    "When page writes are enabled "
    "(`AGENT3_HINDSIGHT_PAGE_WRITE=1`), `memory_create_page`, `memory_update_page`, "
    "`memory_delete_page` and `memory_create_page_folder` manage the page tree. "
    "Recall relevant memories before starting work; save durable facts or lessons after finishing.\n"
)


DELEGATE_NOTE = (
    "\n\n## Delegation (delegate_task)\n"
    "`delegate_task` runs isolated subagents (single `goal` or a `tasks` batch up to 5, "
    "in parallel) and returns their summaries. Each task can pass `output_schema` (JSON "
    "Schema) to require a validated JSON answer. Subagents share the workspace but not "
    "your conversation, so give each task a self-contained goal and context.\n"
)


def build_agent(  # noqa: PLR0913, PLR0917
    workspace: Path,
    model: Any | None = None,
    tools: list[Any] | None = None,
    memory_context: str | None = None,
    world_context: str | None = None,
    middleware: list[Any] | None = None,
    backend: Any | None = None,
    subagents: list[dict[str, Any]] | None = None,
    deferred_tools: list[str] | None = None,
    board_context: str | None = None,
    coding_context: str | None = None,
    plugin_prompts: list[str] | None = None,
    checkpointer: Any | None = None,
) -> Any:
    """Create a deepagents agent for one rollout (imports deepagents lazily).

    ``checkpointer`` (a langgraph saver) makes the graph state survive the process:
    :mod:`agent3.infra.checkpoint` writes it to the session dir so an interrupted
    turn can be resumed on the next boot.
    """
    tree_dir = Path(workspace)
    skills_dir = tree_dir / "skills"
    skills = ["/skills"] if skills_dir.is_dir() and any(skills_dir.glob("*/SKILL.md")) else None
    if subagents is None:
        from .subagents import build_subagent_specs

        subagents = build_subagent_specs(tree_dir, middleware=middleware, skills=skills)
    prompt = build_system_prompt(
        tree_dir,
        tools=tools,
        memory_context=memory_context,
        world_context=world_context,
        deferred_tools=deferred_tools,
        board_context=board_context,
        coding_context=coding_context,
        plugin_prompts=plugin_prompts,
    )
    prompt += _date_note()
    return build_agent_with_prompt(
        workspace,
        prompt,
        model,
        skills,
        tools,
        middleware,
        backend,
        subagents=subagents,
        checkpointer=checkpointer,
    )


def _date_note() -> str:
    """Today's date (Asia/Shanghai) — so "今天/now" questions don't need a search."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    return (
        f"\n\n## Current date\nToday is {now.strftime('%Y-%m-%d (%A)')} in Asia/Shanghai. "
        "Use this when the user asks about today / recent events.\n"
    )


def auto_load_skill_prompt(tree_dir: Path, *, max_chars: int = MAX_AUTO_LOAD_CHARS) -> str:
    """Render ``skills.auto_load`` skills as full-text blocks for the system prompt."""
    from ..infra import config as cfg
    from . import skills as skills_mod

    names = cfg.configured_auto_load_skills()
    if not names:
        return ""
    disabled = cfg.configured_disabled_skills() | skills_mod.read_disabled(cfg.user_skills_dir())
    by_name = {info.name: info for info in skills_mod.iter_skills(Path(tree_dir) / "skills")}
    parts: list[str] = []
    used = 0
    for name in names:
        if name in disabled:
            continue
        info = by_name.get(name)
        if info is None:
            continue
        note = (
            f'[IMPORTANT: The "{name}" skill is auto-loaded via config (skills.auto_load). '
            "Treat its instructions as active guidance for the duration of this session unless "
            "the user overrides them.]"
        )
        try:
            text = info.path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if cfg.skill_template_vars():
            text = skills_mod.render_skill_templates(text, info.root)
        block = f"{note}\n{text}"
        remaining = max_chars - used
        if remaining <= 0:
            break
        if len(block) > remaining:
            block = block[:remaining]
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts)


def build_system_prompt(  # noqa: PLR0912
    tree_dir: Path,
    *,
    tools: list[Any] | None = None,
    memory_context: str | None = None,
    world_context: str | None = None,
    deferred_tools: list[str] | None = None,
    board_context: str | None = None,
    coding_context: str | None = None,
    plugin_prompts: list[str] | None = None,
) -> str:
    """Compose the system prompt for a rollout (harness tree + memory block)."""
    prompt = compose_system_prompt(tree_dir)
    auto_loaded = auto_load_skill_prompt(tree_dir)
    if auto_loaded:
        prompt += "\n\n" + auto_loaded
    if deferred_tools:
        from .tool_search import tool_search_note

        prompt += tool_search_note(deferred_tools)
    if tools:
        prompt += HOOKS_NOTE
        prompt += MEMORY_NOTE
        names = {getattr(t, "name", getattr(t, "__name__", "")) for t in tools}
        if "web_search" in names:
            prompt += WEB_NOTE
        if "browser_navigate" in names:
            prompt += BROWSER_NOTE
        if "vision_analyze" in names:
            prompt += VISION_NOTE
        if "text_to_speech" in names:
            prompt += TTS_NOTE
        if "session_search" in names:
            prompt += SESSIONS_NOTE
        if "generate_image" in names:
            prompt += IMAGE_NOTE
        if "transcribe_audio" in names:
            prompt += STT_NOTE
        if "generate_video" in names:
            prompt += VIDEO_NOTE
        if "computer_use" in names:
            prompt += COMPUTER_USE_NOTE
        if "execute_code" in names:
            prompt += CODE_EXEC_NOTE
        if "kanban_add" in names:
            prompt += KANBAN_NOTE
        if "delegate_task" in names:
            prompt += DELEGATE_NOTE
        if "a2a_call" in names:
            prompt += A2A_CLIENT_NOTE
    if plugin_prompts:
        parts: list[str] = []
        used = 0
        for raw in plugin_prompts:
            text = str(raw).strip()
            if not text:
                continue
            remaining = MAX_PLUGIN_PROMPT_CHARS - used
            if remaining <= 0:
                break
            if len(text) > remaining:
                text = text[:remaining]
            parts.append(text)
            used += len(text)
        if parts:
            prompt += "\n\n## Plugin instructions\n" + "\n\n".join(parts) + "\n"
    if board_context:
        prompt += "\n\n## Kanban board right now\n" + board_context.strip() + "\n"
    if coding_context:
        prompt += "\n\n" + coding_context.strip() + "\n"
    if memory_context:
        prompt += "\n\n## Recalled long-term memory (Hindsight)\n" + memory_context.strip() + "\n"
    if world_context:
        prompt += (
            "\n\n## Session working state (world graph)\n"
            + world_context.strip()
            + "\nUse world_read / world_upsert / world_relate for details or updates; this is session working state, "
            "not long-term memory.\n"
        )
    return prompt


def render_trajectory(messages: list[Any]) -> str:
    """Render deepagents messages into the [ACTION]/[OBSERVATION] grammar."""
    lines: list[str] = []
    for m in messages:
        t = getattr(m, "type", "")
        if t == "ai":
            for tc in getattr(m, "tool_calls", None) or []:
                name = tc.get("name", "?")
                args = tc.get("args", {})
                argtxt = " ".join(f"{k}={v!r}" for k, v in sorted(args.items()))
                lines.append(f"[ACTION] {name} {argtxt}")
            if m.content:
                lines.append(f"[ASSISTANT] {str(m.content).strip()}")
        elif t == "tool":
            lines.append(f"[OBSERVATION] {str(m.content).strip()}")
        elif t == "human":
            lines.append(f"[USER] {str(m.content).strip()}")
    return "\n".join(lines) + "\n"


def _stream_messages(
    agent: Any, payload: dict[str, Any], config: dict[str, Any]
) -> tuple[list[Any], str]:
    """Invoke ``agent`` and return ``(messages, error)``.

    Streaming (``stream_mode="values"``) yields the whole graph state after every step, so a
    graph error — a recursion-limit hit above all — still leaves us the messages produced so
    far. Without this the trajectory of a budget-exhausted rollout was empty and its token
    usage showed up as 0.
    """
    last: list[Any] = []
    stream = getattr(agent, "stream", None)
    if stream is None:  # plain callable agent: no partial state available
        result = agent.invoke(payload, config)
        return list(result.get("messages", [])), ""
    try:
        for chunk in stream(payload, config, stream_mode="values"):
            msgs = chunk.get("messages") if isinstance(chunk, dict) else None
            if msgs is not None:
                last = list(msgs)
    except Exception as exc:
        return last, f"{type(exc).__name__}: {exc}"
    return last, ""


def _usage_from_messages(messages: list[Any]) -> dict[str, int]:
    """Prompt/completion/cached-input tokens from AIMessage usage_metadata (0 if absent)."""
    from .llm import cache_read_of

    pt = ct = cr = 0
    for m in messages:
        u = getattr(m, "usage_metadata", None) or {}
        pt += int(u.get("input_tokens") or 0)
        ct += int(u.get("output_tokens") or 0)
        cr += cache_read_of(u)
    return {
        "prompt_tokens": pt,
        "completion_tokens": ct,
        "cache_read_tokens": cr,
        "total_tokens": pt + ct,
    }


@dataclass
class DeepAgentsSubstrate:
    """Harness² Substrate implementation for the deepagents runtime."""

    name: str = "deepagents"
    model: Any | None = None
    model_name: str = ""  # label used in trace spans (falls back to the model object's id)
    memory_bank: str | None = None
    memory_prefetch: bool = True
    memory_autosave: bool = False
    security: str = "standard"  # "off" | "standard" | "strict"
    web: bool = True  # expose web_search / web_extract tools
    browser: bool = True  # expose browser_* (Playwright Chromium) tools
    vision: bool = True  # expose vision_analyze (VLM) tool
    tts: bool = True  # expose text_to_speech (edge-tts) tool
    imagegen: bool = True  # expose generate_image (sensenova) tool
    stt: bool = True  # expose transcribe_audio (OpenAI-compatible /audio/transcriptions)
    video: bool = True  # expose generate_video (OpenAI-compatible /videos async job)
    computer_use: bool = (
        False  # deprecated: computer_use moved to src/agent3/builtin_plugins/computer_use.py
    )
    sandbox: bool = False  # run execute in unshare namespaces (opt-in via AGENT3_SANDBOX=1)
    shell_backend: str | None = None  # AGENT3_SHELL_BACKEND override; None = env / local
    a2a_client: bool = True  # expose a2a_peers / a2a_discover / a2a_call (call other A2A agents)
    mcp_servers: bool = True  # expose tools from ~/.agent3/mcp.json (multi-server MCP)
    cognition: bool = True  # expose deterministic cognition_plan_tasks / cognition_graph_search
    worldgraph: bool = (
        True  # expose per-session typed working state (world_*) — not long-term memory
    )
    workflow: bool = True  # expose deterministic staged workflow tools (workflow_*)
    # hide low-frequency tools behind tool_search / call_tool; None = read AGENT3_TOOL_SEARCH
    tool_search: bool | None = None
    code_exec: bool = True  # expose execute_code (persistent Python kernel with tool RPC)
    coding_assist: bool = True  # post-write lint + read tracking/stale guard + fuzzy patch tool
    coding_context: bool = True  # inject AGENTS.md / project markers / verify commands / git state
    delegate_depth: int = 0  # internal: current nesting depth of delegate_task subagents
    kanban: bool = True  # expose the kanban_* board tools (workspace/.agent3/kanban.json)
    subagents: bool = True  # load workspace sub_agents/<name>/AGENT.md (+ general-purpose)
    clarifier: Any | None = (
        None  # ask(question, options) -> answer; None → clarify returns a notice
    )
    progress: Any | None = (
        None  # core.progress.TurnProgress (live activity snapshot for IM heartbeats)
    )
    steering: Any | None = None  # core.steering.SteeringQueue (mid-run user corrections)
    allow_paths: list[Path] | None = None  # extra dirs the shell may touch (e.g. own source repo)
    usage_sink: Any | None = None  # Callable[[dict], None]: delegate child token accounting
    approver: Any | None = None  # Callable[[tool_name, args, reason], bool]
    checkpoint_path: Path | None = None  # graph-state file for cross-process turn resume
    checkpointer: Any | None = field(default=None, init=False, repr=False)
    _install_counter: int = field(default=0, init=False, repr=False)
    last_usage: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    last_policy: Any | None = field(default=None, init=False, repr=False)
    last_budget: Any | None = field(default=None, init=False, repr=False)  # core.budget.TurnBudget
    last_guard: Any | None = field(default=None, init=False, repr=False)  # core.loopguard.LoopGuard
    last_memory_context: str | None = field(default=None, init=False, repr=False)
    last_error: str = field(default="", init=False, repr=False)
    last_deferred_tools: list[str] = field(default_factory=list, init=False, repr=False)
    last_shell_backend: str = field(default="local", init=False, repr=False)
    last_plugin_tools: list[str] = field(default_factory=list, init=False, repr=False)

    def surface(self) -> Any:
        return DEEPAGENTS_SURFACE

    def materialise(
        self, tree_dir: Path, spec: Any = None, ctx: Mapping[str, str] | None = None
    ) -> Install:
        """Copy an editable harness tree into a staging dir and fingerprint it."""
        tree_dir = Path(tree_dir)
        ctx = dict(ctx or {})
        staging = Path(ctx["staging_dir"]) if ctx.get("staging_dir") else tree_dir
        staging.mkdir(parents=True, exist_ok=True)
        if staging.resolve() != tree_dir.resolve():
            for p in tree_dir.rglob("*"):
                if p.is_file() and "__pycache__" not in p.parts:
                    dest = staging / p.relative_to(tree_dir)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, dest)
        return Install(
            staging_dir=staging, fingerprint=fingerprint_tree(tree_dir), extras=dict(ctx)
        )

    @staticmethod
    def _warn(message: str, exc: object) -> None:
        import logging

        logging.getLogger("agent3.substrate").warning(message, exc)

    def _optional_tools(self, workspace: Path) -> list[Any]:
        """Opt-in tool families: web, media, MCP, A2A, world/workflow, computer use."""
        tools: list[Any] = []
        # computer_use is now a builtin plugin (src/agent3/builtin_plugins/computer_use.py):
        # enable with AGENT3_PLUGIN_TOOLS=1 and AGENT3_COMPUTER_USE=1.
        return tools

    def _build_tools(self, workspace: Path, extra_tools: list[Any] | None) -> list[Any]:
        """Assemble the tool list for ``workspace``: memory, optional families, core, extras."""
        tools: list[Any] = []
        tools.extend(self._optional_tools(workspace))
        if extra_tools:
            tools.extend(extra_tools)
        import os as _os_pt

        from .hooks import load_plugin_tools

        plugin_tools_enabled = str(
            _os_pt.environ.get("AGENT3_PLUGIN_TOOLS", "")
        ).strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        self._plugin_prompts = []
        deferred_collected: list[str] = []
        added_names: set[str] = set()
        existing = {str(getattr(t, "name", "") or getattr(t, "__name__", "")) for t in tools} | set(
            DEEPAGENTS_BUILTIN_TOOL_NAMES
        )
        self._plugin_context = {
            "clarifier": self.clarifier,
            "memory_bank": self.memory_bank,
            "code_exec_policy": getattr(self, "_code_exec_policy", None),
            "delegate_factory": (self._delegate_tool if self.subagents else None),
            "progress": self.progress,
            "steering": self.steering,
            "budget": getattr(self, "_turn_budget", None),
            "loop_guard": getattr(self, "_loop_guard", None),
        }
        self._plugin_features = {
            "browser": self.browser,
            "vision": self.vision,
            "tts": self.tts,
            "imagegen": self.imagegen,
            "stt": self.stt,
            "video": self.video,
            "web": self.web,
            "a2a_client": self.a2a_client,
            "cognition": self.cognition,
            "worldgraph": self.worldgraph,
            "workflow": self.workflow,
            "mcp_servers": self.mcp_servers,
            "kanban": self.kanban,
            "coding_assist": self.coding_assist,
            "memory": bool(self.memory_bank),
            "code_exec": bool(self.code_exec and self.security != "strict"),
            "delegate": bool(self.subagents),
            "progress": self.progress is not None,
            "steering": self.steering is not None,
        }
        for tool in load_plugin_tools(
            workspace,
            kinds=("builtin", "workspace", "installed", "external"),
            only_default=not plugin_tools_enabled,
            context=self._plugin_context,
            features=self._plugin_features,
            prompts_out=self._plugin_prompts,
            deferred_out=deferred_collected,
        ):
            name = str(getattr(tool, "name", "") or getattr(tool, "__name__", ""))
            if not name or name in existing:
                self._warn("plugin tool %r collides with an existing tool — skipped", name)
                continue
            tools.append(tool)
            existing.add(name)
            added_names.add(name)
            self.last_plugin_tools.append(name)
        self._plugin_deferred_tools = [n for n in deferred_collected if n in added_names]
        return tools

    def _delegate_tool(self, workspace: Path) -> Any | None:
        """delegate_task: spawn child installs up to AGENT3_DELEGATE_MAX_DEPTH."""
        import os as _os_del

        from .delegate import make_delegate_tool

        max_depth = 2
        try:
            max_depth = max(0, int(_os_del.environ.get("AGENT3_DELEGATE_MAX_DEPTH", "2")))
        except ValueError:
            max_depth = 2
        try:
            child_limit = max(
                20, int(_os_del.environ.get("AGENT3_DELEGATE_RECURSION_LIMIT", "200"))
            )
        except ValueError:
            child_limit = 200
        depth = int(getattr(self, "delegate_depth", 0) or 0)
        if depth >= max_depth:
            return None
        import dataclasses
        import json as _json

        def _delegate_runner(
            goal: str, context: str = "", role: str = "", output_schema: dict | None = None
        ) -> dict[str, Any]:
            child = dataclasses.replace(self, delegate_depth=depth + 1)
            prompt = ""
            if role:
                prompt += f"Role: {role}\n\n"
            prompt += f"Goal:\n{goal}"
            if context:
                prompt += f"\n\nContext:\n{context}"
            if output_schema:
                prompt += (
                    "\n\nReturn ONLY a JSON value that validates against this JSON Schema "
                    "(no prose, no code fences):\n" + _json.dumps(output_schema, ensure_ascii=False)
                )
            try:
                child_agent = child.build(Path(workspace))
                res = child_agent.invoke(
                    {"messages": [{"role": "user", "content": prompt}]},
                    {"recursion_limit": child_limit},
                )
                msgs = list(res.get("messages") or [])
                text = ""
                for m in reversed(msgs):
                    if getattr(m, "type", "") == "ai" and getattr(m, "content", ""):
                        text = str(getattr(m, "content", ""))
                        break
                usage = _usage_from_messages(msgs)
                if usage.get("total_tokens") and self.usage_sink is not None:
                    try:
                        self.usage_sink(usage)
                    except Exception as exc:
                        self._warn("delegate usage sink failed: %s", exc)
                return {"text": text, "error": "", "usage": usage}
            except Exception as exc:
                return {"text": "", "error": f"{type(exc).__name__}: {exc}"}

        return make_delegate_tool(_delegate_runner, depth=depth, max_depth=max_depth)

    def _build_middleware(self, workspace: Path, tools: list[Any]) -> tuple[list[Any], Any]:
        """Security / budget / progress / steering / loop-guard / hooks / tool-search stack."""
        middleware: list[Any] = []
        backend = None
        policy = None
        if self.security != "off":
            from .security import SecurityPolicy, make_security_middleware

            policy = SecurityPolicy(
                mode=self.security,
                workspace=workspace,
                approver=self.approver,
                extra_paths=list(self.allow_paths or []),
            )
            middleware = [make_security_middleware(policy)]
            if self.security == "strict":
                from deepagents.backends import FilesystemBackend

                backend = FilesystemBackend(root_dir=str(workspace), virtual_mode=True)
                self.last_shell_backend = "filesystem-strict"
        if self.security != "strict":
            from .shell_backends import resolve_shell_backend

            backend, _shell_label = resolve_shell_backend(
                workspace,
                sandbox=self.sandbox,
                security=self.security,
                requested=self.shell_backend,
            )
            self.last_shell_backend = _shell_label
        import os as _os_pm

        from .hooks import load_plugin_middleware_groups
        from .tool_search import deferred_names
        from .tool_search import enabled as _tool_search_enabled

        _ts_on = self.tool_search if self.tool_search is not None else _tool_search_enabled()
        deferred: list[str] = []
        if _ts_on:
            deferred = sorted(
                set(deferred_names(tools)) | set(getattr(self, "_plugin_deferred_tools", []))
            )
        self.last_deferred_tools = list(deferred)
        _plugin_tools_on = str(_os_pm.environ.get("AGENT3_PLUGIN_TOOLS", "")).strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        mw_context = dict(getattr(self, "_plugin_context", None) or {})
        mw_context.update(
            {
                "model_name": self.model_name,
                "deferred_tools": list(deferred),
                "tool_search_enabled": bool(_ts_on),
            }
        )
        mw_features = dict(getattr(self, "_plugin_features", None) or {})
        mw_features.update(
            {
                "trace": True,
                "tool_search": bool(_ts_on),
                "budget": True,
                "hooks": True,
                "paths": True,
            }
        )
        plugin_groups = load_plugin_middleware_groups(
            workspace,
            kinds=("builtin", "workspace", "installed", "external"),
            only_default=not _plugin_tools_on,
            features=mw_features,
            context=mw_context,
        )
        # Builtin trace plugin sits outside everything so its latency covers the whole chain.
        middleware = [*plugin_groups.get("outermost", []), *middleware]
        middleware.extend(plugin_groups.get("after_security", []))
        self.last_policy = policy
        # hooks/plugins: workspace-authored extensions that act inside the tool loop.
        # Security sits OUTSIDE them so a plugin can never widen what the policy allows.
        # turn budget (Hermes-style): count model calls, wrap up with a summary instead of
        # letting the graph run into langgraph's tick-based recursion limit.
        from .budget import TurnBudget, max_turns
        from .loopguard import LoopGuard, max_repeat

        budget = getattr(self, "_turn_budget", None) or TurnBudget(max_turns())
        self.last_budget = budget
        guard = getattr(self, "_loop_guard", None) or LoopGuard(max_repeat())
        self.last_guard = guard
        middleware.extend(plugin_groups.get("budget", []))
        middleware.extend(plugin_groups.get("after_budget", []))
        middleware.extend(plugin_groups.get("after_steering", []))
        middleware.extend(plugin_groups.get("hooks", []))
        # deepagents>=0.7.35 turns provider refusals into ModelRefusalError; replace its
        # middleware by name so a refusal is surfaced as the assistant reply instead.
        from .refusal import RefusalPassthroughMiddleware

        middleware.append(RefusalPassthroughMiddleware())
        # path normalisation sits after hooks, so a hook rewrite of a path is normalised too
        middleware.extend(plugin_groups.get("paths", []))
        # tool disclosure: hide the low-frequency tool families behind tool_search /
        # call_tool so the per-call schema shrinks.  deepagents moves a middleware named
        # ToolSearchMiddleware to the tail of its stack (after SkillsMiddleware).
        middleware.extend(plugin_groups.get("innermost", []))
        return middleware, backend

    def _context_blocks(self, workspace: Path) -> tuple[str | None, str | None, str | None]:
        """world graph / workflow summaries, kanban board summary and coding context."""
        world_context = None
        ctx_parts: list[str] = []
        import os as _os

        if self.worldgraph and (
            (_os.environ.get("AGENT3_WORLD_CONTEXT") or "1").strip().lower()
            not in ("0", "false", "no", "off")
        ):
            from ..tools.worldgraph import world_summary

            try:
                wc = world_summary(workspace)
                if wc:
                    ctx_parts.append(wc)
            except Exception:
                pass
        if self.workflow:
            from ..tools.workflow import workflow_summary

            try:
                wf = workflow_summary(workspace)
                if wf:
                    ctx_parts.append(wf)
            except Exception:
                pass
        if ctx_parts:
            world_context = "\n".join(ctx_parts)
        board_context = None
        if self.kanban:
            from ..tools.kanban import board_summary

            try:
                board_context = board_summary(workspace) or None
            except Exception:
                board_context = None
        coding_block = None
        if self.coding_context:
            try:
                from .coding_context import collect_coding_context, render_coding_context

                coding_block = render_coding_context(collect_coding_context(workspace)) or None
            except Exception as exc:
                self._warn("coding context failed: %s", exc)
        return world_context, board_context, coding_block

    def _subagent_specs(self, workspace: Path, middleware: list[Any]) -> list[dict[str, Any]]:
        if not self.subagents:
            return []
        from .subagents import build_subagent_specs

        try:
            skills_dir = Path(workspace) / "skills"
            skills_list = (
                ["/skills"] if skills_dir.is_dir() and any(skills_dir.glob("*/SKILL.md")) else None
            )
            return list(build_subagent_specs(workspace, middleware=middleware, skills=skills_list))
        except Exception as exc:
            self._warn("subagent loading failed: %s", exc)
            return []

    def build(
        self,
        workspace: Path,
        *,
        memory_context: str | None = None,
        extra_tools: list[Any] | None = None,
    ) -> Any:
        """Build the deepagents agent for ``workspace`` (memory/web/extra tools + security middleware)."""
        workspace = Path(workspace)
        self._code_exec_policy: dict[str, Any] = {"policy": None}
        from .budget import TurnBudget, max_turns
        from .loopguard import LoopGuard, max_repeat

        self._turn_budget = TurnBudget(max_turns())
        self._loop_guard = LoopGuard(max_repeat())
        tools = self._build_tools(workspace, extra_tools)
        middleware, backend = self._build_middleware(workspace, tools)
        self._code_exec_policy["policy"] = getattr(self, "last_policy", None)
        world_context, board_context, coding_block = self._context_blocks(workspace)
        subagents_spec = self._subagent_specs(workspace, middleware)
        if self.checkpoint_path is not None:
            from ..infra.checkpoint import FileCheckpointSaver

            self.checkpointer = FileCheckpointSaver(self.checkpoint_path)
        return build_agent(
            workspace=workspace,
            model=self.model,
            tools=tools,
            memory_context=memory_context,
            world_context=world_context,
            middleware=middleware,
            backend=backend,
            subagents=subagents_spec,
            deferred_tools=self.last_deferred_tools,
            board_context=board_context,
            coding_context=coding_block,
            plugin_prompts=getattr(self, "_plugin_prompts", None),
            checkpointer=self.checkpointer,
        )

    def run_agent(
        self, workspace: Path, prompt: str, timeout: int = 600, recursion_limit: int = 32
    ) -> list[Any]:
        """Run one deepagents rollout in ``workspace`` with the harness tree.

        A graph error (typically ``GraphRecursionError`` when the step budget runs out) is
        *not* raised: the messages streamed so far are kept, so the partial trajectory,
        token usage and the error itself stay observable. ``self.last_error`` carries it.
        """
        memory_context = None
        if self.memory_bank and self.memory_prefetch:
            from ..tools.memory import recall_text

            try:
                memory_context = recall_text(prompt, bank_id=self.memory_bank, max_tokens=768)
            except Exception:
                memory_context = None
        self.last_memory_context = memory_context
        agent = self.build(workspace, memory_context=memory_context)
        messages, self.last_error = _stream_messages(
            agent,
            {"messages": [{"role": "user", "content": prompt}]},
            {"recursion_limit": recursion_limit},
        )
        self.last_usage = _usage_from_messages(messages)
        if self.memory_bank and self.memory_autosave and messages:
            from ..tools.memory import retain_text

            answer = str(getattr(messages[-1], "content", "") or "").strip()[:1500]
            if answer:
                try:
                    retain_text(
                        f"Task: {prompt.strip()[:500]}\nAnswer: {answer}", bank_id=self.memory_bank
                    )
                except Exception:
                    pass
        return messages

    def run_messages(
        self, workspace: Path, messages: list[Any], *, memory_context: str | None = None
    ) -> list[Any]:
        """Invoke the agent with a full message history (multi-turn chat)."""
        agent = self.build(workspace, memory_context=memory_context)
        result = agent.invoke({"messages": list(messages)}, {"recursion_limit": 64})
        out = list(result.get("messages", []))
        self.last_usage = _usage_from_messages(out)
        return out

    def execute(
        self,
        task_ref: str,
        install: Install,
        run_ids: list[str],
        timeout: int = 600,
    ) -> list[Path]:
        """Protocol method (stage-0 convenience path)."""
        extras = dict(install.extras or {})
        runs_root = Path(extras["runs_root"])
        task_dir = Path(extras["task_dir"]) if extras.get("task_dir") else None
        prompt = extras.get("prompt", "")
        out: list[Path] = []
        for rid in run_ids:
            run_dir = runs_root / rid
            ws = run_dir / "workspace"
            ws.mkdir(parents=True, exist_ok=True)
            shutil.copytree(install.staging_dir, ws, dirs_exist_ok=True)
            if task_dir and task_dir.is_dir():
                for f in sorted(task_dir.iterdir()):
                    if f.is_file():
                        shutil.copy2(f, ws / f.name)
            t0 = time.time()
            messages = self.run_agent(ws, prompt, timeout=timeout)
            (run_dir / "trajectory.md").write_text(render_trajectory(messages), encoding="utf-8")
            answer = str(messages[-1].content) if messages else ""
            (run_dir / "answer.txt").write_text(answer, encoding="utf-8")
            (run_dir / "meta.json").write_text(
                f'{{"task": {task_ref!r}, "run_id": {rid!r}, "wall_s": {time.time() - t0:.3f}}}\n',
                encoding="utf-8",
            )
            out.append(run_dir)
        return out

    def read_trajectory(
        self,
        stream_path: Path,
        *,
        obs_trunc: int = 50_000,
        max_chars: int = 100_000,
        args_trunc: int = 400,
    ) -> str:
        p = Path(stream_path)
        if p.is_dir():
            p = p / "trajectory.md"
        return p.read_text(encoding="utf-8")[:max_chars]

    def preflight(self) -> None:
        try:
            import deepagents  # noqa: F401
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "deepagents is required: pip install 'deepagents>=0.7.35,<0.8'"
            ) from exc
