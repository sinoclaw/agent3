"""Trace middleware: a span per model call and per tool call.

Sits at the outside of the middleware stack so its timings include the whole
inner chain (security policy, budget, progress, steering, loop guard, hooks).
Rows land in ``<session>/trace.jsonl`` via :mod:`agent3.infra.trace`; a turn with
22 model calls and 30 tool calls becomes 52 rows with their own latency, tokens
and cost instead of one aggregate line.
"""

from __future__ import annotations

import time
from typing import Any

from ..infra import trace
from .llm import cache_read_of, cost_cny


def model_name_of(model: Any) -> str:
    """Best-effort model id of a (possibly bound) chat model object."""
    for obj in (model, getattr(model, "bound", None), getattr(model, "model", None)):
        if obj is None:
            continue
        for attr in ("model_name", "model", "model_id"):
            value = getattr(obj, attr, None)
            if isinstance(value, str) and value:
                return value
    return ""


def _response_usage(response: Any) -> tuple[int, int, int]:
    """(prompt_tokens, completion_tokens, cache_read_tokens) of one model response."""
    messages = getattr(response, "result", None)
    if messages is None:
        messages = [response]
    pt = ct = cr = 0
    for m in messages or []:
        usage = getattr(m, "usage_metadata", None) or {}
        pt += int(usage.get("input_tokens") or 0)
        ct += int(usage.get("output_tokens") or 0)
        cr += cache_read_of(usage)
    return pt, ct, cr


def _requested_tools(response: Any) -> list[str]:
    names: list[str] = []
    messages = getattr(response, "result", None)
    if messages is None:
        messages = [response]
    for m in messages or []:
        for tc in getattr(m, "tool_calls", None) or []:
            name = tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", "")
            if name:
                names.append(str(name))
    return names


def make_trace_middleware(model_name: str = ""):
    """Build the ``AgentMiddleware`` that records one span per model/tool call."""
    from langchain.agents.middleware.types import AgentMiddleware

    class TraceMiddleware(AgentMiddleware):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__()
            self.tools = []

        def wrap_model_call(self, request, handler):
            name = model_name or model_name_of(getattr(request, "model", None)) or "llm"
            t0 = time.perf_counter()
            try:
                response = handler(request)
            except Exception as exc:
                trace.record_span(
                    "llm",
                    name,
                    duration_ms=round((time.perf_counter() - t0) * 1000),
                    status="error",
                    error=f"{type(exc).__name__}: {str(exc)[:300]}",
                )
                raise
            pt, ct, cr = _response_usage(response)
            requested = _requested_tools(response)
            trace.record_span(
                "llm",
                name,
                duration_ms=round((time.perf_counter() - t0) * 1000),
                prompt_tokens=pt,
                completion_tokens=ct,
                cache_read_tokens=cr,
                cost_cny=cost_cny(name, pt, ct, cr),
                tools_requested=requested,
                status="ok",
            )
            return response

        def wrap_tool_call(self, request, handler):
            call = getattr(request, "tool_call", None) or {}
            name = str(call.get("name") or "tool")
            t0 = time.perf_counter()
            try:
                result = handler(request)
            except Exception as exc:
                trace.record_span(
                    "tool",
                    name,
                    duration_ms=round((time.perf_counter() - t0) * 1000),
                    args_sha=trace.digest_args(call.get("args") or {}),
                    status="error",
                    error=f"{type(exc).__name__}: {str(exc)[:300]}",
                )
                raise
            content = getattr(result, "content", result)
            trace.record_span(
                "tool",
                name,
                duration_ms=round((time.perf_counter() - t0) * 1000),
                args_sha=trace.digest_args(call.get("args") or {}),
                result_chars=len(str(content or "")),
                status="ok",
            )
            return result

    return TraceMiddleware()
