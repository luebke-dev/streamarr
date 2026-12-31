"""Playback session orchestration shared by play endpoints."""

from __future__ import annotations

import asyncio
import logging
import uuid as uuid_module
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import select

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.cache.redis_client import get_redis as _get_redis
from streamarr.infrastructure.http.rate_limiter import check_permission_limit
from streamarr.modules.computing.services.runners import (
    Unavailable as RunnerUnavailable,
)
from streamarr.modules.devices.models.device import Device
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.media.services.media_access import (
    get_playable_media_item,
    require_game_stream_access,
)
from streamarr.modules.media.services.media_hierarchy import is_episode_candidate
from streamarr.modules.music.services.tracks import replay_gain, track_tags
from streamarr.modules.playback.schemas.media_marker import PlayerMarker
from streamarr.modules.playback.schemas.play_token import PlayTokenCreate, PlayTokenRead
from streamarr.modules.playback.services.decision import (
    CodecNegotiationResult,
    PlaybackClientContext,
    PlaybackDecisionError,
    PlaybackDecisionService,
    PlaybackSourceDecision,
    capped_video_bitrate,
    direct_file_eligible,
    parse_probe_data,
)
from streamarr.modules.playback.services.media_marker import MediaMarkerService
from streamarr.modules.playback.services.play import (
    apply_audio_quality_restrictions,
    apply_quality_restrictions,
    build_stream_info,
    check_transcode_capacity,
    extract_source_info,
    prefetch_next_episode,
    request_game_download,
    resolve_play_action,
    select_streams_for_user,
    start_transcode_container,
)
from streamarr.modules.playback.services.tokens import get_play_token_service
from streamarr.modules.playback.services.video_preparation import video_jobs
from streamarr.modules.settings.services.sections import SettingsSections
from streamarr.modules.transcoding.formats import (
    RESOLUTION_HEIGHTS,
    TranscodingDisallowedError,
    capped_resolution,
    output_dimensions,
    validate_codecs,
)
from streamarr.modules.transcoding.services.transcoding_session import (
    get_transcoding_session_service,
)
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)

_TRANSCODE_LOCK_TTL_SECONDS = 10
_MIN_TRANSCODE_TAIL_SECONDS = 10.0
_background_tasks: set[asyncio.Task] = set()

# Codecs an MPEG-TS segment may carry *and* every supported browser can decode
# from it. HEVC belongs here because the command builder tags it ``hvc1``, which
# is what makes HEVC-in-HLS play at all; AV1 and VP9 have no such tag.
_HLS_TS_VIDEO_CODECS = {"h264", "avc", "avc1", "hevc", "h265", "hvc1"}
# AC-3/E-AC-3 demux fine from MPEG-TS but no Chrome MSE profile decodes them, so
# a copy would leave the picture without sound.
_HLS_TS_AUDIO_CODECS = {"aac", "mp3"}


@dataclass(frozen=True)
class PlayMediaRequest:
    video_codec: str
    audio_codec: str
    video_bitrate: str | None
    audio_bitrate: str | None
    start_position: float | None
    resolution: str | None
    supported_video_codecs: str | None
    supported_audio_codecs: str | None
    supported_containers: str | None
    client_max_resolution: str | None
    client_max_bitrate: int | None
    device_guid: UUID | None
    profile_id: str | None
    media_source_id: UUID | None
    audio_track: int | None
    requested_subtitle_stream_index: int | None
    direct_file_seek: bool = False
    local_only: bool = False
    game_platform: str | None = None
    confirmed_quality: UUID | None = None


@dataclass(frozen=True)
class SeekMediaRequest:
    position: float
    old_session_id: str | None
    video_codec: str
    audio_codec: str
    video_bitrate: str | None
    audio_bitrate: str | None
    resolution: str | None
    audio_track: int | None
    requested_subtitle_stream_index: int | None
    device_guid: UUID | None
    profile_id: str | None
    media_source_id: UUID | None
    client_max_resolution: str | None = None


@dataclass(frozen=True)
class PlaybackContext:
    transcoding_settings: dict
    client_context: PlaybackClientContext
    device: Device | None
    profile_id: str | None
    video_bitrate: str | None
    audio_bitrate: str | None


@dataclass(frozen=True)
class StreamSelection:
    audio_stream_index: int | None
    subtitle_stream_index: int | None
    burn_subtitles: bool


@dataclass(frozen=True)
class StreamSessionRequest:
    current_user: User
    permissions: object
    media_item: MediaItem
    media_id: UUID
    content_type: str
    file: MediaFile
    decision: PlaybackSourceDecision
    video_codec: str
    audio_codec: str
    video_bitrate: str | None
    audio_bitrate: str | None
    needs_transcode: bool
    start_position: float | None
    client_context: PlaybackClientContext
    profile_id: str | None
    device: Device | None
    audio_track: int | None
    requested_subtitle_stream_index: int | None


async def _acquire_transcode_lock(user_guid: str, media_id: str) -> bool:
    lock_key = f"streamarr:transcode_lock:{user_guid}:{media_id}"
    try:
        redis = await _get_redis()
        acquired = await redis.set(
            lock_key, "1", nx=True, ex=_TRANSCODE_LOCK_TTL_SECONDS
        )
        return bool(acquired)
    except RedisError as exc:
        logger.warning("Transcode lock acquire failed (allowing anyway): %s", exc)
        return True


async def _release_transcode_lock(user_guid: str, media_id: str) -> None:
    lock_key = f"streamarr:transcode_lock:{user_guid}:{media_id}"
    try:
        redis = await _get_redis()
        await redis.delete(lock_key)
    except RedisError as exc:
        logger.debug("Transcode lock release failed: %s", exc)


async def _prefetch_next_episode(
    current_episode_id: UUID,
    user_guid: UUID | None = None,
) -> None:
    async with sessionmanager.session() as db:
        await prefetch_next_episode(db, current_episode_id, user_guid=user_guid)


def _supervise_background_task(
    coro,
    *,
    name: str,
    user_guid: str | None = None,
) -> asyncio.Task:
    async def _runner():
        try:
            await coro
        except Exception:
            logger.exception("Background task %s failed (user=%s)", name, user_guid)

    task = asyncio.create_task(_runner(), name=name)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


def content_type_for_media_type(media_type: MediaType) -> str:
    return {
        MediaType.MOVIES: "movie",
        MediaType.SHOWS: "episode",
        MediaType.EPISODES: "episode",
        MediaType.SONGS: "music",
        MediaType.BOOKS: "book",
        MediaType.GAMES: "game",
    }.get(media_type, "media")


def _play_action_payload(action) -> dict:
    result = {"status": action.status, "message": action.message}
    for name in (
        "download_progress",
        "download_status",
        "download_speed_bps",
        "download_phase",
        "download_status_detail",
        "quality_warning",
    ):
        value = getattr(action, name)
        if value is not None:
            result[name] = value
    return result


def _effective_transcode_bitrates(
    transcoding_settings: dict,
    video_bitrate: str | None,
    audio_bitrate: str | None,
) -> tuple[str | None, str | None]:
    if not video_bitrate:
        video_bitrate = (
            transcoding_settings.get("default_video_bitrate") or video_bitrate
        )
    if not audio_bitrate or audio_bitrate == "128k":
        audio_bitrate = (
            transcoding_settings.get("default_audio_bitrate") or audio_bitrate
        )
    return video_bitrate, audio_bitrate


def _normalize_transcode_start_position(
    file: MediaFile,
    requested_position: float | None,
) -> float | None:
    if requested_position is None:
        return None

    try:
        start_position = float(requested_position)
    except (TypeError, ValueError):
        return 0

    if start_position <= 0:
        return 0

    duration = float(file.duration or 0)
    if duration <= 0:
        return start_position

    if start_position >= duration:
        logger.info(
            "Resetting transcode start %.3fs to 0 because it is beyond media duration %.3fs",
            start_position,
            duration,
        )
        return 0

    max_start = max(0.0, duration - _MIN_TRANSCODE_TAIL_SECONDS)
    if start_position > max_start:
        logger.info(
            "Clamping transcode start %.3fs to %.3fs for media duration %.3fs",
            start_position,
            max_start,
            duration,
        )
        return max_start

    return start_position


def _require_codecs(decision: PlaybackSourceDecision) -> CodecNegotiationResult:
    if decision.codec_result is None:
        raise HTTPException(status_code=422, detail="No supported playback method")
    return decision.codec_result


def _enforce_hls_ts_compatibility(decision: PlaybackSourceDecision) -> None:
    """Check the actual MPEG-TS output, including encodes selected for scaling.

    A client may decode AV1 in a file while seeing only private data in TS.
    Direct files bypass this check.
    """
    if decision.can_direct_file_play or decision.codec_result is None:
        return

    source_video = str(decision.source_info.get("video_codec") or "").lower()
    source_audio = str(decision.source_info.get("audio_codec") or "").lower()
    changed = False

    video = decision.codec_result.video_codec
    audio = decision.codec_result.audio_codec
    output_video = source_video if video == "copy" else video
    output_audio = source_audio if audio == "copy" else audio
    if output_video is not None and output_video not in _HLS_TS_VIDEO_CODECS:
        decision.codec_result.video_codec = "h264"
        decision.effective_video_codec = "h264"
        decision.transcode_reasons.append(
            f"Video: {output_video or 'unknown'} -> h264 for HLS MPEG-TS"
        )
        changed = True

    if output_audio is not None and output_audio not in _HLS_TS_AUDIO_CODECS:
        decision.codec_result.audio_codec = "aac"
        decision.effective_audio_codec = "aac"
        decision.transcode_reasons.append(
            f"Audio: {output_audio or 'unknown'} -> aac for HLS MPEG-TS"
        )
        changed = True

    if changed:
        decision.needs_transcode = True
        decision.can_direct_stream = False
        decision.can_transcode = True
        decision.playback_method = "transcode"


async def _enforce_playback_rate_limit(current_user, permissions) -> None:
    if permissions is None:
        return
    allowed = await check_permission_limit(current_user.guid, "playback", permissions)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Playback rate limit reached. Please wait.",
        )


def _video_hdr_info(probe: dict | None) -> tuple[bool, int | None]:
    """Inspect the primary stream FFmpeg maps, including its Dolby Vision record."""
    if not probe:
        return False, None
    videos = probe.get("video_streams") or [
        stream
        for stream in probe.get("streams") or []
        if isinstance(stream, dict) and stream.get("codec_type") == "video"
    ]
    video = videos[0] if videos else probe
    if not isinstance(video, dict):
        return False, None
    profile = None
    for record in (video, *(video.get("side_data_list") or [])):
        if not isinstance(record, dict):
            continue
        value = str(record.get("dv_profile"))
        if (
            value.isascii()
            and value.isdigit()
            and len(value) <= 3
            and int(value) <= 127
        ):
            profile = int(value)
            break
    # Profile 5 has no HDR10-compatible base layer and may lack all colour
    # tags. Other profiles can have an SDR-compatible base layer.
    hdr = profile == 5 or video.get("color_transfer") in ("smpte2084", "arib-std-b67")
    return hdr, profile


def _is_hdr_video(probe: dict | None) -> bool:
    return _video_hdr_info(probe)[0]


def schedule_video_preparation(
    item: MediaItem,
    markers: list[PlayerMarker],
    *,
    source: MediaFile | None = None,
    session_id: str | None = None,
    user_guid: UUID | None = None,
) -> None:
    jobs = video_jobs(item, markers, source=source, session_id=session_id)
    for name, job in jobs.items():
        _supervise_background_task(
            job, name=name, user_guid=str(user_guid) if user_guid else None
        )


def _select_playback_streams(
    *,
    probe_data: dict | None,
    current_user,
    audio_track: int | None,
    requested_subtitle_stream_index: int | None,
) -> StreamSelection:
    audio_stream_index = None
    subtitle_stream_index = requested_subtitle_stream_index
    burn_subtitles = requested_subtitle_stream_index is not None

    if audio_track is not None:
        audio_stream_index = audio_track
        preferred_audio_languages = None
    else:
        preferred_audio_languages = current_user.audio_languages

    if probe_data:
        try:
            streams = select_streams_for_user(
                probe_data,
                preferred_audio_languages=preferred_audio_languages,
                preferred_subtitle_language=current_user.subtitle_language,
            )
            if audio_track is None:
                audio_stream_index = streams.get("audio_stream")
            if requested_subtitle_stream_index is None:
                subtitle_stream_index = streams.get("subtitle_stream")
            burn_subtitles = subtitle_stream_index is not None
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("Failed to parse probe data for stream selection: %s", exc)

    return StreamSelection(
        audio_stream_index=audio_stream_index,
        subtitle_stream_index=subtitle_stream_index,
        burn_subtitles=burn_subtitles,
    )


async def _enforce_concurrent_stream_limit(current_user, permissions) -> None:
    max_streams = permissions.max_concurrent_streams if permissions else 0
    if max_streams <= 0:
        return

    try:
        session_service = get_transcoding_session_service()
        user_sessions = await session_service.get_user_sessions(str(current_user.guid))
        active_user_streams = len(
            [session for session in user_sessions if session.is_active]
        )
        if max_streams > 0 and active_user_streams >= max_streams:
            logger.warning(
                "User %s exceeded concurrent stream limit (%d/%d)",
                current_user.guid,
                active_user_streams,
                max_streams,
            )
            raise HTTPException(
                status_code=429,
                detail=f"Maximum concurrent streams reached ({max_streams}). Stop another stream first.",
            )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Could not check concurrent streams: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Could not verify concurrent stream limit. Please try again.",
        ) from exc


class PlaybackSessionService:
    def __init__(self, db, capability_resolver) -> None:
        self.db = db
        self.capability_resolver = capability_resolver

    async def play_media(
        self,
        *,
        media_id: UUID,
        current_user,
        permissions,
        request: PlayMediaRequest,
    ) -> dict:
        media_item = await get_playable_media_item(
            self.db, media_id, current_user, permissions
        )
        content_type = content_type_for_media_type(media_item.media_type)
        await self._ensure_media_source_exists(media_id, request.media_source_id)
        if media_item.media_type == MediaType.GAMES:
            require_game_stream_access(permissions)
            if request.local_only or request.media_source_id:
                raise HTTPException(422, "Launch installed games through Coordinator")
            return _play_action_payload(
                await request_game_download(
                    self.db,
                    media_item,
                    current_user.guid,
                    request.game_platform,
                    permissions=permissions,
                )
            )

        action = await resolve_play_action(
            self.db,
            media_item,
            media_id,
            user_guid=current_user.guid,
            media_source_id=request.media_source_id,
            intent="local_only" if request.local_only else "play",
            confirmed_quality=request.confirmed_quality,
        )
        if action.status != "ready":
            return _play_action_payload(action)

        file = action.file
        if file is None:
            raise HTTPException(status_code=404, detail="Playback file unavailable")
        if media_item.media_type == MediaType.BOOKS:
            from streamarr.modules.libraries.types.book_formats import (
                book_file_order,
                is_audiobook_file,
            )

            if is_audiobook_file(file.file_path):
                response = await self._direct_audio_response(
                    current_user, content_type, media_id, file
                )
                sources = await self.db.scalars(
                    select(MediaFile).filter_by(media_item_guid=media_id)
                )
                tracks = [
                    {"id": str(source.guid), "title": Path(source.file_path).stem}
                    for source in sources
                    if is_audiobook_file(source.file_path)
                ]
                response["book_tracks"] = sorted(
                    tracks, key=lambda track: book_file_order(track["title"])
                )
                response["book_title"] = media_item.title
                return response
            return await self._direct_book_response(
                current_user, content_type, media_id, file
            )
        if media_item.media_type == MediaType.SONGS:
            return await self._direct_audio_response(
                current_user, content_type, media_id, file
            )

        result = await self._stream_playback_response(
            media_item=media_item,
            media_id=media_id,
            current_user=current_user,
            permissions=permissions,
            content_type=content_type,
            file=file,
            request=request,
        )

        if result.get("status") == "ready":
            self._start_playback_background_tasks(
                media_item,
                file,
                current_user.guid,
                result,
                local_only=request.local_only,
            )
        return result

    async def _stream_playback_response(
        self,
        *,
        media_item,
        media_id: UUID,
        current_user,
        permissions,
        content_type: str,
        file: MediaFile,
        request: PlayMediaRequest,
    ) -> dict:
        request = replace(
            request,
            start_position=_normalize_transcode_start_position(
                file,
                request.start_position,
            ),
        )
        context = await self._playback_context(current_user, request)
        decision = self._playback_decision(
            media_item=media_item,
            file=file,
            permissions=permissions,
            request=request,
            context=context,
        )
        _enforce_hls_ts_compatibility(decision)
        needs_transcode = await self._effective_transcode_requirement(
            media_id=media_id, decision=decision
        )
        if not needs_transcode and direct_file_eligible(
            context.client_context,
            decision.file,
            decision.client_bitrate_exceeded,
            None if request.direct_file_seek else request.start_position,
        ):
            return await self._direct_file_play_response(
                current_user=current_user,
                permissions=permissions,
                media_id=media_id,
                content_type=content_type,
                decision=decision,
                request=request,
                context=context,
            )
        needs_transcode = self._enforce_stream_policy(
            request=request,
            context=context,
            decision=decision,
            needs_transcode=needs_transcode,
        )
        video_bitrate = context.video_bitrate
        if _require_codecs(decision).video_codec not in (None, "copy"):
            try:
                video_bitrate = capped_video_bitrate(
                    context.client_context.max_bitrate,
                    video_bitrate,
                    decision.effective_audio_bitrate or context.audio_bitrate,
                )
            except PlaybackDecisionError as exc:
                raise HTTPException(
                    status_code=exc.status_code, detail=exc.detail
                ) from exc
        return await self._start_stream_session_response(
            StreamSessionRequest(
                current_user=current_user,
                permissions=permissions,
                media_item=media_item,
                media_id=media_id,
                content_type=content_type,
                file=file,
                decision=decision,
                video_codec=request.video_codec,
                audio_codec=decision.effective_audio_codec or request.audio_codec,
                video_bitrate=video_bitrate,
                audio_bitrate=decision.effective_audio_bitrate or context.audio_bitrate,
                needs_transcode=needs_transcode,
                start_position=request.start_position,
                client_context=context.client_context,
                profile_id=context.profile_id,
                device=context.device,
                audio_track=request.audio_track,
                requested_subtitle_stream_index=request.requested_subtitle_stream_index,
            )
        )

    async def seek_media(
        self,
        *,
        media_id: UUID,
        current_user,
        permissions,
        request: SeekMediaRequest,
    ) -> PlayTokenRead:
        media_item, file = await self._load_seek_media(
            media_id, current_user, permissions, request
        )
        request = replace(
            request,
            position=_normalize_transcode_start_position(file, request.position) or 0,
        )
        content_type = content_type_for_media_type(media_item.media_type)
        context = await self._seek_context(current_user, request)
        video_bitrate, audio_bitrate = _effective_transcode_bitrates(
            context.transcoding_settings,
            request.video_bitrate,
            request.audio_bitrate,
        )
        request, max_height = self._apply_seek_quality_restrictions(
            file=file,
            permissions=permissions,
            request=replace(request, audio_bitrate=audio_bitrate),
            context=context,
        )
        needs_transcode = await self._enforce_seek_policy(media_id, request, context)

        await _enforce_playback_rate_limit(current_user, permissions)
        await _enforce_concurrent_stream_limit(current_user, permissions)
        preferred_host = await self._terminate_old_session(
            request.old_session_id, current_user.guid, media_id
        )
        selection = _select_playback_streams(
            probe_data=parse_probe_data(file.probe_data),
            current_user=current_user,
            audio_track=request.audio_track,
            requested_subtitle_stream_index=request.requested_subtitle_stream_index,
        )
        play_token, session_id = await self._start_seek_session(
            preferred_host=preferred_host,
            media_item=media_item,
            media_id=media_id,
            content_type=content_type,
            file=file,
            current_user=current_user,
            request=request,
            selection=selection,
            video_bitrate=video_bitrate,
            audio_bitrate=request.audio_bitrate,
        )
        return self._seek_token_response(
            max_height=max_height,
            play_token=play_token,
            session_id=session_id,
            file=file,
            request=request,
            context=context,
            needs_transcode=needs_transcode,
            selection=selection,
        )

    async def _ensure_media_source_exists(
        self,
        media_id: UUID,
        media_source_id: UUID | None,
    ) -> None:
        if media_source_id is None:
            return
        result = await self.db.execute(
            select(MediaFile).where(
                MediaFile.media_item_guid == media_id,
                MediaFile.guid == media_source_id,
            )
        )
        if not result.scalars().first():
            raise HTTPException(status_code=404, detail="Media source not found")

    async def _direct_book_response(
        self,
        current_user,
        content_type: str,
        media_id: UUID,
        file: MediaFile,
    ) -> dict:
        play_token = await self._create_direct_play_token(
            current_user=current_user,
            content_type=content_type,
            media_id=media_id,
            file=file,
        )
        ext = file.file_path.rsplit(".", 1)[-1].lower() if file.file_path else ""
        return {
            "status": "ready",
            "token": play_token.token,
            "session_id": None,
            "media_source_id": str(file.guid),
            "book_only": True,
            "book_format": ext,
            "file_name": file.file_path.rsplit("/", 1)[-1] if file.file_path else "",
            "message": "Ready to read",
        }

    async def _direct_audio_response(
        self,
        current_user,
        content_type: str,
        media_id: UUID,
        file: MediaFile,
    ) -> dict:
        play_token = await self._create_direct_play_token(
            current_user=current_user,
            content_type=content_type,
            media_id=media_id,
            file=file,
        )
        # Use the selected source's existing measurements. Never probe at play time.
        probe = parse_probe_data(file.probe_data)
        gain = replay_gain(track_tags(probe))
        return {
            "status": "ready",
            "token": play_token.token,
            "session_id": None,
            "media_source_id": str(file.guid),
            "duration": file.duration or 0,
            "start_position": 0,
            "width": 0,
            "height": 0,
            "audio_only": True,
            "audio_codec": extract_source_info(probe).get("audio_codec"),
            **({"replay_gain": gain} if gain else {}),
            "message": "Ready to play",
            "markers": await MediaMarkerService(self.db).get_effective_markers(
                media_id
            ),
        }

    async def _create_direct_play_token(
        self,
        *,
        current_user,
        content_type: str,
        media_id: UUID,
        file: MediaFile,
    ):
        return await get_play_token_service().create_token(
            PlayTokenCreate(
                user_guid=current_user.guid,
                content_type=content_type,
                content_id=media_id,
                file_path=file.file_path,
            )
        )

    async def _playback_context(
        self,
        current_user,
        request: PlayMediaRequest,
    ) -> PlaybackContext:
        transcoding_settings = await SettingsSections(
            self.db
        ).get_transcoding_settings()
        capabilities, device, profile_id = await self.capability_resolver(
            self.db,
            current_user,
            request.profile_id,
            request.device_guid,
        )
        decision_service = PlaybackDecisionService()
        client_context = decision_service.client_context(
            capabilities=capabilities,
            supported_video_codecs=request.supported_video_codecs,
            supported_audio_codecs=request.supported_audio_codecs,
            supported_containers=request.supported_containers,
            client_max_resolution=request.client_max_resolution,
            client_max_bitrate=request.client_max_bitrate,
        )
        video_bitrate, audio_bitrate = _effective_transcode_bitrates(
            transcoding_settings,
            request.video_bitrate,
            request.audio_bitrate,
        )
        return PlaybackContext(
            transcoding_settings=transcoding_settings,
            client_context=client_context,
            device=device,
            profile_id=profile_id,
            video_bitrate=video_bitrate,
            audio_bitrate=audio_bitrate,
        )

    def _playback_decision(
        self,
        *,
        media_item,
        file: MediaFile,
        permissions,
        request: PlayMediaRequest,
        context: PlaybackContext,
    ) -> PlaybackSourceDecision:
        try:
            decision = PlaybackDecisionService().decide_source(
                media_item=media_item,
                media_file=file,
                permissions=permissions,
                context=context.client_context,
                transcoding_settings=context.transcoding_settings,
                requested_video_codec=request.video_codec,
                requested_audio_codec=request.audio_codec,
                requested_audio_bitrate=context.audio_bitrate,
                requested_resolution=request.resolution,
                start_position=None
                if request.direct_file_seek
                else request.start_position,
                raise_on_transcoding_disallowed=True,
            )
        except PlaybackDecisionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        _require_codecs(decision)
        return decision

    async def _effective_transcode_requirement(
        self,
        *,
        media_id: UUID,
        decision: PlaybackSourceDecision,
    ) -> bool:
        needs_transcode = decision.needs_transcode
        if not needs_transcode:
            return False
        quarantine_reason = await get_transcoding_session_service().is_quarantined(
            str(media_id)
        )
        if not quarantine_reason:
            return True
        if decision.copy_allowed and not decision.effective_resolution:
            codecs = _require_codecs(decision)
            codecs.video_codec = (
                "copy" if decision.source_info.get("video_codec") else None
            )
            codecs.audio_codec = "copy"
            codecs.resolution = None
            return False
        raise HTTPException(
            status_code=503,
            detail=(
                "Transcoding for this title is temporarily blocked "
                f"({quarantine_reason}). Please try again in a few minutes."
            ),
        )

    async def _direct_file_play_response(
        self,
        *,
        current_user,
        permissions,
        media_id: UUID,
        content_type: str,
        decision: PlaybackSourceDecision,
        request: PlayMediaRequest,
        context: PlaybackContext,
    ) -> dict:
        await _enforce_playback_rate_limit(current_user, permissions)
        play_token = await self._create_direct_play_token(
            current_user=current_user,
            content_type=content_type,
            media_id=media_id,
            file=decision.file,
        )
        return {
            "status": "ready",
            "token": play_token.token,
            "session_id": None,
            "media_source_id": str(decision.file.guid),
            "profile_id": context.profile_id,
            "device_guid": str(context.device.guid) if context.device else None,
            "device_id": context.device.device_id if context.device else None,
            "playback_method": "direct_play",
            "direct_play": True,
            "direct_file_url": f"/api/stream/file?token={play_token.token}",
            "duration": decision.file.duration or 0,
            "start_position": 0,
            "width": decision.file.width or 1920,
            "height": decision.file.height or 1080,
            "audio_only": False,
            "audio_track": request.audio_track,
            "subtitle_stream_index": request.requested_subtitle_stream_index,
            "message": "Ready to play directly",
            "stream_info": decision.stream_info,
            "markers": await MediaMarkerService(self.db).get_effective_markers(
                media_id
            ),
        }

    @staticmethod
    def _enforce_stream_policy(
        *,
        request: PlayMediaRequest,
        context: PlaybackContext,
        decision: PlaybackSourceDecision,
        needs_transcode: bool,
    ) -> bool:
        client_context = context.client_context
        direct_stream_requested = not needs_transcode
        if direct_stream_requested and not context.transcoding_settings.get(
            "enabled", False
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "This file requires direct stream remuxing which is disabled by "
                    "the administrator."
                ),
            )
        if direct_stream_requested and not client_context.supports_direct_stream:
            if not client_context.supports_transcoding:
                raise HTTPException(
                    status_code=422,
                    detail="This device does not support direct stream or transcoding.",
                )
            codecs = _require_codecs(decision)
            codecs.video_codec = (
                request.video_codec if decision.source_info.get("video_codec") else None
            )
            codecs.audio_codec = decision.effective_audio_codec or request.audio_codec
            needs_transcode = True
        if needs_transcode and not client_context.supports_transcoding:
            raise HTTPException(
                status_code=422, detail="This device does not support transcoding."
            )
        return needs_transcode

    async def _start_stream_session_response(
        self,
        request: StreamSessionRequest,
    ) -> dict:
        selection = _select_playback_streams(
            probe_data=request.decision.probe_data,
            current_user=request.current_user,
            audio_track=request.audio_track,
            requested_subtitle_stream_index=request.requested_subtitle_stream_index,
        )
        session_id = str(uuid_module.uuid4())
        lock_acquired = await _acquire_transcode_lock(
            str(request.current_user.guid),
            str(request.media_id),
        )
        if not lock_acquired:
            raise HTTPException(
                status_code=409,
                detail="Transcoding already starting for this media. Please wait.",
            )
        try:
            return await self._locked_stream_session_response(
                request=request,
                session_id=session_id,
                selection=selection,
            )
        finally:
            await _release_transcode_lock(
                str(request.current_user.guid),
                str(request.media_id),
            )

    async def _locked_stream_session_response(
        self,
        *,
        request: StreamSessionRequest,
        session_id: str,
        selection: StreamSelection,
    ) -> dict:
        await _enforce_playback_rate_limit(request.current_user, request.permissions)
        await _enforce_concurrent_stream_limit(
            request.current_user, request.permissions
        )
        await self._ensure_transcode_capacity()
        await get_transcoding_session_service().terminate_active_content_sessions(
            str(request.media_id),
            user_guid=str(request.current_user.guid),
            exclude_session_id=session_id,
        )
        play_token = await self._create_stream_play_token(request, session_id)
        await self._start_transcode_session(request, session_id, selection)
        return await self._stream_session_payload(
            request=request,
            play_token=play_token,
            session_id=session_id,
            selection=selection,
        )

    async def _ensure_transcode_capacity(self) -> None:
        if not await check_transcode_capacity(self.db):
            raise HTTPException(
                status_code=503,
                detail="Server transcoding capacity reached. Please try again later.",
            )

    async def _create_stream_play_token(
        self,
        request: StreamSessionRequest,
        session_id: str,
    ):
        token_service = get_play_token_service()
        play_token = await token_service.create_token(
            PlayTokenCreate(
                user_guid=request.current_user.guid,
                content_type=request.content_type,
                content_id=request.media_id,
                file_path=request.file.file_path,
            )
        )
        await token_service.update_session_id(play_token.token, session_id)
        return play_token

    async def _start_transcode_session(
        self,
        request: StreamSessionRequest,
        session_id: str,
        selection: StreamSelection,
    ) -> None:
        await self._launch_transcode(
            session_id=session_id,
            file=request.file,
            probe=request.decision.probe_data,
            selection=selection,
            current_user=request.current_user,
            content_type=request.content_type,
            media_id=request.media_id,
            title=request.media_item.title,
            position=request.start_position or 0,
            codecs=_require_codecs(request.decision),
            video_bitrate=request.video_bitrate,
            audio_bitrate=request.audio_bitrate,
            audio_only=request.decision.audio_only,
        )

    async def _launch_transcode(
        self,
        *,
        session_id: str,
        file: MediaFile,
        probe: dict | None,
        selection: StreamSelection,
        current_user,
        content_type: str,
        media_id: UUID,
        title: str,
        position: float,
        codecs: CodecNegotiationResult | SeekMediaRequest,
        video_bitrate: str | None,
        audio_bitrate: str | None,
        audio_only: bool,
        preferred_host: str | None = None,
    ) -> None:
        """Map both initial playback and seek decisions to the same HLS job."""
        source_size = None
        if not audio_only:
            info = extract_source_info(probe, file)
            source_size = output_dimensions(f"{info['width']}x{info['height']}")
        hdr_source, dolby_vision_profile = (
            _video_hdr_info(probe) if not audio_only else (False, None)
        )
        try:
            await start_transcode_container(
                preferred_host=preferred_host,
                source_size=source_size,
                db=self.db,
                input_path=file.file_path,
                hdr_source=hdr_source,
                dolby_vision_profile=dolby_vision_profile,
                session_id=session_id,
                start_position=position,
                video_codec=codecs.video_codec,
                audio_codec=codecs.audio_codec,
                video_bitrate=video_bitrate,
                audio_bitrate=audio_bitrate,
                resolution=codecs.resolution,
                audio_stream_index=selection.audio_stream_index,
                subtitle_stream_index=selection.subtitle_stream_index,
                burn_subtitles=selection.burn_subtitles,
                user_guid=str(current_user.guid) if current_user else None,
                user_name=self._user_display_name(current_user),
                content_type=content_type,
                content_id=str(media_id),
                content_title=title,
                audio_only=audio_only,
            )
        except TranscodingDisallowedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except RunnerUnavailable as exc:
            raise HTTPException(
                status_code=503,
                detail="No Coordinator host is available for this output format. Check host roles, codecs, resolution and capacity.",
            ) from exc

    @staticmethod
    def _start_playback_background_tasks(
        item: MediaItem,
        file: MediaFile,
        user_guid: UUID,
        result: dict,
        *,
        local_only: bool,
    ) -> None:
        """Run once per ready playback, including direct files without an HLS session."""
        schedule_video_preparation(
            item,
            result.get("markers") or [],
            source=None if result["audio_only"] else file,
            session_id=result["session_id"],
            user_guid=user_guid,
        )
        if not local_only and is_episode_candidate(item):
            _supervise_background_task(
                _prefetch_next_episode(item.guid, user_guid=user_guid),
                name="prefetch_next_episode",
                user_guid=str(user_guid),
            )

    async def _stream_session_payload(
        self,
        *,
        request: StreamSessionRequest,
        play_token,
        session_id: str,
        selection: StreamSelection,
    ) -> dict:
        file = request.file
        return {
            "status": "ready",
            "token": play_token.token,
            "session_id": session_id,
            "media_source_id": str(file.guid),
            "profile_id": request.profile_id,
            "device_guid": str(request.device.guid) if request.device else None,
            "device_id": request.device.device_id if request.device else None,
            "playback_method": "transcode"
            if request.needs_transcode
            else "direct_stream",
            "direct_stream": not request.needs_transcode,
            "duration": file.duration or 0,
            "start_position": request.start_position or 0,
            "width": file.width or (0 if request.decision.audio_only else 1920),
            "height": file.height or (0 if request.decision.audio_only else 1080),
            "audio_only": request.decision.audio_only,
            "audio_track": selection.audio_stream_index,
            "subtitle_stream_index": selection.subtitle_stream_index,
            "message": "Ready to play",
            "stream_info": self._stream_info(request),
            "markers": await MediaMarkerService(self.db).get_effective_markers(
                request.media_id
            ),
        }

    @staticmethod
    def _stream_info(request: StreamSessionRequest) -> dict:
        codecs = _require_codecs(request.decision)
        return build_stream_info(
            file=request.file,
            probe_data=request.decision.probe_data,
            effective_video_codec=codecs.video_codec,
            effective_audio_codec=codecs.audio_codec,
            effective_resolution=codecs.resolution,
            video_codec=request.video_codec,
            audio_codec=request.audio_codec,
            supported_video_codecs=request.client_context.supported_video_codecs,
            supported_audio_codecs=request.client_context.supported_audio_codecs,
            client_max_resolution=request.client_context.client_max_resolution,
            max_height=request.decision.max_height,
        )

    async def _load_seek_media(
        self,
        media_id: UUID,
        current_user,
        permissions,
        request: SeekMediaRequest,
    ) -> tuple[MediaItem, MediaFile]:
        media_item = await get_playable_media_item(
            self.db, media_id, current_user, permissions
        )
        file_query = select(MediaFile).where(MediaFile.media_item_guid == media_id)
        if request.media_source_id is not None:
            file_query = file_query.where(MediaFile.guid == request.media_source_id)
        result = await self.db.execute(file_query)
        file = result.scalars().first()
        if not file:
            if request.media_source_id is not None:
                raise HTTPException(status_code=404, detail="Media source not found")
            raise HTTPException(status_code=404, detail="No file found for this media")
        if not await asyncio.to_thread(Path(file.file_path).exists):
            raise HTTPException(status_code=404, detail="File not found on disk")
        return media_item, file

    async def _seek_context(
        self,
        current_user,
        request: SeekMediaRequest,
    ) -> PlaybackContext:
        transcoding_settings = await SettingsSections(
            self.db
        ).get_transcoding_settings()
        capabilities, device, profile_id = await self.capability_resolver(
            self.db,
            current_user,
            request.profile_id,
            request.device_guid,
        )
        client_context = PlaybackDecisionService().client_context(
            capabilities=capabilities,
            supported_video_codecs=None,
            supported_audio_codecs=None,
            supported_containers=None,
            client_max_resolution=request.client_max_resolution,
            client_max_bitrate=None,
        )
        return PlaybackContext(
            transcoding_settings=transcoding_settings,
            client_context=client_context,
            device=device,
            profile_id=profile_id,
            video_bitrate=request.video_bitrate,
            audio_bitrate=request.audio_bitrate,
        )

    @staticmethod
    def _apply_seek_quality_restrictions(
        *,
        file: MediaFile,
        permissions,
        request: SeekMediaRequest,
        context: PlaybackContext,
    ) -> tuple[SeekMediaRequest, int | None]:
        if permissions is None:
            return request, None
        source_info = extract_source_info(parse_probe_data(file.probe_data), file)
        quality_result = apply_quality_restrictions(
            max_video_quality=permissions.max_video_quality,
            client_max_resolution=context.client_context.client_max_resolution,
            transcoding_max_resolution=context.transcoding_settings.get(
                "max_resolution"
            ),
        )
        if not quality_result.video_permitted and source_info.get("video_codec"):
            raise HTTPException(status_code=403, detail=quality_result.denial_reason)
        audio_quality_result = apply_audio_quality_restrictions(
            max_audio_quality=permissions.max_audio_quality,
            requested_audio_codec=request.audio_codec,
            source_audio_codec=source_info.get("audio_codec"),
            requested_audio_bitrate=request.audio_bitrate,
        )
        if not audio_quality_result.audio_permitted:
            raise HTTPException(
                status_code=403, detail=audio_quality_result.denial_reason
            )
        limit = quality_result.client_max_resolution
        resolution = capped_resolution(
            request.resolution,
            limit,
            width=source_info.get("width"),
            height=source_info.get("height"),
        )
        return replace(
            request,
            resolution=resolution,
            video_codec="h264"
            if resolution and request.video_codec == "copy"
            else request.video_codec,
            audio_codec=audio_quality_result.audio_codec or request.audio_codec,
            audio_bitrate=audio_quality_result.audio_bitrate,
        ), RESOLUTION_HEIGHTS.get(limit) if limit else None

    async def _enforce_seek_policy(
        self,
        media_id: UUID,
        request: SeekMediaRequest,
        context: PlaybackContext,
    ) -> bool:
        if not context.transcoding_settings.get("enabled", False):
            raise HTTPException(
                status_code=422,
                detail="Transcoding is disabled by the administrator; seek requires it.",
            )
        await self._enforce_seek_quarantine(media_id)
        try:
            validate_codecs(
                context.transcoding_settings, request.video_codec, request.audio_codec
            )
        except TranscodingDisallowedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        needs_transcode = (
            request.video_codec not in ("copy", None)
            or request.audio_codec not in ("copy", None)
            or request.resolution is not None
        )
        client_context = context.client_context
        if needs_transcode and not client_context.supports_transcoding:
            raise HTTPException(
                status_code=422, detail="This device does not support transcoding."
            )
        if not needs_transcode and not client_context.supports_direct_stream:
            raise HTTPException(
                status_code=422, detail="This device does not support direct stream."
            )
        return needs_transcode

    @staticmethod
    async def _enforce_seek_quarantine(media_id: UUID) -> None:
        quarantine_reason = await get_transcoding_session_service().is_quarantined(
            str(media_id)
        )
        if quarantine_reason:
            raise HTTPException(
                status_code=503,
                detail=(
                    "Transcoding for this title is temporarily blocked "
                    f"({quarantine_reason}). Please try again in a few minutes."
                ),
            )

    @staticmethod
    async def _terminate_old_session(
        old_session_id: str | None, user_guid: UUID, media_id: UUID
    ) -> str | None:
        if not old_session_id:
            return None
        try:
            sessions = get_transcoding_session_service()
            old = await sessions.get_session(old_session_id)
            if (
                not old
                or old.user_guid != str(user_guid)
                or old.content_id != str(media_id)
            ):
                return None
            await sessions.terminate_session(old_session_id)
            return old.runner_id
        except Exception as exc:
            logger.debug("Old session cleanup failed: %s", type(exc).__name__)
            return None

    async def _start_seek_session(
        self,
        *,
        media_item,
        media_id: UUID,
        content_type: str,
        file: MediaFile,
        current_user,
        request: SeekMediaRequest,
        selection: StreamSelection,
        video_bitrate: str | None,
        audio_bitrate: str | None,
        preferred_host: str | None = None,
    ):
        play_token = await self._create_direct_play_token(
            current_user=current_user,
            content_type=content_type,
            media_id=media_id,
            file=file,
        )
        session_id = str(uuid_module.uuid4())
        await self._ensure_transcode_capacity()
        await self._launch_transcode(
            session_id=session_id,
            file=file,
            probe=parse_probe_data(file.probe_data),
            selection=selection,
            current_user=current_user,
            content_type=content_type,
            media_id=media_id,
            title=media_item.title,
            position=request.position,
            codecs=request,
            video_bitrate=video_bitrate,
            audio_bitrate=audio_bitrate,
            audio_only=not file.width,
            preferred_host=preferred_host,
        )
        await get_play_token_service().update_session_id(play_token.token, session_id)
        return play_token, session_id

    @staticmethod
    def _user_display_name(current_user) -> str | None:
        if not current_user:
            return None
        return current_user.preferred_username or current_user.email

    @staticmethod
    def _seek_token_response(
        *,
        play_token,
        session_id: str,
        file: MediaFile,
        request: SeekMediaRequest,
        context: PlaybackContext,
        needs_transcode: bool,
        selection: StreamSelection,
        max_height: int | None,
    ) -> PlayTokenRead:
        client = context.client_context
        return PlayTokenRead.from_token(
            play_token,
            session_id=session_id,
            duration=file.duration,
            start_position=request.position,
            width=file.width,
            height=file.height,
            codec=file.codec,
            is_low_quality=False,
            availability="streamable",
            audio_track=selection.audio_stream_index,
            subtitle_stream_index=selection.subtitle_stream_index,
            media_source_id=str(file.guid),
            profile_id=context.profile_id,
            device_guid=str(context.device.guid) if context.device else None,
            playback_method="transcode" if needs_transcode else "direct_stream",
            direct_stream=not needs_transcode,
            stream_info=build_stream_info(
                file=file,
                probe_data=parse_probe_data(file.probe_data),
                effective_video_codec=request.video_codec,
                effective_audio_codec=request.audio_codec,
                effective_resolution=request.resolution,
                video_codec=request.video_codec,
                audio_codec=request.audio_codec,
                supported_video_codecs=client.supported_video_codecs,
                supported_audio_codecs=client.supported_audio_codecs,
                client_max_resolution=client.client_max_resolution,
                max_height=max_height,
            ),
        )
