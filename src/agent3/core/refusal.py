"""Keep provider refusals as ordinary assistant replies.

deepagents >=0.7.35 appends ``ModelRefusalMiddleware``, which turns a provider
refusal into ``ModelRefusalError`` and fails the turn.  create_deep_agent
replaces a middleware by its ``name``, so registering this pass-through under
the same name keeps the refusal content visible as the model's answer.
Adapted from TencentCloud/octop-harness (MIT) ``middleware/model_refusal.py``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import ModelRefusalMiddleware


class RefusalPassthroughMiddleware(ModelRefusalMiddleware):
    @property
    def name(self) -> str:
        return "ModelRefusalMiddleware"

    def wrap_model_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        return handler(request)

    async def awrap_model_call(self, request: Any, handler: Callable[[Any], Awaitable[Any]]) -> Any:
        return await handler(request)
