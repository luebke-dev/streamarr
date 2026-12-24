"""Tests for the DownloaderService."""

import uuid
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.http.http import reset_circuit_breakers
from streamarr.modules.downloads.clients import TorrentDownloader, UsenetDownloader
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.schemas.downloader import DownloaderConfig
from streamarr.modules.downloads.services.downloader import DownloaderService


class TestDownloaderCRUD:
    """Test basic CRUD operations for downloaders."""

    @pytest.mark.parametrize("service", ["usenet", "torrent"])
    async def test_create_downloader(self, db_session: AsyncSession, service):
        clients = DownloaderService(db_session)
        config = DownloaderConfig(
            label=service,
            host=f"http://{service}-downloader:3000",
            type=f"{service}_downloader",
        )
        created = await clients.create(config)
        assert created.label == config.label
        assert created.host == config.host
        assert created.type == config.type
        assert created.ssl is False
        assert created.verify_ssl is True
        assert await clients.get_all() == [created]

    @pytest.mark.asyncio
    async def test_get_all_empty(self, db_session: AsyncSession):
        """Test getting all downloaders when none exist."""
        service = DownloaderService(db_session)

        downloaders = await service.get_all()

        assert len(list(downloaders)) == 0

    @pytest.mark.asyncio
    async def test_get_by_id(self, db_session: AsyncSession):
        """Test getting a downloader by ID."""
        service = DownloaderService(db_session)
        created = await service.create(
            DownloaderConfig(
                label="Test",
                host="http://test:8080",
                type="usenet_downloader",
            )
        )

        result = await service.get_by_id(created.guid)

        assert result is not None
        assert result.label == "Test"

    @pytest.mark.asyncio
    async def test_get_by_id_not_found(self, db_session: AsyncSession):
        """Test getting a non-existent downloader."""
        service = DownloaderService(db_session)

        result = await service.get_by_id(uuid.uuid4())

        assert result is None

    @pytest.mark.asyncio
    async def test_update_downloader(self, db_session: AsyncSession):
        """Test updating a downloader."""
        service = DownloaderService(db_session)
        created = await service.create(
            DownloaderConfig(
                label="Original",
                host="http://old:8080",
                type="usenet_downloader",
            )
        )

        raw_downloader = await service.get_model_by_id(created.guid)
        assert raw_downloader is not None

        updated = await service.update(
            raw_downloader,
            DownloaderConfig(
                label="Updated",
                host="http://new:8080",
                type="usenet_downloader",
            ),
        )

        assert updated.label == "Updated"
        assert updated.host == "http://new:8080"
        assert await service.get_by_id(created.guid) == updated

    @pytest.mark.asyncio
    async def test_delete_downloader(self, db_session: AsyncSession):
        """Test deleting a downloader."""
        service = DownloaderService(db_session)
        created = await service.create(
            DownloaderConfig(
                label="Delete Me",
                host="http://delete:8080",
                type="usenet_downloader",
            )
        )

        raw_downloader = await service.get_model_by_id(created.guid)
        assert raw_downloader is not None

        await service.delete(raw_downloader)

        result = await service.get_by_id(created.guid)
        assert result is None


class TestDownloaderClientFactory:
    """Test the get_client static method."""

    @pytest.mark.parametrize(
        ("kind", "client_class"),
        [
            ("usenet_downloader", UsenetDownloader),
            ("USENET_DOWNLOADER", UsenetDownloader),
            ("torrent_downloader", TorrentDownloader),
        ],
    )
    async def test_get_client(self, kind, client_class):
        downloader = Downloader(
            label=kind, host="http://test.invalid:3000", type=kind, verify_ssl=True
        )
        client = DownloaderService.get_client(downloader)
        try:
            assert isinstance(client, client_class)
            assert client.base_url == downloader.host
        finally:
            await client.close()

    @pytest.mark.parametrize("kind", ["sabnzbd", "Deluge", "transmission"])
    def test_unsupported_type_is_rejected(self, kind):
        downloader = Downloader(label="Unknown", host="http://unused.invalid", type=kind)
        with pytest.raises(ValueError, match="Unknown downloader type"):
            DownloaderService.get_client(downloader)
        for link in ("nzb", "magnet", "torrent"):
            assert DownloaderService.compatible_clients([downloader], link) == []


class TestDownloaderResilience:
    """Health/client requests go through the retry + circuit-breaker wrapper."""

    def setup_method(self):
        reset_circuit_breakers()

    def teardown_method(self):
        reset_circuit_breakers()

    @pytest.mark.asyncio
    async def test_health_check_retries_transient_then_ok(
        self, db_session: AsyncSession, monkeypatch
    ):
        service = DownloaderService(db_session)
        downloader = Downloader(
            label="Usenet", host="http://usenet-downloader:3000", type="usenet_downloader"
        )

        calls = {"n": 0}

        async def flaky_get_downloads():
            calls["n"] += 1
            if calls["n"] < 2:
                raise httpx.ConnectError("temporarily down")
            return []

        client = AsyncMock()
        client.get_downloads = flaky_get_downloads
        client.close = AsyncMock()
        monkeypatch.setattr(service, "get_client", lambda d: client)

        # Backoff would sleep; neutralise it for the test.
        monkeypatch.setattr(
            "streamarr.infrastructure.http.http._backoff_delay", lambda *a, **k: 0.0
        )

        healthy = await service.health_check(downloader)
        assert healthy is True
        assert calls["n"] == 2
        client.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_health_check_reports_unhealthy_when_down(
        self, db_session: AsyncSession, monkeypatch
    ):
        service = DownloaderService(db_session)
        downloader = Downloader(
            label="Usenet", host="http://dead:3000", type="usenet_downloader"
        )

        client = AsyncMock()
        client.get_downloads = AsyncMock(side_effect=httpx.ConnectError("down"))
        client.close = AsyncMock()
        monkeypatch.setattr(service, "get_client", lambda d: client)
        monkeypatch.setattr(
            "streamarr.infrastructure.http.http._backoff_delay", lambda *a, **k: 0.0
        )

        healthy = await service.health_check(downloader)
        assert healthy is False
        client.close.assert_awaited_once()
