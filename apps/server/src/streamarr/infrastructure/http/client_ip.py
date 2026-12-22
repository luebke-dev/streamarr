"""One proxy boundary shared by HTTP, WebSocket, policy checks and rate limits."""

import asyncio
import time
from functools import lru_cache
from ipaddress import IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network

from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send

from streamarr.core.config import settings
from streamarr.infrastructure.http.net import UnsafeUrlError, _resolve_host

Networks = tuple[IPv4Network | IPv6Network, ...]


@lru_cache(maxsize=8)
def _configured_networks(value: str) -> Networks:
    return tuple(
        ip_network(part.strip(), strict=True)
        for part in value.split(",")
        if part.strip()
    )


def _address(value: str):
    parsed = ip_address(value.strip())
    if isinstance(parsed, IPv6Address) and parsed.ipv4_mapped:
        return parsed.ipv4_mapped
    return parsed


def _forwarded_client(connection: HTTPConnection, networks: Networks) -> str | None:
    peer = connection.client
    limit = settings.trusted_proxy_count
    if not peer or not networks or not limit:
        return None
    headers = connection.headers.getlist("x-forwarded-for")
    if len(headers) != 1:
        return None
    try:
        current = _address(peer.host)
        # Work from the socket towards the edge. Never skip a missing hop or
        # interpret addresses left of the first untrusted peer.
        hops = headers[0].rsplit(",", limit)
        used = False
        for part in reversed(hops[-limit:]):
            if not any(current in network for network in networks):
                break
            current = _address(part)
            used = True
        return str(current) if used else None
    except ValueError:
        return None


class ProxyPeerMiddleware:
    """Resolve only the configured internal proxy service, never a request header."""

    def __init__(self, app: ASGIApp):
        _configured_networks(settings.trusted_proxy_ips)
        self.app = app
        self._service = ""
        self._expires = 0.0
        self._addresses: Networks = ()
        self._lock = asyncio.Lock()

    async def _service_peers(self, name: str) -> Networks:
        if not name:
            return ()
        async with self._lock:
            if self._service == name and time.monotonic() < self._expires:
                return self._addresses
            try:
                ips = await asyncio.wait_for(
                    asyncio.to_thread(_resolve_host, name), timeout=2
                )
                self._addresses = tuple(ip_network(str(ip)) for ip in ips)
            except (TimeoutError, UnsafeUrlError, OSError):
                self._addresses = ()
            self._service = name
            self._expires = time.monotonic() + (10 if self._addresses else 1)
            return self._addresses

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in {"http", "websocket"} and settings.trusted_proxy_count:
            conn = HTTPConnection(scope)
            if "x-forwarded-for" in conn.headers:
                peers = await self._service_peers(settings.trusted_proxy_service)
                trusted = _configured_networks(settings.trusted_proxy_ips) + peers
                forwarded = _forwarded_client(conn, trusted)
                if not forwarded:
                    # Fail closed for remote-access policy when the proxy cannot
                    # be verified, including during a service discovery outage.
                    scope["streamarr.unverified_forward"] = True
                if forwarded:
                    scope["client"] = (forwarded, 0)
                    if conn.headers.get("x-forwarded-proto") == "https":
                        scope["scheme"] = (
                            "wss" if scope["type"] == "websocket" else "https"
                        )
        await self.app(scope, receive, send)


def real_client_ip(request: HTTPConnection | None) -> str | None:
    """The ASGI layer has already checked the complete proxy chain once."""
    if request is not None and request.client:
        return request.client.host or None
    return None
