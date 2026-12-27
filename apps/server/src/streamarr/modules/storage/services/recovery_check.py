"""Fresh, read-only re-acquisition evidence for one marked source."""

from __future__ import annotations

import re
from dataclasses import dataclass
from ipaddress import ip_address
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from pydantic import HttpUrl
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.services.release_search import ReleaseSearchService
from streamarr.modules.downloads.services.download_control import DownloadControlService
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.gaming.services.game_platforms import platform_from_path
from streamarr.modules.gaming.services.game_releases import release_platform
from streamarr.modules.indexers.models.indexer import Indexer
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
    usable_release,
)


@dataclass(frozen=True, repr=False)
class VerifiedLink:
    release_id: UUID
    link_id: UUID
    downloader_id: UUID
    protocol: str
    url: str
    host: str

    async def still_allowed(self, db: AsyncSession) -> bool:
        """A failure, blacklist or configuration change during the search wins."""
        clients = await DownloaderService(db).get_models()
        if not any(
            client.guid == self.downloader_id and client.host == self.host
            for client in DownloaderService.compatible_clients(clients, self.protocol)
        ):
            return False
        return (
            await db.scalar(
                select(MediaReleaseLink.guid)
                .join(
                    MediaRelease,
                    MediaReleaseLink.media_release_guid == MediaRelease.guid,
                )
                .join(Indexer, Indexer.guid == MediaRelease.indexer_guid)
                .where(
                    Indexer.enabled.is_(True),
                    MediaReleaseLink.guid == self.link_id,
                    MediaReleaseLink.link == self.url,
                    MediaReleaseLink.link_type == self.protocol,
                    MediaReleaseLink.blacklisted_reason.is_(None),
                    MediaRelease.guid == self.release_id,
                    MediaRelease.blacklisted_reason.is_(None),
                )
                .with_for_update()
            )
            is not None
        )


def _same_source(
    item: MediaItem, hit: dict, release: MediaRelease, file: MediaFile
) -> bool:
    if (
        hit.get("title") != release.title
        or str(hit.get("indexer_id")) != str(release.indexer_guid)
        or not release.size
        or release.size <= 0
        or hit.get("size") != release.size
    ):
        return False
    if item.media_type == MediaType.GAMES:
        platform = platform_from_path(file.file_path)
        return bool(
            platform
            and platform == release_platform(release.title, release.release_metadata)
        )
    return True


def _eligible_destination(url: str, kind: str) -> bool:
    """Reject links the downloaders cannot use. Never resolve a VPN target here."""
    if kind == "magnet":
        # The torrent engine requires a v1 hash. A selection of individual
        # files in a pack may omit the exact file we want to recover.
        fields = parse_qs(
            urlsplit(url).query, keep_blank_values=True, max_num_fields=100
        )
        topics = fields.get("xt", [])
        return (
            url.startswith("magnet:?")
            and len(topics) == 1
            and re.fullmatch(r"urn:btih:[0-9a-fA-F]{40}", topics[0]) is not None
            and "so" not in fields
        )
    if kind not in {"torrent", "nzb"}:
        return False
    parsed = HttpUrl(url)
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or not parsed.port
    ):
        return False
    host = (parsed.host or "").strip("[]").rstrip(".")
    try:
        addr = ip_address(host)
    except ValueError:
        return "." in host and not host.endswith(
            (".localhost", ".local", ".internal", ".invalid", ".home.arpa")
        )
    return addr.is_global and not addr.is_multicast and not addr.is_reserved


def _live_link(url: str, kind: str, hit: dict) -> bool:
    try:
        if kind in {"magnet", "torrent"} and int(hit.get("seeders") or 0) <= 0:
            return False
        return _eligible_destination(url, kind)
    except (ValueError, TypeError):
        return False


async def _matches_item(db: AsyncSession, item: MediaItem, file: MediaFile) -> bool:
    if item.guid == file.media_item_guid:
        return True
    # A single album import can record the originating song on every track.
    if item.media_type not in (MediaType.SONGS, MediaType.ALBUMS):
        return False
    album = item.parent_guid if item.media_type == MediaType.SONGS else item.guid
    return bool(
        album
        and await db.scalar(
            select(MediaItem.guid).where(
                MediaItem.guid == file.media_item_guid,
                MediaItem.media_type == MediaType.SONGS,
                MediaItem.parent_guid == album,
            )
        )
    )


async def _ready_link(link: MediaReleaseLink, clients: list) -> VerifiedLink | None:
    for client in DownloaderService.compatible_clients(clients, link.link_type):
        status = await DownloadControlService.status(client, require_provider=True)
        vpn = status.wireguard
        if status.paused or vpn.state != ("connected" if vpn.enabled else "direct"):
            continue
        return VerifiedLink(
            link.media_release_guid,
            link.guid,
            client.guid,
            link.link_type,
            link.link,
            client.host,
        )
    return None


async def verify_recovery(db: AsyncSession, file: MediaFile) -> VerifiedLink | None:
    """A cached title or another edition alone is insufficient. Never queue a trial download."""
    if file.source_release_guid is None:
        return None
    clients = await DownloaderService(db).get_models()
    kinds = DownloaderService.supported_link_types(clients)
    release = await db.scalar(
        select(MediaRelease).where(
            MediaRelease.guid == file.source_release_guid,
            MediaRelease.indexer_guid.is_not(None),
            usable_release(kinds),
        )
    )
    if not release:
        return None
    search = ReleaseSearchService(db)
    item = await search.load_media_item(str(release.media_item_guid))
    if not item or not await _matches_item(db, item, file):
        return None

    known = {
        (link.link, link.link_type): link
        for link in release.links
        if link.link_type in kinds and link.blacklisted_reason is None
    }
    # A release for a sibling track must also pass the normal matcher for
    # the actual track whose file is being considered, not just for its album.
    if item.guid != file.media_item_guid:
        item = await search.load_media_item(str(file.media_item_guid))
        if item is None:
            return None
    found = await search.find_matches(item, force=True)
    if not found:
        return None
    for hit, _ in found[0]:
        if not _same_source(item, hit, release, file):
            continue
        for url, kind in search.release_links(hit):
            link = known.get((url, kind))
            if link and _live_link(url, kind, hit):
                return await _ready_link(link, clients)
    return None
