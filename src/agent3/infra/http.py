"""Shared HTTP helper — one place for timeouts, retries and error types.

Every tool/gateway call goes through :func:`request`/:func:`get`/:func:`post` so
a hung upstream cannot wedge a turn forever and transient failures are retried
with backoff (GET/HEAD always; POST only when ``retry_post=True`` because a
retry can duplicate a side effect).
"""

from __future__ import annotations

import base64
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

DEFAULT_TIMEOUT = 30.0
DEFAULT_RETRIES = 2
RETRY_STATUS = frozenset({502, 503, 504})
_MAX_BODY = 400


class HttpError(RuntimeError):
    """A failed HTTP call (status >= 400, or transport error after retries)."""

    def __init__(
        self,
        method: str,
        url: str,
        status: int | None = None,
        body: str = "",
        cause: BaseException | None = None,
    ) -> None:
        self.method = method.upper()
        self.url = url
        self.status = status
        self.body = body
        self.cause = cause
        detail = (
            f"HTTP {status}" if status is not None else type(cause).__name__ if cause else "error"
        )
        super().__init__(
            f"{self.method} {urlparse(url).netloc}{urlparse(url).path} → {detail}: {body[:_MAX_BODY]}".strip()
        )


def request(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    params: Mapping[str, Any] | None = None,
    json: Any = None,
    data: Any = None,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
    backoff: float = 0.5,
    retry_post: bool = False,
    follow_redirects: bool = True,
) -> Any:
    """Perform an HTTP request and return the ``httpx.Response`` (status < 400).

    Retries connection errors/timeouts and 502/503/504 responses on
    GET/HEAD (plus POST when ``retry_post=True``).  Raises :class:`HttpError`
    for the final failure.
    """
    import httpx

    from ..core import egress

    egress.check(url)  # raises EgressBlocked (never retried)
    verb = method.upper()
    attempts = max(0, int(retries)) + 1
    retryable_method = verb in ("GET", "HEAD") or retry_post
    last: HttpError | None = None
    for attempt in range(attempts):
        try:
            with httpx.Client(timeout=timeout, follow_redirects=follow_redirects) as client:
                resp = client.request(
                    verb, url, headers=dict(headers or {}), params=params, json=json, data=data
                )
        except (
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.RemoteProtocolError,
            httpx.ReadError,
        ) as exc:
            last = HttpError(verb, url, cause=exc)
            if not retryable_method:
                raise last from exc
        except httpx.HTTPError as exc:
            raise HttpError(verb, url, cause=exc) from exc
        else:
            if resp.status_code >= 400:
                err = HttpError(verb, url, resp.status_code, resp.text[:600])
                if retryable_method and resp.status_code in RETRY_STATUS:
                    last = err
                else:
                    raise err
            else:
                return resp
        if attempt + 1 < attempts:
            time.sleep(backoff * (2**attempt))
    assert last is not None
    raise last


def get(url: str, **kwargs: Any) -> Any:
    return request("GET", url, **kwargs)


def post(url: str, **kwargs: Any) -> Any:
    return request("POST", url, **kwargs)


def get_json(url: str, **kwargs: Any) -> Any:
    return get(url, **kwargs).json()


def post_json(url: str, **kwargs: Any) -> Any:
    return post(url, **kwargs).json()


def fetch_bytes(
    url: str, *, timeout: float = DEFAULT_TIMEOUT, retries: int = 1
) -> tuple[bytes, str]:
    """Download ``url`` → ``(content, mime_type)``."""
    resp = get(url, timeout=timeout, retries=retries)
    mime = (resp.headers.get("content-type", "") or "").split(";")[
        0
    ].strip() or "application/octet-stream"
    return resp.content, mime


def data_uri(b64: str, mime: str) -> str:
    """Small helper for vision payloads."""
    return f"data:{mime};base64,{b64}"


def decode_data_uri(value: str) -> tuple[bytes, str]:
    header, _, payload = value.partition(",")
    mime = header[5:].split(";")[0] if header.startswith("data:") else "application/octet-stream"
    return base64.b64decode(payload), mime or "application/octet-stream"


def save_bytes(dest: Path, raw: bytes) -> Path:
    """Atomic write of binary data (temp file + rename)."""
    import os

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + f".tmp{os.getpid()}")
    tmp.write_bytes(raw)
    tmp.replace(dest)
    return dest
