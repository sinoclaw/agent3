"""Context-local profile scope (home + secret mapping) for routed turns/threads."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

from . import secret_scope


@contextmanager
def profile_scope(
    profile: str | None,
    home: Path | str | None,
    secrets: Mapping[str, str] | None,
    env_overrides: Mapping[str, str] | None = None,
) -> Iterator[None]:
    """Bind a profile's home override, secret mapping and env policy; restore on exit."""
    from ..infra import config

    home_token = profile_token = None
    if profile is not None or home is not None:
        home_token, profile_token = config.set_context_profile(
            profile or "", Path(home) if home is not None else None
        )
    secret_token = secret_scope.set_secret_scope(secrets) if secrets is not None else None
    env_token = config.set_context_env(dict(env_overrides)) if env_overrides else None
    try:
        yield
    finally:
        if env_token is not None:
            config.reset_context_env(env_token)
        if secret_token is not None:
            secret_scope.reset_secret_scope(secret_token)
        if home_token is not None:
            config.reset_context_profile(home_token, profile_token)
