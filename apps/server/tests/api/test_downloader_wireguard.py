"""WireGuard updates stay private, authenticated and tied to the selected service."""

import base64
import hmac
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from streamarr.core.config import settings
from streamarr.modules.downloads.service_auth import HEADER, _signature
from streamarr.modules.downloads.services.downloader import DownloaderService

ROOT = "/api/downloaders/internal"
PROFILE = "[Interface]\nPrivateKey = test-input-that-must-not-be-echoed\n"
STATUS = {
    "configured": True,
    "enabled": True,
    "state": "connected",
    "endpoint": "[2001:db8::1]:51820",
    "received_bytes": 110,
    "sent_bytes": 5,
    "last_handshake_at": 1_767_224_973,
    "device_id": "a" * 43,
    "exit_ip": "1.1.1.1",
    "checking_exit": False,
}


@pytest.fixture(autouse=True)
def service_secret(monkeypatch):
    monkeypatch.setattr(
        settings, "downloader_webhook_secret", "disposable-downloader-secret"
    )


@pytest.mark.parametrize(
    "method,action",
    [
        ("GET", "/api/downloaders/usenet/status"),
        ("PUT", f"{ROOT}/usenet/wireguard"),
        ("POST", "/api/downloads/control/64e72b02-3034-4f11-a63e-82c8e502ea30/pause"),
        ("POST", "/api/downloads/control/64e72b02-3034-4f11-a63e-82c8e502ea30/resume"),
    ],
)
async def test_admin_only(client, user_headers, method, action):
    url = action
    assert (await client.request(method, url, headers=user_headers)).status_code == 403
    assert (await client.request(method, url)).status_code in {401, 403}


def _verify(service, request):
    assert request.url.host == f"{service}-downloader"
    assert request.url.port == 3000
    scope = f"api\n{request.method}\n{request.url.raw_path.decode()}"
    value = request.headers[HEADER]
    assert (
        _signature(service, int(value.split(".")[0]), scope, request.content) == value
    )
    assert b"PrivateKey" not in request.content


@pytest.mark.parametrize("service", ["torrent", "usenet", "ytdlp"])
async def test_private_status_and_profile_import(
    client, admin_headers, monkeypatch, service
):
    import json

    calls = []

    async def transport(_self, request, **_kwargs):
        name = request.url.host.split("-")[0]
        _verify(name, request)
        assert request.url.path == "/api/wireguard"
        calls.append((name, request.method))
        if request.method == "PUT":
            assert name == service
            body = json.loads(request.content)
            assert body["other_device_id"] == STATUS["device_id"]
            assert body.get("other_device_ids", []) == (
                [] if service == "ytdlp" else ["z" * 43]
            )
            assert body["enabled"] is True
            assert "profile" not in body
            blob = base64.b64decode(body["sealed"], validate=True)
            key = hmac.digest(
                settings.downloader_webhook_secret.encode(),
                f"streamarr-wireguard-v1/{service}".encode(),
                "sha256",
            )
            assert AESGCM(key).decrypt(blob[:12], blob[12:], None) == PROFILE.encode()
        return httpx.Response(
            200,
            json={
                **STATUS,
                "device_id": "z" * 43 if name == "ytdlp" else STATUS["device_id"],
                "profile": PROFILE,
                "sealed": "sensitive",
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport)
    url = f"{ROOT}/{service}/wireguard"
    response = await client.put(
        url, headers=admin_headers, json={"enabled": True, "profile": PROFILE}
    )
    assert response.status_code == 200
    assert response.json() == {k: v for k, v in STATUS.items() if k != "device_id"}
    assert "PrivateKey" not in response.text
    assert calls[-1] == (service, "PUT")
    assert set(calls[:-1]) == {
        (s, "GET") for s in ("usenet", "torrent", "ytdlp") if s != service
    }


COUNTS = {
    "active": 2,
    "queued": 3,
    "paused": 1,
    "seeding": 0,
    "completed": 5,
    "failed": 7,
    "cancelled": 1,
}


@pytest.mark.parametrize(
    "state,ip,expected",
    [
        ("connected", "1.1.1.1", "1.1.1.1"),
        ("connected", "2606:4700:4700::1111", "2606:4700:4700::1111"),
        ("connected", "127.0.0.1", None),
        ("connected", "bad-ip", None),
        ("offline", "1.1.1.1", None),
    ],
)
async def test_status_uses_cached_ip_and_only_safe_fields(
    client, admin_headers, monkeypatch, state, ip, expected
):
    calls = []

    async def transport(_self, request, **_kwargs):
        _verify("torrent", request)
        calls.append((request.method, request.url.path))
        return httpx.Response(
            200,
            json={
                "paused": False,
                "connections": 6,
                "profile": PROFILE,
                "secrets": PROFILE,
                "counts": {**COUNTS, "history": PROFILE},
                "wireguard": {
                    **STATUS,
                    "state": state,
                    "exit_ip": ip,
                    "sealed": PROFILE,
                },
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport)
    r = await client.get("/api/downloaders/torrent/status", headers=admin_headers)
    assert r.status_code == 200
    assert r.headers["cache-control"] == "private, no-store"
    assert r.json()["counts"] == COUNTS and r.json()["connections"] == 6
    assert r.json()["wireguard"]["exit_ip"] == expected
    assert "device_id" not in r.text and "PrivateKey" not in r.text
    assert calls == [("GET", "/api/status")]
    r = await client.get("/api/downloaders/bad-service/status", headers=admin_headers)
    assert r.status_code == 422
    assert len(calls) == 1


@pytest.mark.parametrize("case", ["missing", "malformed", "redirect", "error"])
async def test_control_and_status_target_only_configured_uuid(
    client, admin_headers, db_session, monkeypatch, case
):
    import uuid

    from streamarr.modules.downloads.models.downloader import Downloader

    guid = uuid.uuid4()
    if case != "missing":
        db_session.add(
            Downloader(
                guid=guid,
                label="Torrent",
                host="http://torrent-downloader:3000",
                type="torrent_downloader",
                verify_ssl=True,
            )
        )
        await db_session.commit()
    calls = []

    async def transport(_self, request, **_kwargs):
        _verify("torrent", request)
        calls.append(request.url.path)
        if case == "redirect":
            return httpx.Response(307, headers={"Location": "https://example.test"})
        return httpx.Response(
            200 if case == "malformed" else 503,
            json={"paused": False, "error": PROFILE},
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport)
    for result in [
        await client.post(
            f"/api/downloads/control/{guid}/pause", headers=admin_headers
        ),
        await client.get(f"/api/downloaders/{guid}/status", headers=admin_headers),
    ]:
        assert result.status_code == (404 if case == "missing" else 503)
        assert "PrivateKey" not in result.text
    assert calls == ([] if case == "missing" else ["/api/control/pause", "/api/status"])


@pytest.mark.parametrize(
    "bad",
    [
        {"enabled": "true", "profile": PROFILE},
        {"enabled": True, "profile": {"key": PROFILE}},
        {"enabled": True, "profile": PROFILE, "host": "https://example.test"},
        {"enabled": True, "profile": PROFILE * 500},
    ],
)
async def test_invalid_profiles_are_never_reflected(client, admin_headers, bad):
    r = await client.put(f"{ROOT}/usenet/wireguard", json=bad, headers=admin_headers)
    assert r.status_code in {413, 422}
    assert r.json() == {"detail": "invalid_profile"}


@pytest.mark.parametrize(
    "code,message,expected",
    [
        (409, "busy", 409),
        (422, "duplicate_device", 422),
        (422, PROFILE, 503),
        (502, PROFILE, 503),
        (307, PROFILE, 503),
    ],
)
async def test_sanitized_errors(
    client, admin_headers, monkeypatch, code, message, expected
):
    async def transport(_self, request, **_kwargs):
        _verify("usenet", request)
        return httpx.Response(
            code, text=message, headers={"location": "https://example.test"}
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport)
    r = await client.put(
        f"{ROOT}/usenet/wireguard",
        json={"enabled": False, "confirm_direct": True},
        headers=admin_headers,
    )
    assert r.status_code == expected
    assert r.json()["detail"] == (message if expected != 503 else "unavailable")


@pytest.mark.parametrize(
    "service,link", [("usenet", "nzb"), ("torrent", "magnet"), ("torrent", "torrent")]
)
def test_bundled_downloads_do_not_fail_over_to_another_host(service, link):
    bundled = SimpleNamespace(
        type=f"{service}_downloader", host=f"http://{service}-downloader:3000/"
    )
    other = SimpleNamespace(type=bundled.type, host="https://other.invalid")
    assert DownloaderService.compatible_clients([other, bundled], link) == [bundled]
    assert DownloaderService.compatible_clients([other], link) == [other]
