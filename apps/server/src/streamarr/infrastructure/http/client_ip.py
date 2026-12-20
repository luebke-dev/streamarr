"""Trusted proxy handling shared by HTTP and WebSocket requests."""

from starlette.requests import HTTPConnection

from streamarr.core.config import settings


def real_client_ip(request: HTTPConnection | None) -> str | None:
    """Resolve the true client IP, honouring the trusted reverse-proxy chain.

    Each trusted proxy *appends* its peer to X-Forwarded-For, so the client
    address the outermost trusted proxy observed sits ``trusted_proxy_count``
    entries from the right — a position a client cannot forge by prepending
    values. Falls back to the TCP peer when the header is absent or the proxy
    count doesn't line up.
    """
    if request is None:
        return None
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        idx = len(parts) - settings.trusted_proxy_count
        if 0 <= idx < len(parts):
            return parts[idx]
    if request.client and request.client.host:
        return request.client.host
    return None
