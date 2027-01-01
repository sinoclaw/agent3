"""Triage of turn-invoke failures: is a model fallback worth trying?

The turn engine used to switch to ``fallback_model`` on *any* exception, so a local
bug (an ``OSError``, a validation error, a bad tool) re-ran the whole turn on the
backup model and burned tokens for a failure the fallback cannot fix.  Only provider
or network faults — where a different model/endpoint can plausibly succeed — should
trigger it.  See ``test_errors.py``.
"""

from __future__ import annotations

from collections.abc import Iterator

#: HTTP statuses that mean "the provider/model had a transient problem".
RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524})

#: HTTP statuses that mean "this endpoint/credential will keep refusing" (no fallback
#: on the same endpoint can help — e.g. 402 Insufficient Balance on a shared key).
AUTH_STATUS = frozenset({401, 402, 403})

#: exception class names from the provider/HTTP stacks (imported lazily by the LLM
#: clients, so they are matched by name rather than isinstance).
_MODEL_ERROR_NAMES = frozenset(
    {
        "APIConnectionError",
        "APITimeoutError",
        "APIError",
        "APIStatusError",
        "Timeout",
        "TimeoutException",
        "ConnectError",
        "ConnectTimeout",
        "ReadTimeout",
        "WriteTimeout",
        "RemoteProtocolError",
        "NetworkError",
        "RateLimitError",
        "RateLimitException",
        "InternalServerError",
        "ServiceUnavailableError",
        "BadGatewayError",
    }
)


def _chain(exc: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen and len(seen) < 8:
        seen.add(id(cur))
        yield cur
        cur = cur.__cause__ or cur.__context__


def status_code(exc: BaseException) -> int | None:
    """HTTP status carried by an exception (or its cause chain), if any."""
    for e in _chain(exc):
        for attr in ("status_code", "http_status", "code"):
            val = getattr(e, attr, None)
            if isinstance(val, int) and 100 <= val <= 599:
                return val
        resp = getattr(e, "response", None)
        val = getattr(resp, "status_code", None)
        if isinstance(val, int) and 100 <= val <= 599:
            return val
    return None


def error_class(exc: BaseException) -> str:
    """Short label for logs/obs: ``<ClassName>[<status>]``."""
    status = status_code(exc)
    return f"{type(exc).__name__}[{status}]" if status is not None else type(exc).__name__


def is_model_error(exc: BaseException) -> bool:
    """True when the failure is a provider/network fault (fallback candidates only).

    An explicit HTTP status decides: 429/5xx is transient, 400/401/402/403 is not.
    Only when the exception carries no status do we fall back to the class name
    (``APIConnectionError``, ``APITimeoutError``, ``ConnectError`` …).
    """
    status = status_code(exc)
    if status is not None:
        return status in RETRYABLE_STATUS
    return any(
        isinstance(e, (TimeoutError, ConnectionError)) or type(e).__name__ in _MODEL_ERROR_NAMES
        for e in _chain(exc)
    )


def same_endpoint(
    primary_base_url: str, fallback_base_url: str, primary_api_key: str, fallback_api_key: str
) -> bool:
    """Does the fallback live on the primary's endpoint with the primary's credential?

    A fallback with no explicit base_url/key inherits the primary's, so an auth or
    balance refusal would just repeat itself.
    """
    pb = (primary_base_url or "").rstrip("/")
    fb = (fallback_base_url or "").rstrip("/")
    pk = primary_api_key or ""
    fk = fallback_api_key or ""
    endpoint_same = bool(pb) and (not fb or fb == pb)
    key_same = not fk or (bool(pk) and fk == pk)
    return endpoint_same and key_same


def fallback_verdict(
    exc: BaseException,
    *,
    primary_model: str,
    fallback_model: str,
    primary_base_url: str = "",
    fallback_base_url: str = "",
    primary_api_key: str = "",
    fallback_api_key: str = "",
) -> tuple[bool, str]:
    """``(allowed, reason)`` — may this failure be retried on the fallback model?"""
    if not fallback_model:
        return False, "no fallback model configured"
    shared = same_endpoint(primary_base_url, fallback_base_url, primary_api_key, fallback_api_key)
    if not is_model_error(exc):
        if status_code(exc) in AUTH_STATUS and shared:
            return False, f"endpoint/credential refused the request ({error_class(exc)})"
        return False, f"not a model/network error ({error_class(exc)})"
    if fallback_model == primary_model and shared:
        return False, "fallback would repeat the same model on the same endpoint"
    return True, ""
