"""Unified availability check for all media types."""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.models.media_watch import MediaRequest
from streamarr.modules.acquisition.services.acquisition import WATCH_STATES
from streamarr.modules.downloads.services.download_control import (
    playback_download_phase,
)
from streamarr.modules.downloads.services.download_status import playback_requested
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
)
from streamarr.modules.media.services.media_access import can_discover_media
from streamarr.modules.media.services.media_hierarchy import (
    SEASON,
    is_episode_candidate,
    show_level,
)
from streamarr.modules.playback.queries import (
    current_download,
    release_flags,
    song_sources_failed,
)
from streamarr.modules.playback.services.show_resume import (
    ShowResumeError,
    ShowResumeService,
    find_next_episode,
)
from streamarr.modules.playback.services.source_selection import local_source
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions

logger = logging.getLogger(__name__)


@dataclass
class AvailabilityResult:
    """Result of an availability check."""

    status: str  # "available", "downloading", "searching", "unavailable"
    target_guid: uuid.UUID | None = None
    target_action: str | None = None  # "resume", "next", "start", "replay"
    progress_seconds: int = 0
    download_progress: float | None = None
    download_status: str | None = None
    download_phase: str | None = None
    download_status_detail: str | None = None
    is_watched: bool = False
    access: dict | None = None
    installation: dict | None = None


@dataclass
class Viewer:
    user: User
    permissions: EffectivePermissions

    def visible(self, item: MediaItem) -> bool:
        return can_discover_media(self.user, self.permissions, item)

    async def lock(
        self, db: AsyncSession, item: MediaItem
    ) -> AvailabilityResult | None:
        from streamarr.modules.acquisition.services.stream_requests import play_state

        state = await play_state(db, self.user, self.permissions, item)
        if state is None:
            return None
        return AvailabilityResult(
            status="available" if state["state"] == "approved" else "restricted",
            target_guid=item.guid,
            access=state,
        )


async def check_availability(
    db: AsyncSession,
    media_item: MediaItem,
    user_guid: uuid.UUID,
    *,
    game_platform: str | None = None,
    viewer: Viewer | None = None,
) -> AvailabilityResult:
    """Check availability for any media type.

    - Movies/Episodes/Songs: check files → downloads → releases → trigger search
    - Shows: find next unplayed episode across all seasons, check its availability
    - Seasons: find next unplayed episode in this season, check its availability
    - Games: configured start, installed version, active job or matching release
    - Artists/Albums: check if any child has files
    """
    media_type = media_item.media_type.value
    logger.info(
        "Checking availability for %s (%s, type=%s, parent=%s)",
        media_item.title,
        media_item.guid,
        media_type,
        media_item.parent_guid,
    )

    if (
        viewer
        and media_type not in ("SHOWS", "SEASONS")
        and (locked := await viewer.lock(db, media_item))
    ):
        return locked
    if media_type == "GAMES":
        from streamarr.modules.gaming.services.container_profiles import (
            configured_game_start,
        )

        if viewer and game_platform in (None, "pc"):
            from streamarr.modules.gaming.services.installs.views import (
                status as installation_status,
            )

            installation = await installation_status(
                db, media_item, viewer.user, viewer.permissions
            )
            if installation["state"] == "shared":
                return AvailabilityResult(
                    status="setup_required"
                    if installation["restriction"]
                    else "available",
                    target_guid=media_item.guid,
                    installation=installation,
                )
            if installation["state"] == "waiting":
                from streamarr.modules.gaming.services.container_profiles import (
                    available_platforms,
                )

                if game_platform == "pc" or not any(
                    p["can_launch"]
                    for p in await available_platforms(
                        db, media_item, viewer.permissions
                    )
                ):
                    return AvailabilityResult(
                        status="setup_required",
                        target_guid=media_item.guid,
                        installation=installation,
                    )
        if configured_game_start(media_item):
            return AvailabilityResult(status="available", target_guid=media_item.guid)
        return await _check_leaf_availability(
            db,
            media_item,
            user_guid,
            game_platform=game_platform,
            permissions=viewer.permissions if viewer else None,
        )

    # Shows (top-level, no parent) — find next unplayed episode
    if media_type == "SHOWS" and media_item.parent_guid is None:
        return await _check_show_availability(db, media_item, user_guid, viewer)

    # Explicit seasons never own a video file, even while metadata is syncing.
    # Legacy SHOWS children can be either seasons or individual episodes.
    if media_type in ("SEASONS", "SHOWS"):
        parent = (
            await db.get(MediaItem, media_item.parent_guid)
            if media_type == "SHOWS"
            else None
        )
        if media_type == "SEASONS" or show_level(media_item, parent) == SEASON:
            children = await _get_children(db, media_item.guid)
            return await _check_season_availability(
                db, media_item, children, user_guid, viewer
            )

    # Artists/Albums — check if any child track has files
    if media_type in ("ARTISTS", "ALBUMS"):
        return await _check_collection_availability(db, media_item, user_guid, viewer)

    # Leaf items: Movies, Episodes, Songs, Music
    return await _check_leaf_availability(db, media_item, user_guid)


async def _pending_song_status(db, item_guid, user_guid) -> AvailabilityResult | None:
    """A recent lookup can still be in the queue when the player first polls."""
    from streamarr.modules.acquisition.services import search_dispatch

    if await search_dispatch.active(item_guid):
        return AvailabilityResult(
            status="searching",
            target_guid=item_guid,
            download_status="searching",
            download_phase="searching",
        )

    if await song_sources_failed(db, item_guid):
        return AvailabilityResult(
            status="unavailable",
            target_guid=item_guid,
            download_status="failed",
            is_watched=await _is_watched(db, item_guid, user_guid),
        )
    return None


async def _check_leaf_availability(
    db: AsyncSession,
    media_item: MediaItem,
    user_guid: uuid.UUID,
    *,
    game_platform: str | None = None,
    permissions=None,
) -> AvailabilityResult:
    """Resolve a single playable item, optionally waiting for a specific game version."""
    item_guid = media_item.guid

    # 1. Check if file exists on disk
    game = media_item.media_type == "GAMES"
    if (
        game
        and game_platform is None
        and getattr(permissions, "game_platforms", None) is not None
    ):
        from streamarr.modules.gaming.services.container_profiles import (
            available_platforms,
        )

        # A file for a blocked platform must not mask a playable release for another.
        options = await available_platforms(db, media_item, permissions)
        game_platform = next((p["platform"] for p in options if p["can_launch"]), None)
        if game_platform is None and options:
            game_platform = options[0]["platform"]
    if await local_source(db, item_guid, game_platform=game_platform):
        if game:
            from streamarr.modules.gaming.services.container_profiles import (
                available_platforms,
            )

            platforms = await available_platforms(db, media_item, permissions)
            if not any(
                p["downloaded"]
                and p["can_launch"]
                and (game_platform is None or game_platform == p["platform"])
                for p in platforms
            ):
                return AvailabilityResult(
                    status="setup_required", target_guid=item_guid
                )
        return AvailabilityResult(status="available", target_guid=item_guid)

    # 2. Check if download in progress
    download = await current_download(db, item_guid)
    if game and download and game_platform is not None:
        from streamarr.modules.gaming.services.game_releases import download_platform

        if await download_platform(db, download) != game_platform:
            download = None
    if download:
        return AvailabilityResult(
            status="downloading",
            target_guid=item_guid,
            download_progress=download.progress or 0.0,
            download_status=download.status,
            download_phase=await playback_download_phase(download),
            download_status_detail=download.error_reason,
        )

    from streamarr.modules.acquisition.services.acquisition import instant

    if not await instant(db, media_item):
        return AvailabilityResult(
            status="request",
            target_guid=item_guid,
            is_watched=await _is_watched(db, item_guid, user_guid),
        )

    if media_item.media_type == "SONGS":
        if pending := await _pending_song_status(db, item_guid, user_guid):
            return pending

    # 3. Check for releases with download links
    if game:
        # A catalog platform, a blocked link or a result without transport
        # must not leave the page in an endless "searching" state.
        from streamarr.modules.gaming.services.game_offerings import platform_allowed
        from streamarr.modules.gaming.services.game_releases import game_releases

        targets = {
            slug
            for slug in await game_releases(db, item_guid)
            if platform_allowed(permissions, slug)
        }
        has_releases = False
        has_releases_with_links = (
            game_platform in targets if game_platform else bool(targets)
        )
    else:
        has_releases, has_releases_with_links = await release_flags(db, item_guid)
    if has_releases_with_links:
        # A match alone does not queue a download. Only a play request bridges
        # the gap between the search result and the downloader accepting it.
        if await playback_requested(item_guid):
            return AvailabilityResult(
                status="downloading",
                target_guid=item_guid,
                download_progress=0.0,
                download_status="preparing",
                download_phase="preparing",
            )
        return AvailabilityResult(status="downloadable", target_guid=item_guid)

    # 4. Trigger auto-search if needed (24h cooldown)
    searched = await _maybe_trigger_search(db, media_item, user_guid)

    if has_releases or searched:
        return AvailabilityResult(
            status="searching",
            target_guid=item_guid,
            download_status="searching",
            download_phase="searching",
            is_watched=await _is_watched(db, item_guid, user_guid),
        )

    # 5. Nothing found
    return AvailabilityResult(
        status="unavailable",
        target_guid=item_guid,
        is_watched=await _is_watched(db, item_guid, user_guid),
    )


async def _check_show_availability(
    db: AsyncSession,
    show: MediaItem,
    user_guid: uuid.UUID,
    viewer: Viewer | None = None,
) -> AvailabilityResult:
    """Check availability for a show — finds next unplayed episode across all seasons."""
    try:
        resume = await ShowResumeService(db).get_resume_episode(
            show.guid,
            user_guid=user_guid,
            load_details=False,
            visible=viewer.visible if viewer else None,
        )
    except ShowResumeError:
        return AvailabilityResult(
            status="unavailable",
            is_watched=await _is_watched(db, show.guid, user_guid),
        )
    target, action, progress = resume.episode, resume.action, resume.progress_seconds

    # Check the target episode's availability
    leaf_result = (
        await viewer.lock(db, target) if viewer else None
    ) or await _check_leaf_availability(db, target, user_guid)
    leaf_result.target_action = action
    leaf_result.progress_seconds = progress
    return leaf_result


async def _check_season_availability(
    db: AsyncSession,
    season: MediaItem,
    episodes: list[MediaItem],
    user_guid: uuid.UUID,
    viewer: Viewer | None = None,
) -> AvailabilityResult:
    """Check availability for a season — finds next unplayed episode in this season."""
    if viewer:
        episodes = [episode for episode in episodes if viewer.visible(episode)]
    # Sort by sequence number
    episodes.sort(key=lambda ep: ep.sequence_number or 0)

    target, action, progress = await find_next_episode(db, episodes, user_guid)
    if not target:
        return AvailabilityResult(
            status="unavailable",
            is_watched=await _is_watched(db, season.guid, user_guid),
        )

    leaf_result = (
        await viewer.lock(db, target) if viewer else None
    ) or await _check_leaf_availability(db, target, user_guid)
    leaf_result.target_action = action
    leaf_result.progress_seconds = progress
    return leaf_result


async def _check_collection_availability(
    db: AsyncSession,
    item: MediaItem,
    user_guid: uuid.UUID,
    viewer: Viewer | None = None,
) -> AvailabilityResult:
    """Check availability for artists/albums.

    - Any child with files → available
    - Tracks without a local file can be searched on demand when enabled
    - Otherwise → unavailable
    """
    children = await _get_children(db, item.guid)
    if viewer:
        children = [child for child in children if viewer.visible(child)]
    if not children:
        return AvailabilityResult(
            status="unavailable", is_watched=await _is_watched(db, item.guid, user_guid)
        )

    # Resolve the leaf items (tracks) in ONE query instead of a get_children per
    # child: for an artist the leaves are the albums' tracks, for an album the
    # leaves are the album's own tracks. A child with no children IS a leaf.
    child_guids = [c.guid for c in children]
    grandchildren = list(
        (
            await db.execute(
                select(MediaItem).where(MediaItem.parent_guid.in_(child_guids))
            )
        )
        .scalars()
        .all()
    )
    parents_with_children = {gc.parent_guid for gc in grandchildren}
    if viewer:
        grandchildren = [gc for gc in grandchildren if viewer.visible(gc)]
    leaf_guids = [gc.guid for gc in grandchildren]
    leaf_guids += [c.guid for c in children if c.guid not in parents_with_children]
    if not leaf_guids:
        return AvailabilityResult(
            status="unavailable", is_watched=await _is_watched(db, item.guid, user_guid)
        )

    # Two batched existence checks over all leaves (was O(albums×tracks) N+1).
    has_file = (
        (
            await db.execute(
                select(MediaFile.media_item_guid)
                .where(MediaFile.media_item_guid.in_(leaf_guids))
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if has_file:
        return AvailabilityResult(status="available", target_guid=item.guid)

    from streamarr.modules.acquisition.services.acquisition import instant

    if not await instant(db, item):
        return AvailabilityResult(status="request", target_guid=leaf_guids[0])
    # Album metadata can precede the first indexer search. Listening starts
    # that search for one song, never a speculative grab of every track.
    if any(track.media_type == "SONGS" for track in children + grandchildren):
        return AvailabilityResult(status="downloadable", target_guid=item.guid)
    has_releases = (
        (
            await db.execute(
                select(MediaRelease.media_item_guid)
                .where(MediaRelease.media_item_guid.in_(leaf_guids))
                .where(MediaRelease.blacklisted_reason.is_(None))
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if has_releases:
        return AvailabilityResult(status="downloadable", target_guid=item.guid)

    return AvailabilityResult(
        status="unavailable", is_watched=await _is_watched(db, item.guid, user_guid)
    )


async def _get_children(db: AsyncSession, parent_guid: uuid.UUID) -> list[MediaItem]:
    """Get child media items ordered by sequence number."""
    result = await db.execute(
        select(MediaItem)
        .where(MediaItem.parent_guid == parent_guid)
        .order_by(MediaItem.sequence_number)
    )
    return list(result.scalars().all())


async def _maybe_trigger_search(
    db: AsyncSession,
    media_item: MediaItem,
    user_guid: uuid.UUID,
) -> bool:
    """Trigger release search if not searched in the last 24 hours. Returns True if search was triggered."""
    from streamarr.modules.acquisition.services import search_dispatch

    media_type = media_item.media_type.value

    # Only search for leaf content types
    is_searchable = media_type in ("MOVIES", "SONGS", "GAMES") or is_episode_candidate(
        media_item
    )
    if not is_searchable:
        logger.debug(
            "Skipping search for %s: type=%s parent=%s",
            media_item.title,
            media_type,
            media_item.parent_guid,
        )
        return False

    def recent(last):
        if last is None:
            return False
        return datetime.now(UTC) - (
            last if last.tzinfo else last.replace(tzinfo=UTC)
        ) <= timedelta(hours=24)

    if recent(media_item.last_searched_at):
        return False

    # A phone and a TV can open the same game at once. Check again under
    # the row lock before dispatch so both requests share one indexer search.
    last = await db.scalar(
        select(MediaItem.last_searched_at)
        .where(MediaItem.guid == media_item.guid)
        .with_for_update()
    )
    if recent(last):
        return False
    await search_dispatch.enqueue(media_item.guid, user_guid, media_type)
    media_item.last_searched_at = datetime.now(UTC)
    await db.commit()
    logger.info(
        "Triggered release search for %s (%s)", media_item.title, media_item.guid
    )
    return True


async def _is_watched(
    db: AsyncSession,
    media_item_guid: uuid.UUID,
    user_guid: uuid.UUID,
) -> bool:
    return bool(
        await db.scalar(
            select(MediaRequest.guid)
            .filter_by(user_guid=user_guid, media_item_guid=media_item_guid)
            .where(MediaRequest.status.in_(WATCH_STATES))
            .limit(1)
        )
    )
