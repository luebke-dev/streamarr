import logging
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.downloads.clients.base import PLAY_NOW, PREFETCH
from streamarr.modules.downloads.services.download_control import (
    needs_promotion,
    playback_download_phase,
    prioritize_playback,
)
from streamarr.modules.downloads.services.download_status import note_playback_request
from streamarr.modules.media.models.media import MediaFile
from streamarr.modules.playback.queries import (
    current_download,
    release_flags,
    song_sources_failed,
)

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
    build_stream_info,
    extract_source_info,
    is_direct_playable,
    negotiate_codecs,
    parse_probe_data,
)
from streamarr.modules.playback.services.source_selection import local_source
from streamarr.modules.transcoding.services.transcode_lifecycle import (  # noqa: F401  (re-export)
    _probe_video_with_computing_service,
    _structure_probe_data,
    get_active_transcode_container,
    probe_video_full,
    probe_video_metadata,
    start_transcode_container,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data classes for structured returns
# ---------------------------------------------------------------------------

@dataclass
class PlayAction:
    """Result of resolving what action to take for a play request."""
    status: str  # "ready", "downloading", "searching", "no-release", "error"
    message: str
    # Only when status == "ready"
    file: MediaFile | None = None
    file_path: str | None = None
    probe_data: dict | None = None
    # Download or local file analysis state
    download_progress: float | None = None
    download_status: str | None = None
    download_phase: str | None = None
    download_status_detail: str | None = None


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

async def _local_play_action(file) -> PlayAction:
    probe_data = parse_probe_data(file.probe_data)
    if not probe_data or not any(
        probe_data.get(key) for key in ("video_streams", "audio_streams", "streams")
    ):
        from streamarr.modules.media.tasks import request_playback_probe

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
    from streamarr.modules.downloads.models.downloads import DownloadStatus

    if existing_download.status == DownloadStatus.COMPLETED:
        return PlayAction(
            status="downloading",
            message="Download complete, importing...",
            download_progress=100.0,
            download_status="importing",
            download_phase="importing",
        )
    return PlayAction(
        status="downloading",
        message=f"Download in progress: {existing_download.status}",
        download_progress=existing_download.progress or 0.0,
        download_status=existing_download.status,
        download_phase=await playback_download_phase(existing_download),
        download_status_detail=existing_download.error_reason,
    )


async def _limit_error(db: AsyncSession, user_guid: UUID | None, has_links: bool) -> PlayAction | None:
    if not user_guid:
        return None
    from streamarr.infrastructure.http.rate_limiter import check_and_record
    from streamarr.modules.users.services.permission import PermissionService

    perms = await PermissionService(db).resolve_user_permissions(user_guid)
    if perms is None:
        return None
    if has_links:
        allowed = await check_and_record(
            user_guid, "on_demand_fetch",
            perms.on_demand_fetch_limit,
            perms.on_demand_fetch_period_minutes,
        )
        if not allowed:
            return PlayAction(
                status="error",
                message="On-demand download rate limit reached. Please wait.",
            )
        allowed = await check_and_record(
            user_guid, "indexer_downloads",
            perms.indexer_downloads_limit,
            perms.indexer_downloads_period_minutes,
        )
        if not allowed:
            return PlayAction(
                status="error",
                message="Release download limit reached. Please wait.",
            )

        return None
    allowed = await check_and_record(
        user_guid, "indexer_api_requests",
        perms.indexer_api_requests_limit,
        perms.indexer_api_requests_period_minutes,
    )
    if not allowed:
        return PlayAction(
            status="error",
            message="Indexer search rate limit reached. Please wait.",
        )

    return None


async def _search_missing_game(db: AsyncSession, item, user_guid: UUID) -> PlayAction:
    """An empty result permits a rate-limited search, never an automatic transfer."""
    from streamarr.modules.playback.services.availability import _maybe_trigger_search

    if error := await _limit_error(db, user_guid, False):
        return error
    if await _maybe_trigger_search(db, item, user_guid):
        return PlayAction(status="searching", message="Searching game releases", download_phase="searching")
    return PlayAction(status="unavailable", message="No matching game release")


async def request_game_download(
    db: AsyncSession, item, user_guid: UUID, platform: str | None,
) -> PlayAction:
    """Resolve one explicit game offer. Never dispatch a speculative transfer."""
    from streamarr.modules.acquisition.services.acquisition import instant
    from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
    from streamarr.modules.gaming.services.game_offerings import offered_platforms
    from streamarr.modules.gaming.services.game_releases import (
        download_platform,
        game_releases,
    )

    if platform and platform not in await offered_platforms(db):
        return PlayAction(status="unavailable", message="Unknown game platform")
    if not await instant(db, item):
        return PlayAction(status="request", message="Media request required")

    existing = await current_download(db, item.guid)
    if existing:
        if platform and await download_platform(db, existing) != platform:
            return PlayAction(status="error", message="Another platform is already downloading")
        await prioritize_playback(db, existing)
        return await _download_action(existing)

    targets = await game_releases(db, item.guid)
    if not targets:
        return await _search_missing_game(db, item, user_guid)
    if not platform or platform not in targets:
        return PlayAction(status="unavailable", message="Select an available game platform")
    if error := await _limit_error(db, user_guid, True):
        return error

    # Reserve the actual job using the existing planner. A rejected release
    # or missing downloader must not look like a pending game session.
    result = await AutoDownloadService(db).auto_download(
        str(item.guid), user_guid=str(user_guid), platform=platform, priority=PLAY_NOW,
        search_missing=False,
    )
    if not result:
        return PlayAction(status="unavailable", message="No usable release for this platform")
    return PlayAction(status="downloading", message="Game download queued", download_phase="preparing")


async def resolve_play_action(
    db: AsyncSession,
    media_item,
    media_id: UUID,
    user_guid: UUID | None = None,
    media_source_id: UUID | None = None,
    *,
    local_only: bool = False,
) -> PlayAction:
    """Resolve local playback before initiating any user-requested acquisition."""
    from streamarr.modules.acquisition.services.acquisition import instant
    from streamarr.modules.acquisition.tasks import (
        auto_download_media_item,
        search_media_item_releases,
    )

    file = await local_source(db, media_id, media_source_id, retries=1 if local_only else 3)
    if file:
        from streamarr.modules.media.models.media import MediaType

        if getattr(media_item, "media_type", None) == MediaType.BOOKS:
            return PlayAction(status="ready", message="Ready to read", file=file, file_path=file.file_path)
        return await _local_play_action(file)
    if local_only:
        return PlayAction(status="unavailable", message="No local file available")
    download = await current_download(db, media_id)
    if download:
        if await instant(db, media_item):
            await prioritize_playback(db, download)
        return await _download_action(download)
    if not await instant(db, media_item):
        return PlayAction(status="request", message="Media request required")

    if getattr(media_item, "media_type", None) == "SONGS" and await song_sources_failed(db, media_id):
        return PlayAction(status="error", message="Track unavailable", download_status="failed")

    _, has_links = await release_flags(db, media_id)
    error = await _limit_error(db, user_guid, has_links)
    if error:
        return error
    await note_playback_request(media_id)
    if has_links:
        await auto_download_media_item.kiq(
            str(media_id), None, str(user_guid) if user_guid else None, priority=PLAY_NOW
        )
        return PlayAction(
            status="downloading",
            message="Preparing download...",
            download_progress=0.0,
            download_status="preparing",
            download_phase="preparing",
        )

    await search_media_item_releases.kiq(str(media_id), str(user_guid) if user_guid else None)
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
    from streamarr.modules.media.models.media import MediaItem, MediaType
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
    from streamarr.infrastructure.http.rate_limiter import check_and_record
    from streamarr.modules.acquisition.services.acquisition import instant
    from streamarr.modules.acquisition.tasks import auto_download_media_item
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
            permissions = await PermissionService(db).resolve_user_permissions(user_guid)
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
        if permissions and not await check_and_record(
            permissions.user_id,
            "prefetch",
            permissions.prefetch_limit,
            permissions.prefetch_period_minutes,
        ):
            return

        if existing:
            await prioritize_playback(db, existing, priority=PREFETCH)
            return

        # AutoDownloadService searches on cache miss before choosing a release.
        await auto_download_media_item.kiq(
            str(next_episode.guid), None, str(user_guid) if user_guid else None, priority=PREFETCH
        )
        logger.info("Queued prefetch for next episode %s", next_episode.guid)

    except Exception as e:
        logger.error("Error prefetching next episode: %s", e, exc_info=True)


# ---------------------------------------------------------------------------
# Stream selection (audio/subtitle language matching)
# ---------------------------------------------------------------------------

# ISO 639-1 <-> ISO 639-2 mapping for common languages
# Maps both bibliographic (B) and terminological (T) codes
_ISO_MAP: dict[str, set[str]] = {
    "de": {"ger", "deu"},
    "en": {"eng"},
    "fr": {"fre", "fra"},
    "es": {"spa"},
    "it": {"ita"},
    "ja": {"jpn"},
    "ko": {"kor"},
    "zh": {"zho", "chi"},
    "pt": {"por"},
    "ru": {"rus"},
    "pl": {"pol"},
    "nl": {"nld", "dut"},
    "sv": {"swe"},
    "no": {"nor", "nob", "nno"},
    "da": {"dan"},
    "fi": {"fin"},
    "cs": {"ces", "cze"},
    "hu": {"hun"},
    "tr": {"tur"},
    "ar": {"ara"},
    "hi": {"hin"},
    "th": {"tha"},
    "uk": {"ukr"},
    "el": {"ell", "gre"},
    "he": {"heb"},
    "ro": {"ron", "rum"},
}


def _match_language(stream_lang: str, preferred: str) -> bool:
    """Match a stream language tag against a user preference.

    Handles the mismatch between ISO 639-1 codes stored in user preferences
    (e.g. 'de', 'en', 'ja') and ISO 639-2 codes used by ffprobe/MKV files
    (e.g. 'ger'/'deu', 'eng', 'jpn').
    """
    if not stream_lang or not preferred:
        return False

    stream_lang = stream_lang.lower()
    preferred = preferred.lower()

    # Direct match or prefix match (e.g. 'de' matches 'deu', 'en' matches 'eng')
    if stream_lang.startswith(preferred) or preferred.startswith(stream_lang):
        return True

    return (
        stream_lang in _ISO_MAP.get(preferred, ())
        or preferred in _ISO_MAP.get(stream_lang, ())
    )


def _audio_index(streams, preferences) -> int:
    if not preferences:
        return 0
    for language in preferences:
        for index, stream in enumerate(streams):
            if _match_language(stream.get("language", ""), language):
                return index
    return next((i for i, stream in enumerate(streams) if stream.get("default")), 0)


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
        "audio_stream": _audio_index(data.get("audio_streams") or [], preferred_audio_languages),
        "subtitle_stream": _subtitle_index(
            data.get("subtitle_streams") or [], preferred_subtitle_language
        ),
    }
