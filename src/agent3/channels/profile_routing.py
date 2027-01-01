"""Route inbound IM messages to isolated agent³ profiles (Hermes-style profile_routes)."""

from __future__ import annotations

from typing import Any

from ..infra.config import ProfileRouteSpec


def _bot_key(name: str | None) -> str:
    value = str(name or "").strip()
    return "" if not value or value == "default" else value


def message_identity(message: Any) -> dict[str, str]:
    """Extract normalized routing keys from an octop-gateway InboundMessage.

    The octop-gateway surface is normalized (channel + subject + subject metadata), so
    Hermes discriminators map as: platform→channel_type, chat_id→subject_id (or the
    parent chat id when the subject is a thread), user_id→metadata.sender_id (direct
    chats fall back to the subject), thread_id/guild_id→subject metadata.
    """
    subject = getattr(message, "channel_subject", None)
    subject_id = str(getattr(subject, "subject_id", "") or "").strip() if subject else ""
    chat_type = str(getattr(subject, "chat_type", "") or "").strip() if subject else ""
    metadata = getattr(subject, "metadata", None)
    meta = metadata if isinstance(metadata, dict) else {}

    def _meta(*keys: str) -> str:
        for key in keys:
            value = meta.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
        return ""

    channel_type = str(getattr(message, "channel_type", "") or "").strip()
    sender_id = _meta("sender_id", "user_id")
    if not sender_id and chat_type.lower() in {"direct", "dm", "private", "single"}:
        sender_id = subject_id
    return {
        "channel_id": str(getattr(message, "channel_id", "") or "").strip(),
        "channel_type": channel_type,
        "platform": channel_type,
        "subject_id": subject_id,
        "chat_id": subject_id,
        "parent_chat_id": _meta("parent_chat_id", "parent_id"),
        "chat_type": chat_type,
        "user_id": sender_id,
        "thread_id": _meta("thread_id"),
        "guild_id": _meta("guild_id", "guild"),
    }


def match_profile_route(
    message: Any,
    routes: list[ProfileRouteSpec] | tuple[ProfileRouteSpec, ...],
    *,
    bot_profile: str | None = None,
) -> ProfileRouteSpec | None:
    """Return the most specific matching route (all declared fields must match)."""
    ident = message_identity(message)
    owner_key = _bot_key(bot_profile)
    for route in sorted(routes, key=lambda r: r.specificity, reverse=True):
        if not route.enabled:
            continue
        # Hermes semantics: an unset bot_profile targets the default/shared bot
        if _bot_key(route.bot_profile) != owner_key:
            continue
        if route.channel_id and route.channel_id != ident["channel_id"]:
            continue
        if route.channel_type and route.channel_type != ident["channel_type"]:
            continue
        if route.platform and route.platform != ident["platform"]:
            continue
        if route.subject_id and route.subject_id != ident["subject_id"]:
            continue
        if route.chat_type and route.chat_type != ident["chat_type"]:
            continue
        if route.user_id and route.user_id != ident["user_id"]:
            continue
        if route.chat_id and route.chat_id not in (ident["chat_id"], ident["parent_chat_id"]):
            continue
        if route.thread_id and route.thread_id != ident["thread_id"]:
            continue
        if route.guild_id and route.guild_id != ident["guild_id"]:
            continue
        return route
    return None
