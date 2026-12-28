"""Share only verified album offers between tracks of the same catalog album."""

from uuid import UUID

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from streamarr.modules.media.models.media import (
    DOWNLOAD_LINK_TYPES,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)

_INDEXER_LINKS = DOWNLOAD_LINK_TYPES - {"youtube"}
_PACK = "artist_album"


def album_target(link: MediaReleaseLink) -> MediaItem | None:
    """Resolve the list entry without changing the original import target."""
    if link.link_type not in _INDEXER_LINKS:
        return None
    item = link.release.media_item
    if item.media_type == MediaType.ALBUMS:
        return item
    if (
        item.media_type == MediaType.SONGS
        and is_album_offer(link.release)
        and item.parent
        and item.parent.media_type == MediaType.ALBUMS
    ):
        return item.parent
    return None


def is_album_offer(release: MediaRelease | None) -> bool:
    return bool(release and (release.release_metadata or {}).get("match_type") == _PACK)


def record_album_result(release: MediaRelease, songs, imported) -> None:
    """Store only unmatched track IDs. An alternate edition can still supply them."""
    metadata = dict(release.release_metadata or {})
    missing = {str(s.guid): True for s in songs if s.guid not in imported}
    if missing:
        metadata["unmatched_tracks"] = missing
    else:
        metadata.pop("unmatched_tracks", None)
    release.release_metadata = metadata


def missed_album_releases(item_id: UUID):
    """The same indexer pack can have a separate release and URL per song."""
    previous = aliased(MediaRelease)
    return (
        select(MediaRelease.guid)
        .join(
            previous,
            (previous.title == MediaRelease.title)
            & previous.size.is_not_distinct_from(MediaRelease.size),
        )
        .where(
            MediaRelease.media_item_guid == item_id,
            MediaRelease.release_metadata["match_type"].as_string() == _PACK,
            previous.release_metadata["unmatched_tracks"][str(item_id)]
            .as_boolean()
            .is_(True),
        )
        .correlate(None)
    )


def _links():
    return (
        select(MediaReleaseLink.guid)
        .join(MediaRelease, MediaReleaseLink.media_release_guid == MediaRelease.guid)
        .correlate(None)
    )


def _album_offers():
    return (
        _links()
        .join(MediaItem, MediaItem.guid == MediaRelease.media_item_guid)
        .where(
            MediaReleaseLink.link_type.in_(_INDEXER_LINKS),
            (MediaItem.media_type == MediaType.ALBUMS)
            | (
                (MediaItem.media_type == MediaType.SONGS)
                & (MediaRelease.release_metadata["match_type"].as_string() == _PACK)
            ),
        )
    )


def album_links(album_id):
    """Match across independent song searches, mirrors and indexer protocols."""
    return _album_offers().where(
        (MediaItem.guid == album_id)
        | (
            (MediaItem.media_type == MediaType.SONGS)
            & (MediaItem.parent_guid == album_id)
        )
    )


def _owner():
    return case(
        (MediaItem.media_type == MediaType.ALBUMS, MediaItem.guid),
        (MediaItem.media_type == MediaType.SONGS, MediaItem.parent_guid),
    )


def covering_links(item_id: UUID):
    """Direct jobs plus an album job that covers this item, including import."""
    owner = (
        select(_owner())
        .where(MediaItem.guid == item_id)
        .correlate(None)
        .scalar_subquery()
    )
    album = (
        select(MediaItem.guid)
        .where(MediaItem.guid == owner, MediaItem.media_type == MediaType.ALBUMS)
        .correlate(None)
        .scalar_subquery()
    )
    direct = _links().where(
        MediaRelease.media_item_guid == item_id,
        MediaReleaseLink.link_type.in_(DOWNLOAD_LINK_TYPES),
    )
    return direct.union_all(album_links(album))


async def lock_album(db: AsyncSession, link_id: UUID) -> MediaItem | None:
    """Serialize claims on the album, even for different URLs and workers."""
    owner = (
        _album_offers()
        .where(MediaReleaseLink.guid == link_id)
        .with_only_columns(_owner(), maintain_column_froms=True)
        .scalar_subquery()
    )
    return await db.scalar(
        select(MediaItem)
        .where(MediaItem.guid == owner, MediaItem.media_type == MediaType.ALBUMS)
        .with_for_update(key_share=True)
    )
