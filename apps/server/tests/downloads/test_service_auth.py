"""Verify the service boundary without a running instance or an external provider."""

import json
import time

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request

from streamarr.modules.downloads import service_auth as auth
from streamarr.modules.downloads.clients.torrent_downloader import TorrentDownloader
from streamarr.modules.downloads.clients.usenet_downloader import UsenetDownloader


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr(auth.settings, "downloader_webhook_secret", "fixture")
    monkeypatch.setattr(auth.time, "time", lambda: 1700000000)


@pytest.mark.parametrize("downloader", [TorrentDownloader, UsenetDownloader])
async def test_method_target_and_exact_body_are_signed(downloader):
    def handle(request):
        assert request.headers[auth.HEADER] == auth._signature(
            downloader.mount, int(time.time()), "api\nPOST\n/api/jobs", request.content
        )
        assert "fixture" not in repr(request.headers)
        return httpx.Response(200, json={"id": "test"})

    plugin = downloader("https://example.invalid/")
    try:
        # Keep the actual client auth flow and replace only the transport.
        assert not plugin.client.follow_redirects
        async with httpx.AsyncClient(
            auth=plugin.client.auth, transport=httpx.MockTransport(handle)
        ) as client:
            response = await client.post(
                "https://example.invalid/api/jobs", json={"name": "Hörbuch"}
            )
            assert response.status_code == 200
    finally:
        await plugin.close()


async def test_unsigned_service_configuration_fails_closed(monkeypatch):
    monkeypatch.setattr(auth.settings, "downloader_webhook_secret", "")
    with pytest.raises(ValueError, match="DOWNLOADER_WEBHOOK_SECRET"):
        next(
            auth.DownloaderAuth("torrent").auth_flow(
                httpx.Request("GET", "https://example.invalid")
            )
        )
    with pytest.raises(HTTPException) as exc:
        await auth.verify_webhook(Request({"type": "http"}), "torrent")
    assert exc.value.status_code == 503


async def test_callback_signatures_cover_exact_body_time_service_and_direction():
    app = FastAPI()

    @app.post("/webhook")
    async def verify(request: Request, payload: dict):
        await auth.verify_webhook(request, "torrent")
        return payload

    body = b'{ "status": "completed" }'
    now = int(time.time())
    signature = auth._signature("torrent", now, "webhook", body)
    headers = [(auth.HEADER, signature)]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        for extra in (
            [],
            headers * 2,
            [("X-Webhook-Secret", "fixture")],
            [(auth.HEADER, "bad")],
            [(auth.HEADER, auth._signature("usenet", now, "webhook", body))],
            [(auth.HEADER, auth._signature("torrent", now - 301, "webhook", body))],
            [(auth.HEADER, auth._signature("torrent", now + 301, "webhook", body))],
            [
                (
                    auth.HEADER,
                    auth._signature("torrent", now, "api\nPOST\n/api/jobs", body),
                )
            ],
            [
                (
                    auth.HEADER,
                    auth._signature("torrent", now, "webhook", body.strip() + b" "),
                )
            ],
            headers,
        ):
            response = await c.post(
                "/webhook",
                content=body,
                headers=[("content-type", "application/json"), *extra],
            )
            if extra == headers:
                assert response.json() == json.loads(body)
            else:
                assert response.status_code == 401
