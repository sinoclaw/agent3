"""A gateway processor that routes each inbound message to a per-profile processor."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from ..infra.config import ProfileRouteSpec
from .profile_routing import match_profile_route, message_identity

log = logging.getLogger("agent3.gateway")


class ProfileRouterProcessor:
    """Delegate ``__call__``/pre-lock handlers to a profile-specific Agent3Processor.

    The base processor handles unmatched messages.  Each profile processor owns its
    profile home, skills, output/sessions, memory bank and cron store; routing is
    based on the top-level ``profile_routes`` in the gateway YAML.
    """

    def __init__(
        self,
        base: Any,
        profiles: dict[str, Any],
        routes: list[ProfileRouteSpec] | tuple[ProfileRouteSpec, ...],
        channel_owners: dict[str, str] | None = None,
    ) -> None:
        self.base = base
        self.profiles = dict(profiles)
        self.routes = tuple(routes)
        # channels loaded from <profile>/gateway.yaml belong to that profile's bot
        self.channel_owners = dict(channel_owners or {})
        self.processors: list[Any] = [base, *self.profiles.values()]
        self._manager: Any = None
        self._loop: Any = None

    @property
    def manager(self) -> Any:
        return self._manager

    @manager.setter
    def manager(self, value: Any) -> None:
        self._manager = value
        for proc in self.processors:
            proc.manager = value

    @property
    def _loop(self) -> Any:  # type: ignore[no-redef]
        return self._loop_value

    @_loop.setter
    def _loop(self, value: Any) -> None:
        self._loop_value = value
        for proc in self.processors:
            proc._loop = value

    @property
    def output_dir(self) -> Any:
        return self.base.output_dir

    @property
    def cron_store(self) -> Any:
        return getattr(self.base, "cron_store", None)

    @cron_store.setter
    def cron_store(self, value: Any) -> None:
        self.base.cron_store = value

    @property
    def retention_days(self) -> float:
        return float(getattr(self.base, "retention_days", 0) or 0)

    @property
    def engine(self) -> Any:
        return self.base.engine

    def resolve(self, message: Any) -> Any:
        owner = self.channel_owners.get(message_identity(message)["channel_id"])
        if owner:
            proc = self.profiles.get(owner)
            if proc is not None:
                return proc
        route = match_profile_route(message, self.routes, bot_profile=owner)
        if route is None:
            return self.base
        proc = self.profiles.get(route.profile)
        if proc is None:  # startup validation should prevent this; fail closed to base
            log.warning("profile route to missing profile %r — using base processor", route.profile)
            return self.base
        return proc

    async def __call__(self, message: Any) -> AsyncIterator[Any]:
        proc = self.resolve(message)
        profile = getattr(proc, "profile_name", None) or "default"
        log.info(
            "profile route: session=%s profile=%s",
            self.base.session_key(message),
            profile,
        )
        async for event in proc(message):
            yield event

    async def handle_pre_lock_inbound(self, channel: Any, message: Any) -> bool:
        return bool(await self.resolve(message).handle_pre_lock_inbound(channel, message))

    def _run_turn(self, key: str, text: str, on_delta: Any = None) -> str:
        return self.base._run_turn(key, text, on_delta=on_delta)

    def run_turn_for_profile(self, profile: str, key: str, text: str, on_delta: Any = None) -> str:
        """Run a turn on a named profile (used by A2A peer -> profile routing)."""
        if profile in ("", "default"):
            return self.base._run_turn(key, text, on_delta=on_delta)
        proc = self.profiles.get(profile)
        if proc is None:
            raise ValueError(f"unknown profile {profile!r} for A2A peer route")
        log.info("a2a profile route: session=%s profile=%s", key, profile)
        return proc._run_turn(key, text, on_delta=on_delta)

    def session_key(self, message: Any) -> str:
        return self.base.session_key(message)
