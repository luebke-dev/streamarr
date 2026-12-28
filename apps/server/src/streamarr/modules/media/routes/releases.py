import logging
import math
import uuid

from fastapi import APIRouter, HTTPException, Query

from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.infrastructure.http.rate_limiter import check_permission_limit
from streamarr.modules.acquisition.tasks import search_media_item_releases
from streamarr.modules.downloads.services.download_status import download_phase
from streamarr.modules.downloads.tasks import (
    add_download,
    add_music_download,
    add_show_download,
)
from streamarr.modules.gaming.services.game_releases import game_releases
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.media.models.media import (
    MediaItem,
    MediaType,
)
from streamarr.modules.media.schemas.media import (
    MediaReleaseCreate,
    MediaReleaseRead,
    PaginatedMediaReleasesResponse,
)
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.media.services.media_access import (
    get_visible_media_item,
    require_media_mutation_access,
    require_media_read_access,
)
from streamarr.modules.media.services.media_hierarchy import is_show_tree

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/{item_guid}/releases", response_model=PaginatedMediaReleasesResponse)
async def get_media_item_releases(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    rescore: bool = Query(True, description="Re-score releases with current rules"),
):
    """Get available releases for a media item.

    Releases are re-scored on each request by default to reflect any
    changes to scoring rules or preferences.
    """
    service = LibraryService(db)

    # Verify item exists
    media_item = await service.get_media_item(item_guid, load_releases=True)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_read_access(
        current_user,
        permissions,
        media_item,
        hide_age_denials=True,
    )

    # Get releases
    releases = media_item.releases

    # Re-score releases if requested
    if rescore and releases:
        releases = await service.rescore_releases(media_item, releases)

    total = len(releases)

    # Sort by score descending before pagination
    releases = sorted(releases, key=lambda r: r.score or 0, reverse=True)

    start = (page - 1) * per_page
    end = start + per_page
    paginated_releases = releases[start:end]

    total_pages = math.ceil(total / per_page) if total > 0 else 1

    releases_read = [MediaReleaseRead.model_validate(r) for r in paginated_releases]

    return PaginatedMediaReleasesResponse(
        items=releases_read,
        total=total,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
    )


@router.delete("/{item_guid}/releases/{release_guid}", status_code=204)
async def delete_media_release(
    db: DatabaseSession,
    current_user: CurrentSuperuser,  # noqa: ARG001
    item_guid: uuid.UUID,
    release_guid: uuid.UUID,
):
    """Delete a single release for a media item (admin only)."""
    service = MediaService(db)
    if not await service.delete_release(release_guid, media_item_guid=item_guid):
        raise HTTPException(status_code=404, detail="Release not found")


@router.delete("/{item_guid}/releases", status_code=204)
async def delete_all_media_releases(
    db: DatabaseSession,
    current_user: CurrentSuperuser,  # noqa: ARG001
    item_guid: uuid.UUID,
):
    """Delete all releases for a media item (admin only)."""
    if await db.get(MediaItem, item_guid) is None:
        raise HTTPException(status_code=404, detail="Media item not found")
    service = MediaService(db)
    await service.delete_all_releases(item_guid)


@router.post("/{item_guid}/releases", response_model=MediaReleaseRead)
async def create_media_release(
    db: DatabaseSession,
    current_user: CurrentUser,
    item_guid: uuid.UUID,
    release: MediaReleaseCreate,
):
    """Create a new release for a media item."""
    service = LibraryService(db)

    # Verify item exists
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_mutation_access(current_user, media_item)

    # Create release
    new_release = await service.create_media_release(
        media_item_guid=item_guid,
        title=release.title,
        size=release.size,
        quality=release.quality,
        score=release.score,
        indexer_guid=release.indexer_guid,
        publish_date=release.publish_date,
    )

    # Re-fetch with links to avoid lazy-loading in async context
    new_release = await MediaService(db).get_release_with_links(new_release.guid)

    return MediaReleaseRead.model_validate(new_release)


@router.post("/{item_guid}/releases/search", status_code=202)
async def search_media_releases(
    db: DatabaseSession,
    item_guid: uuid.UUID,
    current_user: CurrentSuperuser,
):
    """Trigger a release search for a media item (admin only).

    Queues a background task to search all configured indexers for releases.
    Results will appear in the releases list once the search completes.
    """
    if await db.get(MediaItem, item_guid) is None:
        raise HTTPException(status_code=404, detail="Media item not found")
    await search_media_item_releases.kiq(
        str(item_guid),
        str(current_user.guid),
    )

    return {"message": "Release search queued", "item_guid": str(item_guid)}


@router.post("/{item_guid}/releases/{release_guid}/download", status_code=202)
async def download_media_release(
    db: DatabaseSession,
    current_user: CurrentSuperuser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    release_guid: uuid.UUID,
):
    """Trigger a manual download for a specific release.

    Queues the release for download using the first available download link.
    """

    media_item = await get_visible_media_item(db, item_guid, current_user, permissions)

    # Get the release with its links
    release = await MediaService(db).get_item_release_with_links(
        item_guid, release_guid
    )
    if not release:
        raise HTTPException(status_code=404, detail="Release not found")

    if not release.links:
        raise HTTPException(status_code=400, detail="Release has no download links")

    if media_item.media_type == MediaType.GAMES:
        targets = await game_releases(db, item_guid)
        from streamarr.modules.gaming.services.game_offerings import platform_allowed

        if not any(
            release_guid in choices and platform_allowed(permissions, slug)
            for slug, choices in targets.items()
        ):
            raise HTTPException(422, "No usable release for an enabled platform")

    # Enforce per-user indexer-downloads rate limit (manual release-pick).
    allowed = await check_permission_limit(
        current_user.guid, "indexer_downloads", permissions
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Download rate limit reached. Please wait.",
        )

    # Pick the first link
    link = release.links[0]

    # Dispatch the appropriate worker task based on media type
    if media_item.media_type in (MediaType.SONGS, MediaType.ALBUMS):
        await add_music_download.kiq(
            str(link.guid),
            str(current_user.guid),
        )
    elif is_show_tree(media_item.media_type):
        # Every level of the show tree uses the show flow; the download row's
        # own type comes from the media item either way, but the hint decides
        # the downloader set and what the log says it queued.
        await add_show_download.kiq(
            str(link.guid),
            str(current_user.guid),
        )
    else:
        await add_download.kiq(str(link.guid), str(current_user.guid))

    return {"status": "queued", "release_title": release.title}


@router.get("/{item_guid}/downloads")
async def get_media_item_downloads(
    db: DatabaseSession,
    current_user: CurrentSuperuser,  # noqa: ARG001
    item_guid: uuid.UUID,
):
    """Get all downloads associated with a media item (superuser only)."""

    # Verify item exists
    service = LibraryService(db)
    media_item = await service.get_media_item(item_guid)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    downloads = await MediaService(db).get_downloads_for_item(item_guid)

    return [
        {
            "guid": str(d.guid),
            "title": d.title,
            "status": d.status,
            "status_phase": download_phase(d.status),
            "status_detail": d.error_reason,
            "progress": d.progress,
            "external_id": d.external_id,
            "error_reason": d.error_reason,
            "created_at": d.created_at,
            "started_by_name": (
                f"{d.started_by.first_name} {d.started_by.last_name}".strip()
                if d.started_by
                else None
            ),
        }
        for d in downloads
    ]


# ==================== External IDs ====================
