"""Localhost origin / Host-header / session-token hardening for the BenchBackend daemon.

Phase 0.7 (issue #29): before P1.5 attaches live rails, the daemon must not be drivable
by an arbitrary web page the operator happens to have open. Three layers:

1. **CORS allowlist** – only the local Studio origins (Vite dev ``:5173`` and the kiosk
   build served by the daemon on ``:8000``) get CORS grants; no credentials are allowed.
2. **Host-header allowlist** – rejects DNS-rebinding requests whose ``Host`` is an
   attacker-controlled name that resolves to 127.0.0.1.
3. **Origin / Fetch-Metadata guard** – browsers always send ``Origin`` on cross-origin
   state-changing requests and on WebSocket upgrades, but CORS alone does not block
   "simple" requests (e.g. ``POST /api/energize`` with no body). Any non-GET request or
   WebSocket upgrade carrying a non-allowlisted ``Origin`` (or ``Sec-Fetch-Site:
   cross-site``) is refused before it reaches a route.
4. **Optional session token** – when ``TESSERA_API_TOKEN`` is set, every ``/api`` and
   ``/ws`` request (except ``GET /api/health``) must present it via the
   ``X-Tessera-Token`` header (or ``?token=`` for WebSockets, which cannot set headers).

Environment overrides (comma-separated):

- ``TESSERA_ALLOWED_ORIGINS`` – replaces the default Studio origin allowlist.
- ``TESSERA_ALLOWED_HOSTS`` – replaces the default ``localhost``/``127.0.0.1``/``::1`` list.
- ``TESSERA_API_TOKEN`` – enables the session-token check.
"""

from __future__ import annotations

import hmac
import os
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple
from urllib.parse import parse_qs

from starlette.types import ASGIApp, Receive, Scope, Send

DEFAULT_ALLOWED_ORIGINS: Tuple[str, ...] = (
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "http://127.0.0.1:8000",
    "http://localhost:8000",
)
DEFAULT_ALLOWED_HOSTS: Tuple[str, ...] = ("127.0.0.1", "localhost", "[::1]", "::1")
TOKEN_HEADER = "x-tessera-token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
TOKEN_EXEMPT_PATHS = frozenset({"/api/health"})


def _split_env(name: str) -> Optional[List[str]]:
    raw = os.environ.get(name)
    if raw is None:
        return None
    items = [x.strip() for x in raw.split(",") if x.strip()]
    return items


@dataclass(frozen=True)
class SecurityConfig:
    """Resolved daemon security policy."""

    allowed_origins: Tuple[str, ...] = DEFAULT_ALLOWED_ORIGINS
    allowed_hosts: Tuple[str, ...] = DEFAULT_ALLOWED_HOSTS
    api_token: Optional[str] = None

    @classmethod
    def from_env(
        cls,
        *,
        allowed_origins: Optional[Sequence[str]] = None,
        allowed_hosts: Optional[Sequence[str]] = None,
        api_token: Optional[str] = None,
    ) -> "SecurityConfig":
        origins = allowed_origins if allowed_origins is not None else _split_env("TESSERA_ALLOWED_ORIGINS")
        hosts = allowed_hosts if allowed_hosts is not None else _split_env("TESSERA_ALLOWED_HOSTS")
        token = api_token if api_token is not None else (os.environ.get("TESSERA_API_TOKEN") or None)
        origins_t = tuple(o.rstrip("/").lower() for o in (origins if origins is not None else DEFAULT_ALLOWED_ORIGINS))
        if "*" in origins_t:
            raise ValueError("Wildcard '*' origins are not allowed for the Tessera BenchBackend daemon.")
        hosts_t = tuple(h.lower() for h in (hosts if hosts is not None else DEFAULT_ALLOWED_HOSTS))
        if "*" in hosts_t:
            raise ValueError("Wildcard '*' hosts are not allowed for the Tessera BenchBackend daemon.")
        return cls(allowed_origins=origins_t, allowed_hosts=hosts_t, api_token=token)


def _header(scope: Scope, name: bytes) -> Optional[str]:
    for k, v in scope.get("headers", ()):
        if k == name:
            return v.decode("latin-1")
    return None


def _host_without_port(host: str) -> str:
    host = host.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end != -1 else host
    if host.count(":") == 1:
        return host.split(":", 1)[0]
    return host


class LocalOriginGuard:
    """Pure-ASGI middleware enforcing Host, Origin, Fetch-Metadata and token checks."""

    def __init__(self, app: ASGIApp, config: SecurityConfig) -> None:
        self.app = app
        self.config = config
        self._origins = frozenset(config.allowed_origins)
        self._hosts = frozenset(config.allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        reason = self._reject_reason(scope)
        if reason is None:
            await self.app(scope, receive, send)
            return

        if scope["type"] == "websocket":
            # Close the handshake before accept -> client sees HTTP 403
            await send({"type": "websocket.close", "code": 1008, "reason": reason})
            return

        body = ('{"detail": "' + reason.replace('"', "'") + '"}').encode()
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    def _reject_reason(self, scope: Scope) -> Optional[str]:
        host = _header(scope, b"host")
        if host is None or _host_without_port(host) not in self._hosts:
            return f"Host '{host}' is not an allowed Tessera daemon host."

        is_ws = scope["type"] == "websocket"
        method = scope.get("method", "GET").upper()
        origin = _header(scope, b"origin")
        if is_ws or method in UNSAFE_METHODS:
            if origin is not None and origin.rstrip("/").lower() not in self._origins:
                return f"Origin '{origin}' is not allowed to control the Tessera bench."
            fetch_site = (_header(scope, b"sec-fetch-site") or "").lower()
            if fetch_site == "cross-site":
                return "Cross-site requests are not allowed to control the Tessera bench."

        token = self.config.api_token
        path = scope.get("path", "")
        if token and (path.startswith("/api") or path.startswith("/ws")) and path not in TOKEN_EXEMPT_PATHS:
            supplied = _header(scope, TOKEN_HEADER.encode())
            if supplied is None and is_ws:
                qs = parse_qs(scope.get("query_string", b"").decode("latin-1"))
                supplied = (qs.get("token") or [None])[0]
            if supplied is None or not hmac.compare_digest(supplied.encode(), token.encode()):
                return "Missing or invalid Tessera session token."
        return None


def cors_kwargs(config: SecurityConfig) -> dict:
    """Keyword arguments for ``starlette.middleware.cors.CORSMiddleware``."""
    return {
        "allow_origins": list(config.allowed_origins),
        "allow_credentials": False,
        "allow_methods": ["GET", "POST", "DELETE", "OPTIONS"],
        "allow_headers": ["Content-Type", "X-Tessera-Token"],
    }


def describe(config: SecurityConfig) -> dict:
    """Non-secret summary for logs / health checks."""
    return {
        "allowed_origins": list(config.allowed_origins),
        "allowed_hosts": list(config.allowed_hosts),
        "token_required": bool(config.api_token),
    }


__all__ = [
    "DEFAULT_ALLOWED_HOSTS",
    "DEFAULT_ALLOWED_ORIGINS",
    "LocalOriginGuard",
    "SecurityConfig",
    "cors_kwargs",
    "describe",
]
