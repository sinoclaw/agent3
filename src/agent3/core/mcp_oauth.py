"""OAuth 2.0 (PKCE + dynamic client registration) for remote MCP servers.

Adapted from TencentCloud/Octop (MIT) connector OAuth helpers.  Runtime MCP
calls use stored access tokens; ``agent3 mcp auth`` performs the interactive
authorization-code flow.  Tokens live in ``$AGENT3_HOME/mcp_oauth.json`` (0600)
so they never appear in mcp.json or logs.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
import urllib.parse
from pathlib import Path
from typing import Any

from ..infra import config
from .ssrf import UnsafeAgentFetchUrlError, validate_agent_fetch_url

DEFAULT_REDIRECT_URI = "http://127.0.0.1:8765/callback"
_TOKEN_HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded",
    "Accept": "application/json",
}
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class McpOAuthError(RuntimeError):
    """Raised when an MCP OAuth flow or token refresh fails."""


def s256_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def new_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    return verifier, s256_challenge(verifier)


def store_path() -> Path:
    raw = config.env("AGENT3_MCP_OAUTH_STORE", "").strip()
    return Path(raw).expanduser() if raw else config.agent3_home() / "mcp_oauth.json"


def load_store() -> dict[str, Any]:
    p = store_path()
    if not p.is_file():
        return {"version": 1, "pending": {}, "servers": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise McpOAuthError(f"invalid MCP OAuth store {p}: {exc}") from exc
    if not isinstance(data, dict):
        return {"version": 1, "pending": {}, "servers": {}}
    data.setdefault("pending", {})
    data.setdefault("servers", {})
    return data


def save_store(data: dict[str, Any]) -> Path:
    p = store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    os.chmod(p, 0o600)
    return p


def _validate_endpoint(url: str, field: str) -> str:
    text = str(url or "").strip()
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme != "https":
        raise McpOAuthError(f"{field} must be an https URL")
    try:
        validate_agent_fetch_url(text)
    except UnsafeAgentFetchUrlError as exc:
        raise McpOAuthError(f"{field}: {exc}") from exc
    return text


def _request(method: str, url: str, **kwargs: Any) -> Any:
    """HTTP helper (tests monkeypatch this)."""
    _validate_endpoint(url, "oauth endpoint")
    import httpx

    with httpx.Client(timeout=kwargs.pop("timeout", 30.0), follow_redirects=True) as client:
        return client.request(method, url, **kwargs)


def _is_local_mcp_url(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in _LOCAL_HOSTS:
        return True
    try:
        import ipaddress

        return ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _protected_resource_urls(mcp_url: str) -> list[str]:
    parsed = urllib.parse.urlparse(mcp_url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    out: list[str] = []
    path = parsed.path or ""
    if path and path != "/":
        out.append(urllib.parse.urljoin(base, f"/.well-known/oauth-protected-resource{path}"))
    out.append(urllib.parse.urljoin(base, "/.well-known/oauth-protected-resource"))
    return out


def discover_issuer(mcp_url: str) -> str:
    for url in _protected_resource_urls(mcp_url):
        try:
            resp = _request("GET", url, timeout=15.0)
            if resp.status_code >= 400:
                continue
            data = resp.json()
            servers = data.get("authorization_servers") if isinstance(data, dict) else None
            if isinstance(servers, list) and servers:
                return str(servers[0]).rstrip("/")
        except Exception:  # noqa: S112 - probe errors are expected and fall through
            continue
    parsed = urllib.parse.urlparse(mcp_url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _metadata_urls(issuer: str) -> list[str]:
    parsed = urllib.parse.urlparse(issuer)
    path = parsed.path.rstrip("/")
    return [
        f"{parsed.scheme}://{parsed.netloc}/.well-known/oauth-authorization-server{path}",
        f"{parsed.scheme}://{parsed.netloc}/.well-known/openid-configuration{path}",
    ]


def discover_oauth_metadata(mcp_url: str, *, issuer: str = "") -> dict[str, Any]:
    """Fetch RFC 8414/OIDC authorization-server metadata for an MCP endpoint."""
    iss = (issuer or "").strip().rstrip("/") or discover_issuer(mcp_url)
    last_error = ""
    for url in _metadata_urls(iss):
        try:
            resp = _request("GET", url, timeout=20.0)
            if resp.status_code >= 400:
                last_error = f"HTTP {resp.status_code}"
                continue
            data = resp.json()
            if not isinstance(data, dict):
                last_error = "metadata is not a JSON object"
                continue
            if not data.get("authorization_endpoint") or not data.get("token_endpoint"):
                last_error = "metadata missing endpoints"
                continue
            data["issuer"] = iss
            _validate_endpoint(str(data["authorization_endpoint"]), "authorization_endpoint")
            _validate_endpoint(str(data["token_endpoint"]), "token_endpoint")
            if data.get("registration_endpoint"):
                _validate_endpoint(str(data["registration_endpoint"]), "registration_endpoint")
            return data
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
    raise McpOAuthError(f"OAuth discovery failed for {iss}: {last_error or 'no metadata'}")


def register_client(
    metadata: dict[str, Any], *, redirect_uri: str, client_name: str = "agent3 MCP"
) -> tuple[str, str]:
    endpoint = str(metadata.get("registration_endpoint") or "").strip()
    if not endpoint:
        raise McpOAuthError(
            "server does not support dynamic client registration; set oauth.client_id"
        )
    methods = metadata.get("token_endpoint_auth_methods_supported") or []
    auth_method = "none" if "none" in methods else "client_secret_post"
    payload = {
        "client_name": client_name,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": auth_method,
    }
    resp = _request("POST", endpoint, json=payload, timeout=20.0)
    if resp.status_code >= 400:
        raise McpOAuthError(f"dynamic client registration failed: HTTP {resp.status_code}")
    data = resp.json()
    if not isinstance(data, dict) or not data.get("client_id"):
        raise McpOAuthError("dynamic client registration response missing client_id")
    return str(data["client_id"]), str(data.get("client_secret") or "")


def build_authorize_url(
    metadata: dict[str, Any],
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    scope: str | None = None,
    resource: str | None = None,
) -> str:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if scope:
        params["scope"] = scope
    if resource:
        params["resource"] = resource
    endpoint = urllib.parse.urlparse(str(metadata["authorization_endpoint"]))
    query = urllib.parse.urlencode(params)
    if endpoint.query:
        query = f"{endpoint.query}&{query}"
    return endpoint._replace(query=query).geturl()


def _normalize_tokens(body: dict[str, Any], *, fallback_refresh: str = "") -> dict[str, Any]:
    if not isinstance(body, dict) or not body.get("access_token"):
        raise McpOAuthError("token response missing access_token")
    expires_in = int(body.get("expires_in") or 0)
    return {
        "access_token": str(body["access_token"]),
        "refresh_token": str(body.get("refresh_token") or fallback_refresh or ""),
        "expires_at": int(time.time()) + expires_in if expires_in else None,
        "token_type": str(body.get("token_type") or "Bearer"),
    }


def _token_request(token_endpoint: str, data: dict[str, str]) -> dict[str, Any]:
    resp = _request("POST", token_endpoint, data=data, headers=_TOKEN_HEADERS, timeout=30.0)
    if resp.status_code >= 400:
        detail = str(getattr(resp, "text", "") or "")[:300]
        raise McpOAuthError(f"token endpoint failed: HTTP {resp.status_code} {detail}".strip())
    return _normalize_tokens(resp.json())


def start_auth(
    server_name: str,
    mcp_url: str,
    oauth: dict[str, Any] | None = None,
    *,
    redirect_uri: str = "",
) -> dict[str, Any]:
    cfg = dict(oauth or {})
    url = str(mcp_url or "").strip()
    if not url:
        raise McpOAuthError("server has no url")
    if _is_local_mcp_url(url):
        raise McpOAuthError(
            "OAuth is for public HTTPS MCP servers; local/LAN MCP uses headers/stdio"
        )
    metadata = discover_oauth_metadata(url, issuer=str(cfg.get("issuer") or ""))
    redirect = redirect_uri or str(cfg.get("redirect_uri") or "") or DEFAULT_REDIRECT_URI
    client_id = str(cfg.get("client_id") or "").strip()
    client_secret = str(cfg.get("client_secret") or "").strip()
    if not client_id:
        client_id, client_secret = register_client(metadata, redirect_uri=redirect)
    verifier, challenge = new_pkce_pair()
    state = secrets.token_urlsafe(24)
    scopes = str(cfg.get("scopes") or "").strip()
    if not scopes:
        supported = metadata.get("scopes_supported")
        if isinstance(supported, list) and supported:
            scopes = " ".join(str(s) for s in supported if s)
    resource = str(cfg.get("resource") or "").strip() or None
    authorize_url = build_authorize_url(
        metadata,
        client_id=client_id,
        redirect_uri=redirect,
        state=state,
        code_challenge=challenge,
        scope=scopes or None,
        resource=resource,
    )
    store = load_store()
    store["pending"][server_name] = {
        "state": state,
        "code_verifier": verifier,
        "redirect_uri": redirect,
        "issuer": metadata["issuer"],
        "authorization_endpoint": str(metadata["authorization_endpoint"]),
        "token_endpoint": str(metadata["token_endpoint"]),
        "client_id": client_id,
        "client_secret": client_secret,
        "resource": resource,
        "scopes": scopes,
        "mcp_url": url,
        "created_at": int(time.time()),
    }
    save_store(store)
    return {
        "server": server_name,
        "authorize_url": authorize_url,
        "redirect_uri": redirect,
        "state": state,
        "scopes": scopes,
    }


def complete_auth(server_name: str, code: str) -> dict[str, Any]:
    pending = load_store()["pending"].get(server_name)
    if not isinstance(pending, dict):
        raise McpOAuthError(
            f"no pending OAuth flow for {server_name!r}; run `agent3 mcp auth {server_name}` first"
        )
    token_endpoint = _validate_endpoint(str(pending["token_endpoint"]), "token_endpoint")
    data = {
        "grant_type": "authorization_code",
        "code": code.strip(),
        "redirect_uri": str(pending["redirect_uri"]),
        "client_id": str(pending["client_id"]),
        "code_verifier": str(pending["code_verifier"]),
    }
    if pending.get("client_secret"):
        data["client_secret"] = str(pending["client_secret"])
    if pending.get("resource"):
        data["resource"] = str(pending["resource"])
    tokens = _token_request(token_endpoint, data)
    store = load_store()
    record = dict(tokens)
    record.update(
        {
            "issuer": pending["issuer"],
            "token_endpoint": token_endpoint,
            "client_id": pending["client_id"],
            "client_secret": pending.get("client_secret", ""),
            "resource": pending.get("resource"),
            "scopes": pending.get("scopes", ""),
            "mcp_url": pending["mcp_url"],
            "redirect_uri": pending["redirect_uri"],
            "updated_at": int(time.time()),
        }
    )
    store["servers"][server_name] = record
    store["pending"].pop(server_name, None)
    save_store(store)
    return {"server": server_name, "expires_at": record.get("expires_at")}


def _refresh(server_name: str, record: dict[str, Any]) -> dict[str, Any]:
    refresh_token = str(record.get("refresh_token") or "")
    if not refresh_token:
        raise McpOAuthError(f"MCP OAuth token for {server_name!r} expired (no refresh_token)")
    token_endpoint = _validate_endpoint(str(record.get("token_endpoint") or ""), "token_endpoint")
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": str(record.get("client_id") or ""),
    }
    if record.get("client_secret"):
        data["client_secret"] = str(record["client_secret"])
    if record.get("resource"):
        data["resource"] = str(record["resource"])
    tokens = _token_request(token_endpoint, data)
    if not tokens.get("refresh_token"):
        tokens["refresh_token"] = refresh_token
    record.update(tokens)
    record["updated_at"] = int(time.time())
    store = load_store()
    store["servers"][server_name] = record
    save_store(store)
    return record


def authorization_headers(server_name: str) -> dict[str, str]:
    store = load_store()
    record = store["servers"].get(server_name)
    if not isinstance(record, dict) or not record.get("access_token"):
        raise McpOAuthError(
            f"MCP server {server_name!r} is not authorized; run `agent3 mcp auth {server_name}`"
        )
    expires_at = record.get("expires_at")
    if expires_at and int(time.time()) + 60 >= int(expires_at):
        record = _refresh(server_name, record)
    token_type = str(record.get("token_type") or "Bearer")
    return {"Authorization": f"{token_type} {record['access_token']}"}


def token_status(server_name: str) -> dict[str, Any]:
    record = load_store()["servers"].get(server_name)
    if not isinstance(record, dict) or not record.get("access_token"):
        return {"server": server_name, "authorized": False}
    expires_at = record.get("expires_at")
    return {
        "server": server_name,
        "authorized": True,
        "expires_at": expires_at,
        "expired": bool(expires_at and int(time.time()) >= int(expires_at)),
        "has_refresh_token": bool(record.get("refresh_token")),
    }
