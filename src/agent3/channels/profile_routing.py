"""Route inbound IM messages to isolated agent³ profiles (Hermes-style profile_routes)."""

from __future__ import annotations

from typing import Any

from ..infra.config import ProfileRouteSpec


def message_identity(message: Any) -> dict[str, str]:
    """Extract normalized routing keys from an octop-gateway InboundMessage."""
    subject = getattr(message, "channel_subject", None)
    return {
        "channel_id": str(getattr(message, "channel_id", "") or "").strip(),
        "channel_type": str(getattr(message, "channel_type", "") or "").strip(),
        "subject_id": str(getattr(subject, "subject_id", "") or "").strip()
        if subject is not None
        else "",
        "chat_type": str(getattr(subject, "chat_type", "") or "").strip()
        if subject is not None
        else "",
    }


def match_profile_route(
    message: Any, routes: list[ProfileRouteSpec] | tuple[ProfileRouteSpec, ...]
) -> ProfileRouteSpec | None:
    """Return the most specific matching route (all declared fields must match)."""
    ident = message_identity(message)
    for route in sorted(routes, key=lambda r: r.specificity, reverse=True):
        if route.channel_id and route.channel_id != ident["channel_id"]:
            continue
        if route.channel_type and route.channel_type != ident["channel_type"]:
            continue
        if route.subject_id and route.subject_id != ident["subject_id"]:
            continue
        if route.chat_type and route.chat_type != ident["chat_type"]:
            continue
        return route
    return None
