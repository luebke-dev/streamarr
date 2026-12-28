"""Tests for downloaders API endpoints (/api/downloaders/*)."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.downloads.models.downloader import Downloader


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def _create_downloader(db_session: AsyncSession, **kwargs) -> Downloader:
    dl = Downloader(
        guid=kwargs.get("guid", uuid.uuid4()),
        host=kwargs.get("host", "http://localhost:8080"),
        api_key=kwargs.get("api_key", "test-api-key-123"),
        ssl=kwargs.get("ssl", False),
        verify_ssl=kwargs.get("verify_ssl", True),
        type=kwargs.get("type", "usenet_downloader"),
        label=kwargs.get("label", "Test Usenet"),
    )
    db_session.add(dl)
    await db_session.commit()
    await db_session.refresh(dl)
    return dl


# ---------------------------------------------------------------------------
# GET /api/downloaders/types
# ---------------------------------------------------------------------------
class TestListDownloaderTypes:
    async def test_list_types(self, client: AsyncClient, admin_headers):
        """Returns the native downloader types exposed by the API."""
        resp = await client.get("/api/downloaders/types", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        by_domain = {entry["domain"]: entry for entry in data}
        assert list(by_domain) == [
            "usenet_downloader",
            "torrent_downloader",
            "ytdlp_downloader",
        ]
        assert by_domain["usenet_downloader"]["name"] == "Streamarr Usenet"
        assert by_domain["torrent_downloader"]["name"] == "Streamarr Torrent"

    async def test_every_advertised_type_can_be_built(
        self, client: AsyncClient, admin_headers
    ):
        from streamarr.modules.downloads.services.downloader import DownloaderService

        resp = await client.get("/api/downloaders/types", headers=admin_headers)
        for entry in resp.json():
            downloader = Downloader(
                label=entry["domain"],
                host="http://ytdlp-downloader:3000"
                if entry["domain"] == "ytdlp_downloader"
                else "http://example.invalid:3000",
                type=entry["domain"],
                api_key=None,
            )
            client_instance = DownloaderService.get_client(downloader)
            try:
                assert client_instance.get_name() == entry["domain"]
            finally:
                await client_instance.close()

    async def test_list_types_regular_user_forbidden(self, client: AsyncClient, user_headers):
        resp = await client.get("/api/downloaders/types", headers=user_headers)
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# GET /api/downloaders
# ---------------------------------------------------------------------------
class TestListDownloaders:
    async def test_list_empty(self, client: AsyncClient, admin_headers):
        resp = await client.get("/api/downloaders", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json() == []

    async def test_list_downloaders(self, client: AsyncClient, db_session, admin_headers):
        await _create_downloader(db_session, label="Usenet")
        await _create_downloader(db_session, label="Torrent", type="torrent_downloader", host="http://localhost:9090")

        resp = await client.get("/api/downloaders", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2

    async def test_list_downloaders_regular_user_forbidden(self, client: AsyncClient, user_headers):
        resp = await client.get("/api/downloaders", headers=user_headers)
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# POST /api/downloaders
# ---------------------------------------------------------------------------
class TestCreateDownloader:
    async def test_create_downloader(self, client: AsyncClient, admin_headers):
        resp = await client.post(
            "/api/downloaders",
            json={
                "host": "http://usenet-downloader:3000",
                "ssl": False,
                "verify_ssl": True,
                "type": "usenet_downloader",
                "label": "My Usenet",
            },
            headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["label"] == "My Usenet"
        assert data["type"] == "usenet_downloader"
        assert "guid" in data

    async def test_create_downloader_regular_user_forbidden(self, client: AsyncClient, user_headers):
        resp = await client.post(
            "/api/downloaders",
            json={
                "host": "http://usenet-downloader:3000",
                "type": "usenet_downloader",
                "label": "Test",
            },
            headers=user_headers,
        )
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# GET /api/downloaders/{downloader_id}
# ---------------------------------------------------------------------------
class TestGetDownloader:
    async def test_get_downloader(self, client: AsyncClient, db_session, admin_headers):
        dl = await _create_downloader(db_session)

        resp = await client.get(f"/api/downloaders/{dl.guid}", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["label"] == "Test Usenet"
        assert "api_key" not in resp.json()

    async def test_get_downloader_not_found(self, client: AsyncClient, admin_headers):
        fake = uuid.uuid4()
        resp = await client.get(f"/api/downloaders/{fake}", headers=admin_headers)
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# PUT /api/downloaders/{downloader_id}
# ---------------------------------------------------------------------------
class TestUpdateDownloader:
    async def test_update_downloader(self, client: AsyncClient, db_session, admin_headers):
        dl = await _create_downloader(db_session)

        resp = await client.put(
            f"/api/downloaders/{dl.guid}",
            json={
                "host": "http://updated.local:9090",
                "ssl": True,
                "verify_ssl": False,
                "type": "usenet_downloader",
                "label": "Updated Usenet",
            },
            headers=admin_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["label"] == "Updated Usenet"
        assert data["host"] == "http://updated.local:9090"

    async def test_update_downloader_not_found(self, client: AsyncClient, admin_headers):
        fake = uuid.uuid4()
        resp = await client.put(
            f"/api/downloaders/{fake}",
            json={
                "host": "http://x",
                "type": "usenet_downloader",
                "label": "X",
            },
            headers=admin_headers,
        )
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /api/downloaders/{downloader_id}
# ---------------------------------------------------------------------------
class TestDeleteDownloader:
    async def test_delete_downloader(self, client: AsyncClient, db_session, admin_headers):
        dl = await _create_downloader(db_session)

        resp = await client.delete(f"/api/downloaders/{dl.guid}", headers=admin_headers)
        assert resp.status_code == 204

    async def test_delete_downloader_not_found(self, client: AsyncClient, admin_headers):
        fake = uuid.uuid4()
        resp = await client.delete(f"/api/downloaders/{fake}", headers=admin_headers)
        assert resp.status_code == 404

    async def test_delete_downloader_regular_user_forbidden(self, client: AsyncClient, db_session, user_headers):
        dl = await _create_downloader(db_session)

        resp = await client.delete(f"/api/downloaders/{dl.guid}", headers=user_headers)
        assert resp.status_code == 403


@pytest.mark.parametrize("kind", ["sabnzbd", "SABnzbd", "deluge", "DELUGE"])
async def test_retired_types_cannot_be_added_or_reactivated(
    client, db_session, admin_headers, kind
):
    old = await _create_downloader(db_session, type=kind, label="Retired")
    active = await _create_downloader(db_session)
    url = "/api/downloaders"
    payload = {"type": kind, "label": "Retired", "host": "http://unused.invalid"}
    create = await client.post(url, headers=admin_headers, json=payload)
    update = await client.put(f"{url}/{active.guid}", headers=admin_headers, json=payload)
    assert create.status_code == update.status_code == 422
    assert (await client.get(f"{url}/{old.guid}", headers=admin_headers)).status_code == 404
    listed = (await client.get(url, headers=admin_headers)).json()
    assert [(row["guid"], row["type"]) for row in listed] == [
        (str(active.guid), "usenet_downloader")
    ]
    await db_session.refresh(old)
    assert old.type == kind


async def test_internal_discovery_is_admin_only(client, user_headers):
    response = await client.get("/api/downloaders/internal", headers=user_headers)
    assert response.status_code == 403


async def test_internal_discovery_is_read_only(client, admin_headers, monkeypatch):
    import httpx

    async def probe(_self, request, **_kwargs):
        assert request.url.path == "/api/health"
        assert request.url.port == 3000
        if request.url.host in {"torrent-downloader", "ytdlp-downloader"}:
            return httpx.Response(200, json={"status": "ok"})
        assert request.url.host == "usenet-downloader"
        raise httpx.ConnectError("unavailable")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", probe)
    response = await client.get("/api/downloaders/internal", headers=admin_headers)
    assert response.status_code == 200
    items = {d["type"]: d for d in response.json()}
    assert len(items) == 3
    assert items["ytdlp_downloader"]["ready"]
    assert items["torrent_downloader"]["ready"]
    assert not items["usenet_downloader"]["detected"]
    assert (await client.get("/api/downloaders", headers=admin_headers)).json() == []


async def test_provider_config_is_private(client, admin_headers, user_headers, tmp_path, monkeypatch):
    from streamarr.modules.downloads.routes import downloaders

    target = tmp_path / "provider.json"
    monkeypatch.setattr(downloaders, "_PROVIDER_FILE", target)
    url = "/api/downloaders/internal/usenet"
    data = {"host": "news.example.org", "port": 563, "tls": True, "username": "test", "connections": 8}
    assert (await client.get(url, headers=user_headers)).status_code == 403
    assert (await client.put(url, headers=user_headers, json=data)).status_code == 403
    assert (await client.put(url, headers=admin_headers, json=data)).status_code == 422
    saved = await client.put(url, headers=admin_headers, json={**data, "password": "fake-secret"})
    assert saved.json() == data
    assert target.stat().st_mode & 0o777 == 0o600
    assert (await client.get(url, headers=admin_headers)).json() == data
    for changes in ({"host": "other.example.org"}, {"port": 119}, {"tls": False}, {"username":"other"}):
        assert (await client.put(url, headers=admin_headers, json={**data, **changes})).status_code == 422
    saved = await client.put(url, headers=admin_headers, json={**data, "connections": 10})
    assert saved.json()["connections"] == 10
    assert "fake-secret" in target.read_text()

    tuning = {"pipeline_requests": 3, "max_concurrent_jobs": 2, "direct_unpack": False}
    saved = await client.put(url, headers=admin_headers, json={**data, **tuning})
    assert saved.json() == {**data, **tuning}
    assert (await client.get(url, headers=admin_headers)).json() == saved.json()
    legacy = await client.put(url, headers=admin_headers, json=data)
    assert legacy.json() == saved.json()
    for changes in (
        {"pipeline_requests": 0},
        {"max_concurrent_jobs": 17},
        {"direct_unpack": 1},
    ):
        invalid = await client.put(url, headers=admin_headers, json={**data, **changes})
        assert invalid.status_code == 422
    assert (await client.get(url, headers=admin_headers)).json() == saved.json()
