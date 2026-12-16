"""Small, read-only aggregates for the administrator overview."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.models.downloader import Downloader
from streamarr.models.indexer import Indexer
from streamarr.models.library import Library
from streamarr.models.media import MediaFile, MediaItem, MediaType
from streamarr.models.user import User


async def dashboard_summary(db: AsyncSession) -> dict:
    # Count tracks and books under their parents, but not nested show records.
    kinds = (
        MediaType.MOVIES,
        MediaType.SHOWS,
        MediaType.GAMES,
        MediaType.SONGS,
        MediaType.BOOKS,
    )
    catalog = await db.execute(
        select(MediaItem.media_type, func.count())
        .where(
            MediaItem.media_type.in_(kinds),
            (MediaItem.media_type != MediaType.SHOWS) | MediaItem.parent_guid.is_(None),
        )
        .group_by(MediaItem.media_type)
    )
    # Index sizes are cheap and don't require walking network mounts on the API thread.
    sizes = await db.execute(
        select(MediaItem.media_type, func.sum(MediaFile.file_size))
        .join(MediaFile, MediaFile.media_item_guid == MediaItem.guid)
        .group_by(MediaItem.media_type)
    )
    return {
        "catalog": {kind.value: count for kind, count in catalog},
        "indexed_bytes": {kind.value: int(size or 0) for kind, size in sizes},
        "users": await db.scalar(select(func.count()).select_from(User)),
        "libraries": await db.scalar(
            select(func.count()).select_from(Library).where(Library.enabled)
        ),
        "indexers": await db.scalar(
            select(func.count()).select_from(Indexer).where(Indexer.enabled)
        ),
        "downloaders": await db.scalar(select(func.count()).select_from(Downloader)),
    }
