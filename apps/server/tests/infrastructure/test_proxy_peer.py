from ipaddress import ip_address
from unittest.mock import AsyncMock, Mock

import pytest
from starlette.requests import HTTPConnection

from streamarr.core.config import settings
from streamarr.infrastructure.http import client_ip
from streamarr.modules.auth.security.dependencies import _is_remote_request


@pytest.fixture
def middleware(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_service", "")
    monkeypatch.setattr(settings, "trusted_proxy_ips", "192.0.2.1,2001:db8:0:1::/64")
    monkeypatch.setattr(settings, "trusted_proxy_count", 2)
    return client_ip.ProxyPeerMiddleware(AsyncMock())


async def _connection(app, protocol, peer, chain):
    headers = [(b"x-forwarded-for", part.encode()) for part in chain]
    headers.append((b"x-forwarded-proto", b"https"))
    scope = {
        "type": protocol,
        "scheme": "http" if protocol == "http" else "ws",
        "client": (peer, 44),
        "headers": headers,
    }
    await app(scope, AsyncMock(), AsyncMock())
    return HTTPConnection(app.app.await_args.args[0])


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["http", "websocket"])
@pytest.mark.parametrize(
    ("peer", "headers", "expected", "accepted"),
    [
        ("192.0.2.2", ["203.0.113.1"], "192.0.2.2", False),
        ("192.0.2.1", ["203.0.113.3, 203.0.113.2"], "203.0.113.2", True),
        ("::ffff:192.0.2.1", ["203.0.113.1, 2001:db8:0:1::2"], "203.0.113.1", True),
        ("192.0.2.1", ["203.0.113.1, 192.0.2.1, 192.0.2.1"], "192.0.2.1", True),
        ("192.0.2.1", ["203.0.113.1", "203.0.113.2"], "192.0.2.1", False),
        ("192.0.2.1", ["invalid"], "192.0.2.1", False),
        ("192.0.2.1", [], "192.0.2.1", False),
    ],
)
async def test_chain(middleware, protocol, peer, headers, expected, accepted):
    conn = await _connection(middleware, protocol, peer, headers)
    assert client_ip.real_client_ip(conn) == expected
    assert (conn.scope["scheme"] in {"https", "wss"}) is accepted


@pytest.mark.asyncio
async def test_disabled_by_default(middleware, monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_count", 0)
    conn = await _connection(middleware, "http", "192.0.2.1", ["203.0.113.1"])
    assert conn.client.host == "192.0.2.1"
    assert conn.scope["scheme"] == "http"


@pytest.mark.asyncio
async def test_proxy_service_is_cached_and_fails_closed(middleware, monkeypatch):
    resolver = Mock(side_effect=[[ip_address("192.0.2.100")], OSError()])
    monkeypatch.setattr(client_ip, "_resolve_host", resolver)
    monkeypatch.setattr(settings, "trusted_proxy_service", "gateway")
    for protocol in ["http", "websocket"]:
        conn = await _connection(middleware, protocol, "192.0.2.100", ["203.0.113.9"])
        assert conn.client.host == "203.0.113.9"
    resolver.assert_called_once_with("gateway")
    middleware._expires = 0
    conn = await _connection(middleware, "http", "192.0.2.100", ["203.0.113.9"])
    assert conn.client.host == "192.0.2.100"
    assert _is_remote_request(conn)
