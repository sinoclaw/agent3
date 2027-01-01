"""Profile-scoped credential resolution for multi-profile gateway routing.

Each routed profile gets its own immutable secret mapping built from its
``.env`` / ``gateway.env`` (never merged into ``os.environ``).  When multiplexing
is active, credential reads without a bound scope fail closed instead of
falling back to the launch process environment.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token

#: process describes the deployment mode; context var supports scoped tests/background jobs
_MULTIPLEX_STATE: dict[str, bool] = {"active": False}
_MULTIPLEX_CONTEXT: ContextVar[bool] = ContextVar("agent3_multiplex_context", default=False)
_SECRET_SCOPE: ContextVar[Mapping[str, str] | None] = ContextVar(
    "agent3_secret_scope", default=None
)

#: process-describing names that are not agent credentials (mirrors Hermes' global allowlist)
_ALLOWLIST = frozenset(
    {
        "AGENT3_HOME",
        "AGENT3_PROFILE",
        "AGENT3_SELF_DIR",
        "AGENT3_WORKSPACE",
        "HERMES_HOME",
        "HOME",
        "LANG",
        "LC_ALL",
        "PATH",
        "TMPDIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
    }
)


class UnscopedSecretError(RuntimeError):
    """A credential was read under multiplexing with no profile scope installed."""

    def __init__(self, name: str) -> None:
        super().__init__(
            f"agent3: credential {name!r} read in multiplex mode with no profile secret scope"
        )
        self.name = name


def set_multiplex_active(active: bool) -> None:
    _MULTIPLEX_STATE["active"] = bool(active)


def is_multiplex_active() -> bool:
    return _MULTIPLEX_STATE["active"] or _MULTIPLEX_CONTEXT.get()


@contextmanager
def multiplex_context(active: bool = True) -> Iterator[None]:
    token = _MULTIPLEX_CONTEXT.set(bool(active))
    try:
        yield
    finally:
        _MULTIPLEX_CONTEXT.reset(token)


def set_secret_scope(mapping: Mapping[str, str] | None) -> Token[Mapping[str, str] | None]:
    value = dict(mapping) if mapping is not None else None
    return _SECRET_SCOPE.set(value)


def reset_secret_scope(token: Token[Mapping[str, str] | None]) -> None:
    _SECRET_SCOPE.reset(token)


def current_secret_scope() -> Mapping[str, str] | None:
    return _SECRET_SCOPE.get()


def restore_secret_scope(mapping: Mapping[str, str] | None) -> None:
    _SECRET_SCOPE.set(dict(mapping) if mapping is not None else None)


@contextmanager
def secret_scope(mapping: Mapping[str, str] | None) -> Iterator[None]:
    if mapping is None:
        yield
        return
    token = set_secret_scope(mapping)
    try:
        yield
    finally:
        reset_secret_scope(token)


def get_secret(name: str, default: str = "") -> str:
    """Resolve a credential: global allowlist → bound scope → os.environ.

    In multiplex mode an unbound read raises :class:`UnscopedSecretError`; a bound
    scope never falls through to the launch process environment.
    """
    if name in _ALLOWLIST:
        return os.environ.get(name, default)
    scope = _SECRET_SCOPE.get()
    if scope is not None:
        return str(scope.get(name, default) or "").strip()
    if is_multiplex_active():
        raise UnscopedSecretError(name)
    from ..infra import config as _config

    value = _config.env(name)
    return str(value if value else default).strip()
