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

    prev_profile, prev_home = config.context_profile()
    prev_secret = secret_scope.current_secret_scope()
    prev_env = config.context_env_overrides()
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
        try:
            if env_token is not None:
                config.reset_context_env(env_token)
            if secret_token is not None:
                secret_scope.reset_secret_scope(secret_token)
            if home_token is not None:
                config.reset_context_profile(home_token, profile_token)
        except ValueError:
            # Async generators can be closed from a different Context than the one that
            # created the tokens; restore the saved values directly instead of raising.
            config.restore_context_env(prev_env)
            secret_scope.restore_secret_scope(prev_secret)
            config.restore_context_profile(prev_profile, prev_home)
