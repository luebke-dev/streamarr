import logging
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.modules.downloads.clients.base import PLAY_NOW, PREFETCH
from streamarr.modules.downloads.services.download_control import (
    needs_promotion,
    playback_download_state,
    prioritize_playback,
)
from streamarr.modules.media.models.media import MediaFile, MediaType
from streamarr.modules.playback.queries import (
    current_download,
    release_flags,
    song_sources_failed,
)
from streamarr.modules.playback.schemas.play_token import VideoQualityWarning

# ---------------------------------------------------------------------------
# Backwards-compatible re-exports.
#
# The codec/container *decision* logic now lives canonically in
# ``streamarr.modules.playback.services.decision`` and the transcode/probe *lifecycle*
# helpers in ``streamarr.modules.transcoding.services.transcode_lifecycle``. They are re-exported here
# so existing importers of ``streamarr.modules.playback.services.play`` keep working unchanged.
# ---------------------------------------------------------------------------
from streamarr.modules.playback.services.decision import (  # noqa: F401  (re-export)
    LOSSLESS_AUDIO_CODECS,
    LOSSY_AUDIO_BITRATE_CAP,
    LOSSY_FALLBACK_CODEC,
    QUALITY_TO_RESOLUTION,
    RESOLUTION_ORDER,
    AudioQualityRestrictionResult,
    CodecNegotiationResult,
    QualityRestrictionResult,
    TranscodingDisallowedError,
    apply_audio_quality_restrictions,
    apply_quality_restrictions,
    audio_streams,
    build_stream_info,
    default_audio_index,
    extract_source_info,
    is_direct_playable,
    negotiate_codecs,
    parse_probe_data,
)
from streamarr.modules.playback.services.source_selection import (
    local_source,
    quality_warning,
)
from streamarr.modules.transcoding.services.transcode_lifecycle import (  # noqa: F401  (re-export)
    _probe_video_with_computing_service,
    _structure_probe_data,
    get_active_transcode_container,
    probe_video_full,
    probe_video_metadata,
    start_transcode_container,
)
from streamarr.shared.media_languages import match_language as _match_language

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data classes for structured returns
# ---------------------------------------------------------------------------


@dataclass
class PlayAction:
    """Result of resolving what action to take for a play request."""

    status: str
    message: str
    # Only when status == "ready"
    file: MediaFile | None = None
    file_path: str | None = None
    probe_data: dict | None = None
    # Download or local file analysis state
    download_progress: float | None = None
    download_speed_bps: int | None = None
    download_status: str | None = None
    download_phase: str | None = None
    download_status_detail: str | None = None
    quality_warning: VideoQualityWarning | None = None


# ---------------------------------------------------------------------------
# Concurrent transcode capacity check
# ---------------------------------------------------------------------------


async def check_transcode_capacity(db: AsyncSession) -> bool:
    """Check if the server has capacity for another transcode session.

    The active count comes from Redis, where a session stays ``is_active``
    until something clears it. That bookkeeping lags reality in two ways that
    both end in the same place: a session whose container died is only marked
    failed by a monitor that cannot always tell, and a play request the client
    abandoned mid-start leaves a session behind with no container at all. With
    ``max_concurrent_transcodes`` reached on paper, *every* play request was
    refused with 503 until the six-hourly sweep ran.

    So before refusing, sweep the stale sessions once and count again. Only the
    rejection path pays for the container listing, so a server under its limit
    is unaffected.

    Args:
        db: Database session

    Returns:
        True if capacity is available, False if the limit has been reached.
    """
    from streamarr.modules.settings.services.sections import SettingsSections
    from streamarr.modules.transcoding.services.transcoding_session import (
        get_transcoding_session_service,
    )

    settings_service = SettingsSections(db)
    transcoding_settings = await settings_service.get_transcoding_settings()
    max_concurrent = transcoding_settings.get("max_concurrent_transcodes", 0)

    if max_concurrent <= 0:
        return True

    session_service = get_transcoding_session_service()
    active_sessions = await session_service.get_all_sessions(active_only=True)
    if len(active_sessions) < max_concurrent:
        return True

    logger.warning(
        "Transcode capacity reached (%d/%d active sessions), sweeping stale sessions",
        len(active_sessions),
        max_concurrent,
    )
    try:
        await session_service.cleanup_stale_sessions()
    except Exception as exc:
        # A failed sweep must not turn into a hard error: the count below then
        # simply still includes whatever the sweep would have removed.
        logger.warning("Stale transcode session sweep failed: %s", exc)
        return False

    active_sessions = await session_service.get_all_sessions(active_only=True)
    return len(active_sessions) < max_concurrent


# ---------------------------------------------------------------------------
# Play action resolution (extracted from api/v1/play.py)
# ---------------------------------------------------------------------------


async def _local_play_action(
    file, *, media_type: MediaType | None = None
) -> PlayAction:
    if media_type == MediaType.BOOKS:
        return PlayAction(
            status="ready", message="Ready to read", file=file, file_path=file.file_path
        )
    probe_data = parse_probe_data(file.probe_data)
    if not probe_data or not any(
        probe_data.get(key) for key in ("video_streams", "audio_streams", "streams")
    ):
        from streamarr.modules.media.services.probing import request_playback_probe

        try:
            pending = await request_playback_probe(str(file.guid))
        except Exception as e:
            logger.warning("Failed to queue re-probe for %s: %s", file.guid, e)
            pending = False
        if not pending:
            return PlayAction(
                status="error",
                message="Could not read the local media file. Check the file and server permissions.",
                download_phase="probe_failed",
            )
        # Older clients already poll the downloading state. The phase tells
        # current players to show file analysis without a download percentage.
        return PlayAction(
            status="downloading",
            message="Probe pending",
            download_status="probing",
            download_phase="probing",
        )
    return PlayAction(
        status="ready",
        message="File found, ready to stream",
        file=file,
        file_path=file.file_path,
        probe_data=probe_data,
    )


async def _download_action(existing_download) -> PlayAction:
    return PlayAction(
        status="downloading",
        message=f"Download in progress: {existing_download.status}",
        **await playback_download_state(existing_download),
    )


async def download_limit_error(
    db: AsyncSession, user_guid: UUID | None, has_links: bool
) -> PlayAction | None:
    if not user_guid:
        return None
    from streamarr.infrastructure.http.rate_limiter import check_permission_limit
    from streamarr.modules.users.services.permission import PermissionService

    perms = await PermissionService(db).resolve_user_permissions(user_guid)
    if perms is None:
        return None
    if has_links:
        allowed = await check_permission_limit(user_guid, "on_demand_fetch", perms)
        if not allowed:
            return PlayAction(
                status="error",
                message="On-demand download rate limit reached. Please wait.",
            )
        allowed = await check_permission_limit(user_guid, "indexer_downloads", perms)
        if not allowed:
            return PlayAction(
                status="error",
                message="Release download limit reached. Please wait.",
            )

        return None
    allowed = await check_permission_limit(user_guid, "indexer_api_requests", perms)
    if not allowed:
        return PlayAction(
            status="error",
            message="Indexer search rate limit reached. Please wait.",
        )

    return None


async def _search_missing_game(db: AsyncSession, item, user_guid: UUID) -> PlayAction:
    """An empty result permits a rate-limited search, never an automatic transfer."""
    from streamarr.modules.playback.services.availability import _maybe_trigger_search

    if error := await download_limit_error(db, user_guid, False):
        return error
    if await _maybe_trigger_search(db, item, user_guid):
        return PlayAction(
            status="searching",
            message="Searching game releases",
            download_phase="searching",
        )
    return PlayAction(status="unavailable", message="No matching game release")


async def request_game_download(
    db: AsyncSession,
    item,
    user_guid: UUID,
    platform: str | None,
    *,
    permissions=None,
) -> PlayAction:
    """Resolve one explicit game offer. Never dispatch a speculative transfer."""
    from streamarr.modules.acquisition.services.policy import instant
    from streamarr.modules.gaming.services.game_offerings import offered_platforms
    from streamarr.modules.gaming.services.game_releases import (
        download_platform,
        game_releases,
    )

    allowed = await offered_platforms(db, permissions)
    if not allowed or (platform and platform not in allowed):
        return PlayAction(status="unavailable", message="Unknown game platform")
    if not await instant(db, item):
        return PlayAction(status="request", message="Media request required")

    existing = await current_download(db, item.guid)
    if existing:
        target = await download_platform(db, existing)
        if (platform and target != platform) or (
            getattr(permissions, "game_platforms", None) is not None
            and target not in allowed
        ):
            return PlayAction(
                status="error", message="Another platform is already downloading"
            )
        await prioritize_playback(db, existing)
        return await _download_action(existing)

    targets = await game_releases(db, item.guid)
    if not targets:
        return await _search_missing_game(db, item, user_guid)
    if not platform or platform not in targets:
        return PlayAction(
            status="unavailable", message="Select an available game platform"
        )
    return await _claim_for_playback(db, item.guid, user_guid, platform=platform)


def _confirm_quality(warning: VideoQualityWarning) -> PlayAction:
    return PlayAction(
        status="confirm_quality", message="Low quality video", quality_warning=warning
    )


async def _claim_for_playback(
    db: AsyncSession,
    media_id: UUID,
    user_guid: UUID | None,
    *,
    platform: str | None = None,
    confirmed_quality: UUID | None = None,
) -> PlayAction:
    """Only show progress after the planner has reserved a real download.

    Rank the stored offers locally. External searches and the transfer itself
    stay in the worker. Acquisition still checks limits after a search.
    """
    from streamarr.modules.acquisition.services.auto_download import AutoDownloadService

    service = AutoDownloadService(db)
    user = str(user_guid) if user_guid else None
    plan = await service.plan_download(
        str(media_id), user_guid=user, platform=platform, priority=PLAY_NOW
    )
    if plan:
        if warning := await quality_warning(
            db, plan.item.media_type, plan.release, confirmed_quality
        ):
            return _confirm_quality(warning)
        if error := await download_limit_error(db, user_guid, True):
            return error
        claimed = await service.queue_plan(plan, user, priority=PLAY_NOW)
        if claimed:
            return PlayAction(
                status="downloading",
                message="Download queued",
                download_progress=0.0,
                download_status="pending",
                download_phase="queued",
            )

    # Another player may have claimed this item after our first lookup.
    existing = await current_download(db, media_id)
    if existing is not None:
        if platform:
            from streamarr.modules.gaming.services.game_releases import (
                download_platform,
            )

            if await download_platform(db, existing) != platform:
                return PlayAction(
                    status="error", message="Another platform is already downloading"
                )
        return await _download_action(existing)
    return PlayAction(
        status="unavailable" if platform else "no-release",
        message="No suitable release for this title",
        download_status="failed",
        download_phase="no_matching_release",
    )


async def resolve_play_action(
    db: AsyncSession,
    media_item,
    media_id: UUID,
    user_guid: UUID | None = None,
    media_source_id: UUID | None = None,
    *,
    intent: Literal["play", "local_only", "download"] = "play",
    confirmed_quality: UUID | None = None,
) -> PlayAction:
    """Share local, search and download decisions for playback and explicit grabs."""
    from streamarr.modules.acquisition.services.policy import instant

    if intent == "download" and not await instant(db, media_item):
        return PlayAction(status="request", message="Media request required")
    file = await local_source(
        db, media_id, media_source_id, retries=1 if intent == "local_only" else 3
    )
    if file:
        media_type = getattr(media_item, "media_type", None)
        if warning := await quality_warning(db, media_type, file, confirmed_quality):
            return _confirm_quality(warning)
        return await _local_play_action(file, media_type=media_type)
    if intent == "local_only":
        return PlayAction(status="unavailable", message="No local file available")
    allowed = intent == "download" or await instant(db, media_item)
    download = await current_download(db, media_id)
    if download:
        if allowed:
            await prioritize_playback(db, download)
        return await _download_action(download)
    if not allowed:
        return PlayAction(status="request", message="Media request required")

    return await _start_on_demand(
        db, media_item, media_id, user_guid, confirmed_quality
    )


async def _start_on_demand(
    db: AsyncSession,
    media_item,
    media_id: UUID,
    user_guid: UUID | None,
    confirmed_quality: UUID | None,
) -> PlayAction:
    """Choose a new download or a search once policy and existing jobs are resolved."""
    from streamarr.modules.acquisition.services import search_dispatch

    media_type = getattr(media_item, "media_type", None)
    if media_type == MediaType.SONGS and await song_sources_failed(db, media_id):
        return PlayAction(
            status="error", message="Track unavailable", download_status="failed"
        )

    _, has_links = await release_flags(db, media_id)
    if has_links:
        from streamarr.modules.downloads.queries import youtube_unsearched

        if media_type != MediaType.SONGS or not await youtube_unsearched(db, media_id):
            return await _claim_for_playback(
                db, media_id, user_guid, confirmed_quality=confirmed_quality
            )

    if error := await download_limit_error(db, user_guid, False):
        return error
    await search_dispatch.enqueue(media_id, user_guid)
    return PlayAction(
        status="searching",
        message=f"Searching releases for {media_item.title}...",
        download_status="searching",
        download_phase="searching",
    )


# ---------------------------------------------------------------------------
# Prefetch next episode (extracted from api/v1/play.py)
# ---------------------------------------------------------------------------


async def _prefetch_target(db: AsyncSession, current_episode_id: UUID):
    from streamarr.modules.media.models.media import MediaItem
    from streamarr.modules.media.services.media import MediaService
    from streamarr.modules.media.services.media_hierarchy import (
        is_episode_candidate,
        season_type,
    )
    from streamarr.modules.settings.services.sections import SettingsSections

    unified_service = MediaService(db)

    current_episode = await unified_service.get_by_id(current_episode_id)
    if not current_episode or not is_episode_candidate(current_episode):
        return None

    if not current_episode.parent_guid:
        return None

    season = await unified_service.get_by_id(current_episode.parent_guid)
    if (
        not season
        or not season.parent_guid
        or season.media_type not in (MediaType.SHOWS, season_type())
    ):
        return None

    # Check if prefetch downloads are enabled
    settings_service = SettingsSections(db)
    show_settings = await settings_service.get_library_settings("shows")
    if not show_settings.get("enable_prefetch_downloads", False):
        logger.info("Prefetch downloads disabled for shows, skipping")
        return None

    if current_episode.sequence_number is None or season.sequence_number is None:
        return None
    sibling = await unified_service.get_next_sibling(current_episode.guid)
    if not sibling:
        return None
    next_episode = await db.get(MediaItem, UUID(sibling["guid"]))
    if not next_episode or not is_episode_candidate(next_episode):
        return None
    return next_episode


async def prefetch_next_episode(
    db: AsyncSession,
    current_episode_id: UUID,
    user_guid: UUID | None = None,
) -> None:
    """Find and prefetch the next episode for automatic download.

    1. Uses the player’s episode navigation, including season boundaries
    2. Checks if prefetch downloads are enabled
    3. Checks if the episode already has a file or download in progress
    4. Triggers search and download for the next episode
    """
    from streamarr.infrastructure.http.rate_limiter import check_permission_limit
    from streamarr.modules.acquisition.services.policy import instant
    from streamarr.modules.media.services.media_access import can_read_media
    from streamarr.modules.users.models.user import User
    from streamarr.modules.users.services.permission import PermissionService

    try:
        next_episode = await _prefetch_target(db, current_episode_id)
        if next_episode is None:
            return
        permissions = None
        if user_guid:
            user = await db.get(User, user_guid)
            permissions = await PermissionService(db).resolve_user_permissions(
                user_guid
            )
            if not user or not can_read_media(user, permissions, next_episode):
                return

        if not await instant(db, next_episode):
            return
        # Check if next episode already has a file
        if await local_source(db, next_episode.guid):
            logger.info("Next episode already has a file, skipping prefetch")
            return

        existing = await current_download(db, next_episode.guid)
        if existing and not needs_promotion(existing, PREFETCH):
            return
        if permissions and not await check_permission_limit(
            permissions.user_id, "prefetch", permissions
        ):
            return

        if existing:
            await prioritize_playback(db, existing, priority=PREFETCH)
            return

        # AutoDownloadService searches on cache miss before choosing a release.
        await worker_task("auto_download_media_item").kiq(
            str(next_episode.guid),
            None,
            str(user_guid) if user_guid else None,
            priority=PREFETCH,
        )
        logger.info("Queued prefetch for next episode %s", next_episode.guid)

    except Exception as e:
        logger.error("Error prefetching next episode: %s", e, exc_info=True)


# ---------------------------------------------------------------------------
# Stream selection (audio/subtitle language matching)
# ---------------------------------------------------------------------------


def audio_language(stream: dict) -> str:
    return stream.get("language") or (stream.get("tags") or {}).get("language") or ""


def _audio_index(streams, preferences) -> int:
    if not preferences:
        return 0
    for language in preferences:
        for index, stream in enumerate(streams):
            if _match_language(audio_language(stream), language):
                return index
    return default_audio_index(streams)


def _subtitle_index(streams, language) -> int | None:
    if not language:
        return None
    forced = None
    for index, stream in enumerate(streams):
        if not _match_language(stream.get("language", ""), language):
            continue
        if not stream.get("forced"):
            return index
        if forced is None:
            forced = index
    return forced


def select_streams_for_user(
    probe_data: dict,
    preferred_audio_languages: list[str] | None = None,
    preferred_subtitle_language: str | None = None,
) -> dict:
    """
    Select the best audio and subtitle streams based on user language preferences.

    Args:
        probe_data: The probe_data dict from probe_video_full()
        preferred_audio_languages: Ordered list of preferred audio languages (e.g., ['de', 'en', 'ja']).
                                   The first matching language wins.
        preferred_subtitle_language: User's preferred subtitle language (None = disabled)

    Returns:
        Dict with selected stream indices: {audio_stream: int, subtitle_stream: int | None}
    """
    # FFmpeg's -map uses indices relative to the stream type.
    data = probe_data or {}
    return {
        "audio_stream": _audio_index(audio_streams(data), preferred_audio_languages),
        "subtitle_stream": _subtitle_index(
            data.get("subtitle_streams") or [], preferred_subtitle_language
        ),
    }
