"""SSRF-hardened outbound fetch helpers.

Any HTTP fetch whose target URL is (even indirectly) influenced by user input
must go through :func:`assert_safe_url` / :func:`safe_get` so it cannot be
pointed at loopback, link-local, or private-network addresses (cloud metadata
services, internal admin panels, other containers).

The guard resolves every candidate host to its IP addresses and rejects the
request if any of them is private/loopback/link-local/reserved. Redirects are
validated per hop, which closes the "allowlisted host 302s to 169.254.169.254"
and DNS-rebinding-on-redirect bypasses.

:func:`safe_get` additionally *pins* the address it validated: it resolves the
host once, checks the resolved IP, then connects to that exact IP (rewriting
the URL host, keeping the original ``Host`` header and TLS SNI/certificate
hostname). This closes the classic resolve-then-connect DNS-rebinding TOCTOU
where a low-TTL host returns a public IP to the validation lookup and a
private/loopback IP to httpx's independent connection lookup.
"""

import asyncio
import ipaddress
import socket
import ssl

import httpx

from streamarr.infrastructure.http.http import make_async_client

__all__ = ["UnsafeUrlError", "assert_safe_url", "pinned_json", "safe_get"]


class UnsafeUrlError(ValueError):
    """Raised when a URL targets a disallowed (internal) address or scheme."""


def _ip_is_disallowed(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, block_private: bool
) -> bool:
    # Loopback, link-local (cloud metadata at 169.254.169.254), reserved,
    # multicast and unspecified are never legitimate fetch targets. Private
    # RFC1918 ranges are only blocked in strict mode: a self-hosted server
    # legitimately talks to LAN/Docker-network services (indexers, OIDC,
    # subtitle providers), so admin-configured fetches allow them while
    # user-supplied URLs (block_private=True) do not.
    if (
        ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    ):
        return True
    return block_private and ip.is_private


def _resolve_host(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    # A bare IP literal resolves to itself; getaddrinfo covers hostnames.
    try:
        return [ipaddress.ip_address(host)]
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise UnsafeUrlError(f"Cannot resolve host: {host}") from exc
    addrs: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        sockaddr = info[4]
        try:
            addrs.append(ipaddress.ip_address(sockaddr[0]))
        except ValueError:
            continue
    if not addrs:
        raise UnsafeUrlError(f"Cannot resolve host: {host}")
    return addrs


def _validate_and_resolve(
    url: str,
    *,
    allowed_schemes: tuple[str, ...],
    block_private: bool,
) -> tuple[httpx.URL, ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Validate ``url`` and return its parsed form plus a pinned safe IP.

    Resolves the host exactly once and rejects the request if *any* resolved
    address is disallowed, so a host that answers with both a public and an
    internal IP cannot slip through. Returns the first resolved address for
    the caller to connect to directly (see :func:`safe_get`).
    """
    parts = httpx.URL(url)
    if parts.scheme not in allowed_schemes:
        raise UnsafeUrlError(f"Disallowed scheme: {parts.scheme!r}")
    host = parts.host
    if not host:
        raise UnsafeUrlError("URL has no host")
    addrs = _resolve_host(host)
    for ip in addrs:
        if _ip_is_disallowed(ip, block_private=block_private):
            raise UnsafeUrlError(f"URL resolves to a disallowed address: {ip}")
    return parts, addrs[0]


async def assert_safe_url(
    url: str,
    *,
    allowed_schemes: tuple[str, ...] = ("https", "http"),
    block_private: bool = False,
) -> None:
    """Raise :class:`UnsafeUrlError` if ``url`` is not safe to fetch.

    Validates the scheme and that no resolved IP of the host is loopback,
    link-local (cloud metadata), reserved, multicast or unspecified. Set
    ``block_private=True`` for user-supplied URLs to additionally reject
    private RFC1918 ranges. Callers that follow redirects must re-validate
    each hop (see :func:`safe_get`).
    """
    await asyncio.to_thread(
        _validate_and_resolve,
        url,
        allowed_schemes=allowed_schemes,
        block_private=block_private,
    )


def _host_header(url: httpx.URL) -> str:
    """Return the ``Host`` header value (with brackets/port) for ``url``."""
    host = url.host
    bracketed = f"[{host}]" if ":" in host else host
    if url.port is not None:
        return f"{bracketed}:{url.port}"
    return bracketed


def _pin(
    url: httpx.URL, ip: ipaddress.IPv4Address | ipaddress.IPv6Address, kwargs: dict
) -> tuple:
    host = url.host
    pinned_url = url.copy_with(host=str(ip))
    headers = dict(kwargs.pop("headers", None) or {})
    headers.setdefault("Host", _host_header(url))
    extensions = dict(kwargs.pop("extensions", None) or {})
    extensions.setdefault("sni_hostname", host)
    return pinned_url, headers, extensions


async def pinned_json(
    method: str,
    url: str,
    *,
    payload: dict | None = None,
    headers: dict | None = None,
    ca_file: str | None = None,
    limit: int = 1024 * 1024,
    request_seconds: float = 30,
) -> tuple[int, dict]:
    """One bounded request to an admin-configured HTTPS service. Never forward credentials."""
    import json

    target, address = await asyncio.to_thread(
        _validate_and_resolve, url, allowed_schemes=("https",), block_private=False
    )
    if target.userinfo or target.fragment or target.query:
        raise UnsafeUrlError("Invalid service URL")
    pinned, h, extensions = _pin(target, address, {"headers": headers})
    h["Accept-Encoding"] = "identity"
    # Only the operator can supply a private root. Scope that trust to this
    # request, keep certificate and hostname checks, and ignore proxy settings.
    context = await asyncio.to_thread(ssl.create_default_context, cafile=ca_file)
    async with make_async_client(
        timeout=request_seconds, trust_env=False, verify=context
    ) as http:
        async with http.stream(
            method,
            pinned,
            json=payload,
            headers=h,
            extensions=extensions,
            follow_redirects=False,
        ) as response:
            if response.status_code != 200:
                return response.status_code, {}
            if (
                response.headers.get("content-encoding", "identity").lower()
                != "identity"
            ):
                raise ValueError("Unexpected content encoding")
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=16384):
                if len(body) + len(chunk) > limit:
                    raise ValueError("Service response too large")
                body.extend(chunk)
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("Expected service object")
    return 200, data


async def _pinned_get(
    http: httpx.AsyncClient,
    url: httpx.URL,
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    **kwargs,
) -> httpx.Response:
    """GET ``url`` connecting to the pre-validated ``ip``.

    The URL host is rewritten to the pinned IP so httpx connects to the exact
    address that was checked (no independent re-resolution). The original
    ``Host`` header and TLS SNI/certificate hostname are preserved so
    virtual-host routing and certificate verification still target the real
    hostname.
    """
    pinned_url, headers, extensions = _pin(url, ip, kwargs)
    return await http.get(
        pinned_url,
        follow_redirects=False,
        headers=headers,
        extensions=extensions,
        **kwargs,
    )


async def safe_get(
    url: str,
    *,
    client: httpx.AsyncClient | None = None,
    max_redirects: int = 5,
    allowed_schemes: tuple[str, ...] = ("https", "http"),
    block_private: bool = False,
    **kwargs,
) -> httpx.Response:
    """GET ``url`` with SSRF validation on the initial URL and every redirect.

    Redirects are followed manually so each hop is re-validated (``httpx``'s
    ``follow_redirects`` would skip the per-hop check). Each hop is resolved
    once and the connection is pinned to that validated IP, so the address
    that was checked is the address that is dialled (closes the resolve-then-
    connect DNS-rebinding TOCTOU). Pass an existing ``client`` to reuse
    connection pools; otherwise a short-lived one is used. Set
    ``block_private=True`` for user-supplied URLs to also reject RFC1918.
    """
    own_client = client is None
    http = client or make_async_client()
    try:
        current = url
        for _ in range(max_redirects + 1):
            # Resolution runs in a worker thread: ``socket.getaddrinfo`` is
            # blocking, and a cold lookup for the image CDN used to stall the
            # whole event loop (and with it every other in-flight request).
            parts, pinned_ip = await asyncio.to_thread(
                _validate_and_resolve,
                current,
                allowed_schemes=allowed_schemes,
                block_private=block_private,
            )
            response = await _pinned_get(http, parts, pinned_ip, **kwargs)
            if response.is_redirect and response.has_redirect_location:
                current = str(response.headers["location"])
                if not httpx.URL(current).is_absolute_url:
                    current = str(response.url.join(current))
                continue
            return response
        raise UnsafeUrlError("Too many redirects")
    finally:
        if own_client:
            await http.aclose()
