"""Configuration and routing for Streamarr downloaders."""

import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.http.http import call_with_resilience, host_key
from streamarr.modules.downloads.clients import (
    TorrentDownloader,
    UsenetDownloader,
    YtdlpDownloader,
)
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.queries import SUPPORTED_DOWNLOADER
from streamarr.modules.downloads.schemas.downloader import (
    DownloaderConfig,
    DownloaderRead,
    DownloaderType,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")

WEBHOOK_DOWNLOADERS: dict[str, DownloaderType] = {
    "torrent": "torrent_downloader",
    "usenet": "usenet_downloader",
    "ytdlp": "ytdlp_downloader",
}

# Also used for discovery and privileged operations such as importing VPN
# profiles. Never send these requests to an editable downloader URL.
BUNDLED_ENDPOINTS = {
    service: f"http://{service}-downloader:3000" for service in WEBHOOK_DOWNLOADERS
}

DownloaderClient = TorrentDownloader | UsenetDownloader | YtdlpDownloader


class DownloaderService:
    """Service for managing download clients"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_all(self) -> list[DownloaderRead]:
        """Get all supported, configured downloaders."""
        return [DownloaderRead.model_validate(d) for d in await self.get_models()]

    async def get_models(self) -> list[Downloader]:
        """Internal client construction only. API responses must use get_all()."""
        result = await self.db.execute(select(Downloader).where(SUPPORTED_DOWNLOADER))
        rows = result.scalars().all()
        logger.debug("Retrieved %d downloaders", len(rows))
        return list(rows)

    async def get_model_by_id(self, downloader_id: str | uuid.UUID) -> Downloader | None:
        """Return a configured Streamarr downloader for internal use."""
        if isinstance(downloader_id, str):
            downloader_id = uuid.UUID(downloader_id)
        result = await self.db.execute(
            select(Downloader).where(Downloader.guid == downloader_id, SUPPORTED_DOWNLOADER)
        )
        return result.scalar_one_or_none()

    async def get_by_id(self, downloader_id: str | uuid.UUID) -> DownloaderRead | None:
        """Get a downloader by its GUID (redacted)."""
        db_downloader = await self.get_model_by_id(downloader_id)
        return DownloaderRead.model_validate(db_downloader) if db_downloader else None

    async def create(self, downloader: DownloaderConfig) -> DownloaderRead:
        """Create a new downloader"""
        db_downloader = Downloader(**downloader.model_dump())
        self.db.add(db_downloader)
        await self.db.commit()
        await self.db.refresh(db_downloader)
        logger.info("Created downloader: guid=%s type=%s", db_downloader.guid, db_downloader.type)
        return DownloaderRead.model_validate(db_downloader)

    async def update(
        self, db_downloader: Downloader, downloader_in: DownloaderConfig
    ) -> DownloaderRead:
        downloader_data = downloader_in.model_dump(exclude_unset=True)
        for key, value in downloader_data.items():
            setattr(db_downloader, key, value)
        self.db.add(db_downloader)
        await self.db.commit()
        await self.db.refresh(db_downloader)
        logger.info("Updated downloader: guid=%s fields=%s", db_downloader.guid, list(downloader_data.keys()))
        return DownloaderRead.model_validate(db_downloader)

    @staticmethod
    def get_client(downloader: Downloader) -> DownloaderClient:
        """Build a signed client only for a supported service."""
        kind = downloader.type.lower()
        if kind == WEBHOOK_DOWNLOADERS["torrent"]:
            return TorrentDownloader(downloader.host, verify_ssl=downloader.verify_ssl)
        if kind == WEBHOOK_DOWNLOADERS["usenet"]:
            return UsenetDownloader(downloader.host, verify_ssl=downloader.verify_ssl)
        if (
            kind == WEBHOOK_DOWNLOADERS["ytdlp"]
            and downloader.host == BUNDLED_ENDPOINTS["ytdlp"]
        ):
            return YtdlpDownloader()
        raise ValueError(f"Unknown downloader type: {downloader.type}")

    @classmethod
    def supported_link_types(cls, downloaders) -> frozenset[str]:
        from streamarr.modules.media.models.media import DOWNLOAD_LINK_TYPES

        return frozenset(
            kind for kind in DOWNLOAD_LINK_TYPES if cls.compatible_clients(downloaders, kind)
        )

    @staticmethod
    def compatible_clients(downloaders, link_type):
        """Use the same protocol and VPN policy for initial dispatch and retries."""
        service = {
            "nzb": "usenet",
            "magnet": "torrent",
            "torrent": "torrent",
            "youtube": "ytdlp",
        }.get((link_type or "").lower())
        if not service:
            return []
        kind = WEBHOOK_DOWNLOADERS[service]
        matches = [d for d in downloaders if (d.type or "").lower() == kind]
        # An alternative instance may have a different egress policy. Never
        # fail over from an installed bundled client to another host.
        for client in matches:
            host = str(getattr(client, "host", "")).rstrip("/").lower()
            if host == BUNDLED_ENDPOINTS[service]:
                return [client]
        return matches

    @staticmethod
    def _breaker_key(downloader: Downloader) -> str:
        """Per-host circuit-breaker key for a downloader's client host."""
        return f"downloader:{host_key(downloader.host)}"

    async def client_request(
        self,
        downloader: Downloader,
        operation: Callable[[], Awaitable[T]],
    ) -> T:
        """Run a downloader-client call through the shared resilience wrapper.

        ``operation`` is a zero-arg callable returning an awaitable, e.g.
        ``lambda: client.get_downloads()``. Transient transport failures are
        retried with exponential backoff, and a repeatedly-unreachable
        downloader trips a per-host circuit breaker so we fail fast (with
        :class:`~streamarr.infrastructure.http.http.CircuitOpenError`) instead of hammering a
        host that is down. Successful calls behave exactly as before.
        """
        return await call_with_resilience(
            operation, breaker_key=self._breaker_key(downloader)
        )

    async def health_check(self, downloader: Downloader) -> bool:
        """Best-effort reachability probe for a downloader.

        Issues a lightweight status request through :meth:`client_request`, so
        a downloader that is briefly unreachable is retried before being
        reported unhealthy. Returns ``True`` if the downloader answered,
        ``False`` otherwise.
        """
        client = self.get_client(downloader)
        try:
            await self.client_request(downloader, client.get_status)
            return True
        except Exception:
            logger.info(
                "Downloader health check failed guid=%s host=%s",
                downloader.guid,
                downloader.host,
                exc_info=True,
            )
            return False
        finally:
            try:
                await client.close()
            except Exception:
                logger.debug(
                    "Failed to close downloader client guid=%s", downloader.guid,
                    exc_info=True,
                )

    async def delete(self, downloader: Downloader) -> None:
        """Delete a downloader"""
        logger.info("Deleting downloader: guid=%s type=%s", downloader.guid, downloader.type)
        await self.db.delete(downloader)
        await self.db.commit()
