"""Game releases are discovered by title and acquired for one platform."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.services.release_matcher import game_title_matches
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.gaming.models.platform import Platform
from streamarr.modules.gaming.services.game_offerings import offered_platforms
from streamarr.modules.gaming.services.game_platforms import (
    GIGABYTE_SIZE,
    SUPPORTED_PLATFORMS,
    normalize_platforms,
    platform_from_release_title,
)
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
    usable_release,
)


def release_platform(title: str | None, metadata: dict | None) -> str | None:
    # Old plugin records defaulted "platform" to PC even for untagged ROMs.
    explicit = (metadata or {}).get("game_platform")
    if isinstance(explicit, str) and explicit in SUPPORTED_PLATFORMS:
        if explicit != "gb" or not title or not GIGABYTE_SIZE.search(title):
            return explicit
    return platform_from_release_title(title)


async def download_platform(db: AsyncSession, download: Download) -> str | None:
    """Preserve the chosen platform through import retries and priority changes."""
    metadata = await db.scalar(
        select(MediaRelease.release_metadata)
        .join(
            MediaReleaseLink, MediaReleaseLink.media_release_guid == MediaRelease.guid
        )
        .where(MediaReleaseLink.guid == download.media_release_link_guid)
    )
    return release_platform(download.title, metadata)


async def _platforms_for(db: AsyncSession, games: set[UUID]) -> dict[UUID, set[str]]:
    names: dict[UUID, list[str]] = defaultdict(list)
    for guid, name in await db.execute(
        select(MediaItem.guid, Platform.name)
        .select_from(MediaItem)
        .join(MediaItem.platforms)
        .where(MediaItem.guid.in_(games))
    ):
        names[guid].append(name)
    return {
        guid: normalize_platforms(values) & SUPPORTED_PLATFORMS
        for guid, values in names.items()
    }


async def catalog_platforms(db: AsyncSession, game: UUID) -> set[str]:
    return (await _platforms_for(db, {game})).get(game, set())


async def game_release_targets(
    db: AsyncSession,
    link_types: frozenset[str],
    *,
    game: UUID | None = None,
    platforms: set[str] | None = None,
    game_ids: set[UUID] | None = None,
    installed: ColumnElement[bool] | None = None,
) -> dict[UUID, dict[str, set[UUID]]]:
    """The same platform check for a single launch and the whole browse page."""
    if not link_types:
        return {}
    query = (
        select(
            MediaRelease.media_item_guid,
            MediaRelease.guid,
            MediaRelease.title,
            MediaRelease.release_metadata,
            MediaRelease.indexer_guid,
            MediaItem.title,
        )
        .join(MediaItem, MediaItem.guid == MediaRelease.media_item_guid)
        .where(usable_release(link_types))
    )
    if game is None:
        if game_ids is not None:
            query = query.where(MediaRelease.media_item_guid.in_(game_ids))
        if installed is None:
            installed = MediaItem.files.any(MediaFile.file_path != "")
        query = query.where(
            MediaItem.media_type == MediaType.GAMES,
            ~installed,
        )
    else:
        query = query.where(MediaRelease.media_item_guid == game)

    offered = await offered_platforms(db)
    tagged: dict[UUID, dict[str, set[UUID]]] = {}
    untagged: dict[UUID, set[UUID]] = defaultdict(set)
    for owner, guid, title, metadata, indexer, game_title in await db.execute(query):
        # Recheck title identity for indexer hits cached by earlier searches.
        if indexer and not game_title_matches(title, game_title):
            continue
        slug = release_platform(title, metadata)
        if slug is None:
            untagged[owner].add(guid)
        elif slug in offered:
            tagged.setdefault(owner, {}).setdefault(slug, set()).add(guid)
    if untagged:
        # Only one known system is safe for an untagged ROM. Prefer explicit tags.
        known = (
            {game: platforms}
            if game is not None and platforms is not None
            else await _platforms_for(db, set(untagged))
        )
        for owner, releases in untagged.items():
            systems = known.get(owner, set())
            if len(systems) == 1 and systems <= offered:
                tagged.setdefault(owner, {}).setdefault(next(iter(systems)), releases)
    return tagged


async def game_releases(
    db: AsyncSession,
    game: UUID,
    *,
    link_types: frozenset[str] | None = None,
    platforms: set[str] | None = None,
) -> dict[str, set[UUID]]:
    """Usable releases keyed by target. Never guess a system from a user's last ROM."""
    if link_types is None:
        clients = await DownloaderService(db).get_models()
        link_types = DownloaderService.supported_link_types(clients)
    targets = await game_release_targets(db, link_types, game=game, platforms=platforms)
    return targets.get(game, {})
