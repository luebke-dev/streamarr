"""Read the download queue and dashboard previews without running import code."""

import asyncio
import logging
from collections import defaultdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, load_only

from streamarr.modules.downloads.album_scope import album_target
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.schemas.downloader import DOWNLOADER_TYPES
from streamarr.modules.downloads.services.download_status import (
    can_retry_submission,
    download_phase,
)
from streamarr.modules.downloads.services.queue_results import (
    CHECKABLE,
    apply_outcome,
    show_queue_results,
)
from streamarr.modules.media.models.media import (
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.media.services.media_hierarchy import (
    EPISODE,
    hierarchy_labels,
    is_show_tree,
    show_level,
)
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)


def _title_path():
    # Only scalar relationships. A download still produces exactly one row.
    fields = (
        MediaItem.title,
        MediaItem.media_type,
        MediaItem.parent_guid,
        MediaItem.sequence_number,
    )
    return (
        joinedload(Download.media_release_link)
        .load_only(MediaReleaseLink.link_type)
        .joinedload(MediaReleaseLink.release)
        .load_only(MediaRelease.release_metadata, MediaRelease.size)
        .joinedload(MediaRelease.media_item)
        .load_only(*fields)
        .joinedload(MediaItem.parent)
        .load_only(*fields)
        .joinedload(MediaItem.parent)
        .load_only(MediaItem.title)
    )


def display_metadata(download: Download) -> dict:
    """Retain the original downloader title when the catalog link is gone."""
    info = {
        "display_title": download.title,
        "type": download.type,
        "media_item_guid": None,
        "media_title": None,
        "show_title": None,
        "season_number": None,
        "episode_number": None,
    }
    link = download.media_release_link
    if not link or not link.release or not link.release.media_item:
        return info
    try:
        info.update(_linked_metadata(link))
    except (AttributeError, KeyError, TypeError, ValueError, RuntimeError):
        logger.warning("Invalid linked metadata for download %s", download.guid)
    return info


def _linked_metadata(link: MediaReleaseLink) -> dict:
    album = album_target(link)
    item = album or link.release.media_item
    info: dict = {
        "media_item_guid": str(item.guid),
        "media_title": item.title,
        "display_title": item.title,
    }
    parent = item.parent
    if album is not None:
        info["type"] = MediaType.ALBUMS.value
        if parent:
            info["display_title"] = f"{parent.title} - {item.title}"
    elif item.media_type == MediaType.SONGS and parent and parent.parent:
        info["display_title"] = f"{parent.parent.title} - {item.title}"
    elif is_show_tree(item.media_type):
        labels = hierarchy_labels(item, parent, parent.parent if parent else None)
        for key in ("show_title", "season_number", "episode_number"):
            info[key] = labels[key]
        if labels["show_title"] and show_level(item, parent) == EPISODE:
            number = f"S{labels['season_number'] or 0:02d}E{labels['episode_number'] or 0:02d}"
            info["display_title"] = f"{labels['show_title']} - {number} - {item.title}"
    return info


async def queue_titles(
    db: AsyncSession, external_ids: list[str]
) -> dict[tuple[UUID, str], str]:
    """Use the newest title per downloader and external job ID."""
    query = (
        select(Download)
        .where(Download.external_id.in_(external_ids))
        .options(
            load_only(
                Download.downloader_id,
                Download.external_id,
                Download.type,
                Download.title,
            ),
            _title_path(),
        )
        .order_by(Download.created_at, Download.guid)
    )
    return {
        (row.downloader_id, row.external_id): display_metadata(row)["display_title"]
        for row in await db.scalars(query)
        if row.external_id is not None
    }


async def list_downloads(
    db: AsyncSession, user_guid: UUID | None = None, *, limit: int | None = None
) -> list[dict]:
    """List all downloads with resolved media information.

    Args:
        user_guid: Optional filter by user GUID

    Returns:
        List of dicts ready for DownloadResponse construction
    """
    query = select(Download)
    if user_guid:
        query = query.where(Download.user_guid == user_guid)
    if limit is not None:
        query = query.limit(limit)
    return await read_downloads(db, query)


async def read_downloads(
    db: AsyncSession, query, *, outcomes: dict[UUID, str] | None = None
) -> list[dict]:
    """Hydrate only the selected rows. A page already owns its snapshot."""
    query = query.options(
        _title_path(),
        joinedload(Download.started_by).load_only(User.first_name, User.last_name),
        joinedload(Download.downloader).load_only(
            Downloader.label, Downloader.type, Downloader.host, Downloader.verify_ssl
        ),
    ).order_by(Download.created_at.desc(), Download.guid)
    downloads = await db.scalars(query)

    response = []
    candidates: dict[Downloader, list[dict]] = defaultdict(list)
    for download in downloads:
        meta = display_metadata(download)
        # Keep the original record, but don't offer live controls on a
        # job that Streamarr can no longer reach.
        status = download.status
        if (
            download.downloader
            and download.downloader.type.lower() not in DOWNLOADER_TYPES
            and status.lower() not in {"imported", "failed", "completed", "cancelled"}
        ):
            status = "inactive"
        response.append(
            {
                "guid": str(download.guid),
                "title": download.title,
                "display_title": meta["display_title"],
                "type": meta["type"],
                "status": status,
                "status_phase": download_phase(status),
                "status_detail": download.error_reason,
                "can_retry_submission": status != "inactive"
                and can_retry_submission(download),
                "progress": download.progress,
                "speed_bps": None if status == "inactive" else download.speed_bps,
                "media_item_guid": meta["media_item_guid"],
                "media_title": meta["media_title"],
                "show_title": meta["show_title"],
                "season_number": meta["season_number"],
                "episode_number": meta["episode_number"],
                # Identity on the downloader, so the UI can join the live
                # job (speed/progress/bytes) onto this row instead of
                # matching by release name.
                "external_id": download.external_id,
                "priority": download.priority,
                # Total size lives on the release; the UI needs it for
                # "1.2 / 3.4 GB" and the ETA.
                "size_bytes": (
                    download.media_release_link.release.size
                    if download.media_release_link
                    and download.media_release_link.release
                    else None
                ),
                "downloader_guid": download.downloader_id,
                "downloader_name": download.downloader.label
                if download.downloader
                else None,
                "downloader_type": download.downloader.type
                if download.downloader
                else None,
                "user_guid": str(download.user_guid) if download.user_guid else None,
                "started_by_name": (
                    f"{download.started_by.first_name} {download.started_by.last_name}".strip()
                    if download.started_by
                    else None
                ),
                "created_at": download.created_at,
                "error_reason": download.error_reason,
            }
        )

        if download.downloader and download.external_id and status.lower() in CHECKABLE:
            if outcomes is None:
                candidates[download.downloader].append(response[-1])
            elif result := outcomes.get(download.guid):
                apply_outcome(response[-1], result)

    await asyncio.gather(
        *(show_queue_results(d, rows) for d, rows in candidates.items())
    )
    return response
