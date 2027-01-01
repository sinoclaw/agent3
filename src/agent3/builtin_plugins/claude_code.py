"""Builtin plugin: Claude Agent SDK (Claude Code) as an optional nested coding agent.

Enabled with ``AGENT3_PLUGIN_TOOLS=1`` + ``AGENT3_CLAUDE_CODE=1``.  The SDK is an
optional extra (``pip install 'agent3[claude]'``) because its wheel bundles the
Claude Code CLI binary.  The model endpoint/credentials come from agent3's own
provider registry: ``ANTHROPIC_BASE_URL`` / ``ANTHROPIC_AUTH_TOKEN`` /
``ANTHROPIC_MODEL`` are injected into the Claude Code subprocess, so Anthropic
providers and DeepSeek's Anthropic-compatible endpoint reuse the same config.
"""

from __future__ import annotations

import asyncio
import os
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.tools import tool

_TRUTHY = {"1", "true", "yes", "on"}
_SAFE_MODES = {"plan", "default", "acceptEdits", "dontAsk", "auto"}
_DEFAULT_MODE = "dontAsk"
_DEFAULT_TOOLS = "Read,Write,Edit,Bash"


def claude_code_enabled() -> bool:
    """The plugin's own opt-in switch (in addition to AGENT3_PLUGIN_TOOLS)."""
    return str(os.environ.get("AGENT3_CLAUDE_CODE", "")).strip().lower() in _TRUTHY


@dataclass(frozen=True)
class ClaudeProviderConfig:
    provider: str
    model_id: str
    base_url: str
    auth_env: str
    api_key: str = field(default="", repr=False)


def resolve_claude_provider(model: str = "") -> ClaudeProviderConfig:
    """Resolve the active agent3 provider into Claude Code env coordinates.

    Claude Code talks Anthropic Messages API only.  ``api_mode: anthropic``
    providers map directly; other providers need an ``anthropic_base_url``
    (built-in DeepSeek has https://api.deepseek.com/anthropic).
    """
    from agent3.core import llm, providers

    raw = (
        str(model or "").strip()
        or str(os.environ.get("AGENT3_CLAUDE_CODE_MODEL") or "").strip()
        or llm.default_model()
    )
    resolved = providers.resolve_model_spec(raw)
    api_key = resolved.api_key
    if not api_key and resolved.provider == "deepseek":
        try:
            api_key = llm.resolve_credentials().api_key
        except Exception:
            api_key = ""
    if not api_key:
        raise RuntimeError(
            f"provider '{resolved.provider}': missing credentials — {providers.key_hint(resolved.spec)}"
        )

    base = str(resolved.spec.anthropic_base_url or "").strip().rstrip("/")
    if not base and resolved.api_mode == "anthropic":
        base = (resolved.base_url or "https://api.anthropic.com").rstrip("/")
    override = str(os.environ.get("AGENT3_CLAUDE_CODE_BASE_URL") or "").strip().rstrip("/")
    if override:
        base = override
    if not base:
        raise RuntimeError(
            f"provider '{resolved.provider}' has no Anthropic-compatible endpoint; "
            f"set anthropic_base_url for it in {providers.providers_file()} or use "
            "an anthropic/deepseek provider"
        )
    auth_env = (
        "ANTHROPIC_API_KEY" if base == "https://api.anthropic.com" else "ANTHROPIC_AUTH_TOKEN"
    )
    return ClaudeProviderConfig(
        provider=resolved.provider,
        model_id=resolved.model_id,
        base_url=base,
        auth_env=auth_env,
        api_key=api_key,
    )


def build_sdk_env(cfg: ClaudeProviderConfig) -> dict[str, str]:
    """Environment for the Claude Code subprocess from agent3's provider config."""
    env = {
        "ANTHROPIC_BASE_URL": cfg.base_url,
        cfg.auth_env: cfg.api_key,
        "ANTHROPIC_MODEL": cfg.model_id,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": cfg.model_id,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": cfg.model_id,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": cfg.model_id,
    }
    if cfg.provider != "anthropic":
        env["CLAUDE_CODE_SUBAGENT_MODEL"] = cfg.model_id
    return env


def _workspace_dir(workspace: Path | str | None, cwd: str = "") -> Path:
    root = Path(workspace or os.getcwd()).resolve()
    raw = str(cwd or ".").strip() or "."
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = root / candidate
    target = candidate.resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"cwd {raw!r} is outside the workspace") from exc
    if not target.is_dir():
        raise ValueError(f"cwd {raw!r} is not a directory")
    return target


def _truthy_env(name: str) -> bool:
    return str(os.environ.get(name, "")).strip().lower() in _TRUTHY


def _parse_allowed(raw: str) -> list[str]:
    text = (
        str(raw or "").strip()
        or str(os.environ.get("AGENT3_CLAUDE_CODE_ALLOWED_TOOLS") or "").strip()
    )
    if not text:
        text = _DEFAULT_TOOLS
    return [part for part in re.split(r"[,\s]+", text) if part]


def _run_async(coro: Any, timeout: float) -> Any:
    """Run an async SDK call from a sync LangChain tool, with a hard wall-clock cap."""
    result: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

    def runner() -> None:
        try:
            result.put(("ok", asyncio.run(coro)))
        except BaseException as exc:
            result.put(("err", exc))

    thread = threading.Thread(target=runner, name="agent3-claude-sdk", daemon=True)
    thread.start()
    thread.join(timeout + 10)
    if thread.is_alive():
        raise TimeoutError(f"claude_code timed out after {timeout:.0f}s")
    kind, value = result.get_nowait()
    if kind == "err":
        raise value
    return value


def _usage_counts(usage: dict[str, Any] | None) -> tuple[int, int, int]:
    u = usage or {}
    prompt = int(u.get("input_tokens") or u.get("prompt_tokens") or 0)
    completion = int(u.get("output_tokens") or u.get("completion_tokens") or 0)
    cache = int(u.get("cache_read_input_tokens") or u.get("cache_read_tokens") or 0)
    return prompt, completion, cache


def _format_result(
    cfg: ClaudeProviderConfig,
    *,
    texts: list[str],
    final: Any,
    session_id: str,
    elapsed_s: float,
) -> str:
    from agent3.core import llm

    if final is None:
        body = "\n".join(t for t in texts if t).strip()
        return body or "claude_code produced no result message"
    subtype = str(getattr(final, "subtype", "") or "")
    is_error = bool(getattr(final, "is_error", False))
    status = "ERROR" if is_error else "OK"
    prompt_tokens, completion_tokens, cache_tokens = _usage_counts(getattr(final, "usage", None))
    cost_cny: float | None = None
    try:
        cost_cny = llm.cost_cny(cfg.model_id, prompt_tokens, completion_tokens, cache_tokens)
    except Exception:
        cost_cny = None
    result_text = str(getattr(final, "result", "") or "").strip()
    if not result_text:
        result_text = "\n".join(t for t in texts if t).strip()
    lines = [
        f"claude_code {status}: subtype={subtype or 'unknown'}",
        f"provider: {cfg.provider}  model: {cfg.model_id}",
        f"session_id: {session_id or getattr(final, 'session_id', '')}",
        f"turns: {getattr(final, 'num_turns', 0)}  elapsed_s: {elapsed_s:.1f}",
        f"tokens: input={prompt_tokens} output={completion_tokens} cache_read={cache_tokens}",
    ]
    if getattr(final, "total_cost_usd", None) is not None:
        lines.append(f"claude_sdk_cost_usd: {float(final.total_cost_usd):.4f}")
    if cost_cny is not None:
        lines.append(f"agent3_cost_cny_estimate: {cost_cny:.4f}")
    if getattr(final, "errors", None):
        lines.append("errors: " + "; ".join(str(x) for x in (final.errors or [])[:3]))
    if getattr(final, "permission_denials", None):
        lines.append(f"permission_denials: {len(final.permission_denials or [])}")
    lines.append("--- output ---")
    lines.append(result_text[:12000] if result_text else "(empty)")
    return "\n".join(lines)


def _call_claude_code(
    *,
    workspace: Path | str | None,
    task: str,
    cwd: str = "",
    model: str = "",
    max_turns: int = 20,
    max_budget_usd: float = 1.0,
    timeout: int = 300,
    allowed_tools: str = "",
    permission_mode: str = "",
    resume: str = "",
) -> str:
    task_text = str(task or "").strip()
    if not task_text:
        return "claude_code failed: task is empty"
    try:
        workdir = _workspace_dir(workspace, cwd)
    except ValueError as exc:
        return f"claude_code failed: {exc}"
    try:
        cfg = resolve_claude_provider(model)
    except Exception as exc:
        return f"claude_code failed: {exc}"
    mode = (
        str(permission_mode or "").strip()
        or str(os.environ.get("AGENT3_CLAUDE_CODE_PERMISSION_MODE") or "").strip()
        or _DEFAULT_MODE
    )
    if mode == "bypassPermissions":
        return "claude_code failed: permission_mode bypassPermissions is disabled"
    if mode not in _SAFE_MODES:
        mode = _DEFAULT_MODE
    try:
        # optional extra: absent in CI's install set and in slim deployments
        import claude_agent_sdk  # pyright: ignore[reportMissingImports]
    except ImportError:
        return (
            "claude_code unavailable: install the optional extra with "
            "`pip install 'agent3[claude]'`"
        )
    try:
        turns = max(1, min(100, int(max_turns)))
    except (TypeError, ValueError):
        turns = 20
    try:
        budget = float(max_budget_usd)
    except (TypeError, ValueError):
        budget = 1.0
    budget = min(100.0, max(0.05, budget))
    try:
        wall = max(10, min(1800, int(timeout)))
    except (TypeError, ValueError):
        wall = 300

    kwargs: dict[str, Any] = {
        "cwd": str(workdir),
        "model": cfg.model_id,
        "env": build_sdk_env(cfg),
        "max_turns": turns,
        "max_budget_usd": budget,
        "allowed_tools": _parse_allowed(allowed_tools),
        "permission_mode": mode,
        "setting_sources": [],
        "strict_mcp_config": True,
        "mcp_servers": {},
    }
    if str(resume or "").strip():
        kwargs["resume"] = str(resume).strip()
    cli_path = str(os.environ.get("AGENT3_CLAUDE_CODE_CLI") or "").strip()
    if cli_path:
        kwargs["cli_path"] = cli_path

    start = time.monotonic()

    async def collect() -> tuple[list[str], Any, str]:
        texts: list[str] = []
        final: Any = None
        session_id = ""
        async with asyncio.timeout(wall):
            async for message in claude_agent_sdk.query(
                prompt=task_text,
                options=claude_agent_sdk.ClaudeAgentOptions(**kwargs),
            ):
                if isinstance(message, claude_agent_sdk.AssistantMessage):
                    if getattr(message, "session_id", None):
                        session_id = str(message.session_id)
                    texts.extend(
                        str(block.text)
                        for block in message.content
                        if isinstance(block, claude_agent_sdk.TextBlock)
                    )
                elif isinstance(message, claude_agent_sdk.ResultMessage):
                    final = message
                    if getattr(message, "session_id", None):
                        session_id = str(message.session_id)
        return texts, final, session_id

    try:
        texts, final, session_id = _run_async(collect(), float(wall))
    except TimeoutError:
        return f"claude_code timed out after {wall}s"
    except Exception as exc:
        return f"claude_code failed: {type(exc).__name__}: {exc}"
    return _format_result(
        cfg,
        texts=texts,
        final=final,
        session_id=session_id,
        elapsed_s=time.monotonic() - start,
    )


def make_claude_code_tools(workspace: Path | str | None = None) -> list[Any]:
    root = workspace

    @tool
    def claude_code(
        task: str,
        cwd: str = ".",
        model: str = "",
        max_turns: int = 20,
        max_budget_usd: float = 1.0,
        timeout: int = 300,
        allowed_tools: str = "",
        permission_mode: str = "",
        resume: str = "",
    ) -> str:
        """Run an autonomous coding task with Claude Code (Claude Agent SDK).

        Use for multi-file coding, debugging, or running tests inside the workspace.
        The subprocess uses agent3's configured LLM provider through its
        Anthropic-compatible endpoint.  Prefer this only when a task really needs
        a nested coding agent; it costs extra model tokens and takes minutes.

        Args:
            task: The complete coding task / prompt.
            cwd: Working directory relative to the workspace (must stay inside it).
            model: Optional provider/model override (default: agent3 default model).
            max_turns: Max agent turns (1-100, default 20).
            max_budget_usd: Claude Code budget cap in USD (0.05-100, default 1.0).
            timeout: Wall-clock timeout in seconds (10-1800, default 300).
            allowed_tools: Comma/space list of auto-approved Claude Code tools
                (default Read,Write,Edit,Bash; tools not listed are denied).
            permission_mode: plan/default/acceptEdits/dontAsk/auto (default dontAsk;
                bypassPermissions is always rejected).
            resume: Optional Claude Agent SDK session id to resume.
        """
        return _call_claude_code(
            workspace=root,
            task=task,
            cwd=cwd,
            model=model,
            max_turns=max_turns,
            max_budget_usd=max_budget_usd,
            timeout=timeout,
            allowed_tools=allowed_tools,
            permission_mode=permission_mode,
            resume=resume,
        )

    return [claude_code]


def register(api: Any) -> None:
    """Register ``claude_code`` when AGENT3_CLAUDE_CODE=1 (caller also needs AGENT3_PLUGIN_TOOLS=1)."""
    if not claude_code_enabled():
        return
    for plugin_tool in make_claude_code_tools(api.workspace):
        api.register_tool(plugin_tool)
