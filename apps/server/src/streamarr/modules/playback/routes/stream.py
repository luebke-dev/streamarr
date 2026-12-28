"""
Unified Streaming API

HLS (HTTP Live Streaming) endpoints for all media types.
Serves m3u8 playlists and .ts segments for video/audio playback.

Works with play tokens from /play API.
"""

import asyncio
import logging
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from streamarr.api.dependencies import DatabaseSession
from streamarr.api.utils import resolve_media_path
from streamarr.infrastructure.storage import HLS_SEGMENT, HLS_SESSION_ID
from streamarr.modules.computing.services.computing import ComputingService
from streamarr.modules.computing.services.delivery import media_response
from streamarr.modules.playback.services import trickplay
from streamarr.modules.playback.services.tokens import get_play_token_service
from streamarr.modules.transcoding.services.transcoding_session import (
    get_transcoding_session_service,
    hls_playlist_path,
    hls_status,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# Regex for valid trickplay sprite filenames: sprite_NNN.webp
_SPRITE_RE = re.compile(r"^sprite_\d{3,10}\.webp$")


async def _trickplay_dir(session_id: str) -> Path | None:
    """Cached sprite directory for the file a session is playing.

    Sprites are cached per source file, so the session only serves to look up
    which file that is. Thumbnails are a nicety: if the session cannot be
    resolved, say "no sprites" rather than failing the request.
    """
    try:
        session = await get_transcoding_session_service().get_session(session_id)
    except Exception as e:
        logger.warning("Could not resolve session %s for trickplay: %s", session_id, e)
        return None

    input_path = getattr(session, "input_path", None) if session else None
    return trickplay.cache_dir(input_path) if input_path else None


_PLAYLIST_STARTUP_WAIT_SECONDS = 12
_PLAYLIST_STARTUP_POLL_SECONDS = 0.25

# Filesystem roots that play tokens are allowed to point at. Paths outside
# these roots are rejected at the streaming sink even if a play token
# somehow minted them — defense in depth against LFI via buggy token code.
_ALLOWED_MEDIA_ROOTS = (
    Path("/library"),
    Path("/downloads"),
    Path("/usenet-downloads"),
    Path("/torrent-downloads"),
    Path("/ytdlp-downloads"),
)


def _validate_session_id(session_id: str) -> None:
    """Reject session_id values that wouldn't safely compose filesystem paths."""
    if not HLS_SESSION_ID.fullmatch(session_id):
        raise HTTPException(status_code=400, detail="Invalid session ID format")


def _resolve_media_file(raw_path: str) -> Path:
    return resolve_media_path(raw_path, _ALLOWED_MEDIA_ROOTS, require_file=False)


async def _verify_play_token(
    request: Request,
    session_id: str | None,
    token: str | None = None,
    *,
    stopping: bool = False,
):
    """Extract and verify play token from query parameter or Authorization header.

    Returns the validated play token or raises HTTPException.
    """
    token_service = get_play_token_service()

    if not token:
        token = request.query_params.get("token", "")

    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]

    if not token:
        raise HTTPException(status_code=401, detail="No play token provided")

    play_token = await token_service.get_token(token, authorize=not stopping)
    if not play_token:
        raise HTTPException(status_code=401, detail="Invalid or expired play token")

    if play_token.session_id != session_id:
        raise HTTPException(
            status_code=403, detail="Session ID does not match play token"
        )

    return play_token, token, token_service


# ==================== HLS Playlist ====================


@router.get("/{session_id}/playlist.m3u8")
async def get_playlist(session_id: str, request: Request, token: str | None = None):
    """
    Get HLS playlist for a streaming session.

    The playlist contains references to video segments (.ts files).
    This endpoint extends the play token TTL on each access.

    Works for all media types (movies, episodes, music, etc.)
    """
    _validate_session_id(session_id)
    play_token, raw_token, token_service = await _verify_play_token(
        request, session_id, token
    )

    # Extend token TTL on playlist access
    await token_service.extend_ttl(raw_token)

    # Update session last_accessed_at (throttled to avoid excessive Redis writes)
    session_service = get_transcoding_session_service()
    await session_service.update_session_access(session_id)

    # Serve playlist file
    playlist_path = hls_playlist_path(session_id)

    loop = asyncio.get_running_loop()
    content = None
    deadline = loop.time() + _PLAYLIST_STARTUP_WAIT_SECONDS
    # FFmpeg publishes the playlist outside this process. Reading directly avoids
    # a gap between a successful stat and a playlist replacement or deletion.
    while True:
        try:
            content = await asyncio.to_thread(playlist_path.read_text)
            break
        except FileNotFoundError:
            if loop.time() >= deadline:
                break
            await asyncio.sleep(_PLAYLIST_STARTUP_POLL_SECONDS)

    if content is None:
        logger.debug(
            "Playlist not found for session %s after %.1fs startup wait",
            session_id,
            _PLAYLIST_STARTUP_WAIT_SECONDS,
        )
        raise HTTPException(
            status_code=404,
            detail="Playlist not found. Transcoding may not have started yet.",
        )

    # Coordinator builds an EVENT playlist from the requested playback position.
    # Until FFmpeg writes ENDLIST, players can otherwise jump to the live edge.
    event = "#EXT-X-PLAYLIST-TYPE:EVENT\n"
    if event in content and "#EXT-X-START:" not in content:
        content = content.replace(event, event + "#EXT-X-START:TIME-OFFSET=0\n", 1)

    return Response(
        content=content,
        media_type="application/vnd.apple.mpegurl",
        headers={
            "Cache-Control": "no-cache",
        },
    )


# ==================== Status Endpoint ====================


async def _is_transcoding(session_id: str, db: DatabaseSession) -> bool:
    """Poll only the owner. Older or expired Redis entries may still have a running job."""
    try:
        sessions = get_transcoding_session_service()
        session = await sessions.get_session(session_id)
        if session:
            status = await sessions.get_session_runtime_status(session)
            return status.get("coordinator", {}).get("status") in {"running", "pending"}
        if db:
            async with ComputingService(db) as service:
                tasks = await service.get_tasks_by_label(
                    "transcode.session_id", session_id
                )
                return any(
                    task.get("status") in {"running", "pending"} for task in tasks
                )
    except Exception:
        logger.warning("Failed to check transcoding status for session %s", session_id)
    return False


@router.get("/{session_id}/status")
async def get_stream_status(session_id: str, request: Request, db: DatabaseSession):
    """Get streaming session status."""
    _validate_session_id(session_id)
    play_token, _raw_token, _token_service = await _verify_play_token(
        request, session_id
    )

    # Check playlist
    playlist_exists, segment_count, _ = await hls_status(session_id)

    is_transcoding = await _is_transcoding(session_id, db)

    # Stream is ready when the playlist exists and at least one segment has been written
    is_ready = playlist_exists and segment_count > 0

    # Check trickplay sprite availability
    trickplay_dir = await _trickplay_dir(session_id)
    trickplay_files = (
        list(trickplay_dir.glob(trickplay.SPRITE_GLOB))
        if trickplay_dir and trickplay_dir.is_dir()
        else []
    )
    trickplay_count = len(trickplay_files)

    return {
        "session_id": session_id,
        "is_ready": is_ready,
        "playlist_ready": playlist_exists,
        "segment_count": segment_count,
        "is_transcoding": is_transcoding,
        "trickplay_ready": trickplay_count > 0,
        "trickplay_count": trickplay_count,
        "status": "transcoding"
        if is_transcoding
        else ("ready" if playlist_exists else "initializing"),
    }


# ==================== Position Availability Check ====================


@router.get("/{session_id}/check-position")
async def check_position_available(
    session_id: str,
    request: Request,
    position: float = Query(
        ..., allow_inf_nan=False, description="Absolute position in seconds to check"
    ),
    start_position: float = Query(
        0, allow_inf_nan=False, description="Transcode start position in seconds"
    ),
    segment_duration: float = Query(
        6.0, gt=0, allow_inf_nan=False, description="Segment duration in seconds"
    ),
    db: DatabaseSession = None,
):
    """
    Check if a specific position is available on the server (already transcoded).

    Returns whether the segment for the given position exists on disk,
    allowing the client to decide between a simple seek vs. starting a new transcode.
    """
    _validate_session_id(session_id)
    play_token, _raw_token, _token_service = await _verify_play_token(
        request, session_id
    )

    # Calculate which segment corresponds to this position
    relative_position = position - start_position
    if relative_position < 0:
        return {"available": False, "segment_index": -1, "reason": "before_start"}

    segment_index = int(relative_position / segment_duration)
    segment_file = hls_playlist_path(session_id).with_name(
        f"{session_id}_{segment_index:03d}.ts"
    )

    if await asyncio.to_thread(segment_file.exists):
        return {
            "available": True,
            "segment_index": segment_index,
            "stream_position": relative_position,
        }

    is_transcoding = await _is_transcoding(session_id, db)

    return {
        "available": False,
        "segment_index": segment_index,
        "is_transcoding": is_transcoding,
        "reason": "not_transcoded",
    }


# ==================== Direct File Streaming ====================


def _media_type_for_path(path: Path) -> str:
    ext = path.suffix.lower()
    media_types = {
        ".aac": "audio/aac",
        ".azw": "application/vnd.amazon.ebook",
        ".azw3": "application/vnd.amazon.ebook",
        ".cbr": "application/vnd.comicbook-rar",
        ".cbz": "application/vnd.comicbook+zip",
        ".epub": "application/epub+zip",
        ".fb2": "application/xml",
        ".flac": "audio/flac",
        ".m4a": "audio/mp4",
        ".m4v": "video/mp4",
        ".mkv": "video/x-matroska",
        ".mobi": "application/x-mobipocket-ebook",
        ".mov": "video/quicktime",
        ".mp3": "audio/mpeg",
        ".mp4": "video/mp4",
        ".ogg": "audio/ogg",
        ".ogv": "video/ogg",
        ".opus": "audio/opus",
        ".pdf": "application/pdf",
        ".txt": "text/plain",
        ".wav": "audio/wav",
        ".webm": "video/webm",
        ".wma": "audio/x-ms-wma",
    }
    return media_types.get(ext, "application/octet-stream")


async def _resolve_token_file(
    request: Request, token: str | None = None
) -> tuple[Path, str, object]:
    token_service = get_play_token_service()

    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]

    if not token:
        raise HTTPException(status_code=401, detail="No play token provided")

    play_token = await token_service.get_token(token, authorize=True)
    if not play_token:
        raise HTTPException(status_code=401, detail="Invalid or expired play token")

    file_path = play_token.file_path
    if not file_path:
        raise HTTPException(
            status_code=404, detail="No file path associated with token"
        )

    resolved_path = await asyncio.to_thread(_resolve_media_file, file_path)
    await token_service.extend_ttl(token)
    return resolved_path, token, play_token


async def _direct_file_response(
    request: Request, token: str | None, *, book: bool = False, audio: bool = False
) -> Response:
    path, _, play = await _resolve_token_file(request, token)
    return await media_response(
        request,
        path,
        media_type=_media_type_for_path(path),
        filename=None
        if audio or getattr(play, "content_type", None) == "trailer"
        else path.name,
        inline=book and path.suffix.lower() == ".pdf",
    )


@router.get("/file")
async def stream_direct_file(request: Request, token: str | None = None):
    """Serve any play-token-backed media file directly with range support."""
    return await _direct_file_response(request, token)


# ==================== Direct Audio Streaming ====================


@router.get("/audio/file")
async def stream_audio_file(request: Request, token: str | None = None):
    """
    Stream an audio file directly without transcoding.

    Used for audio-only content (music) where HLS transcoding is unnecessary.
    The browser's native <audio> element can play common formats (OGG, MP3, FLAC)
    directly. Coordinator supports HTTP Range requests for seeking.
    """
    return await _direct_file_response(request, token, audio=True)


@router.get("/book/file")
async def stream_book_file(request: Request, token: str | None = None):
    """Serve a book file (EPUB, PDF, etc.) directly for in-browser reading."""
    return await _direct_file_response(request, token, book=True)


# ==================== Trickplay Sprites ====================


async def _preview_source(request: Request, session_id: str, token: str | None):
    """Direct play has no HLS session. Only the verified token selects the source."""
    _validate_session_id(session_id)
    direct = session_id == "direct"
    play_token, raw_token, _ = await _verify_play_token(
        request, None if direct else session_id, token
    )
    if not direct:
        return await _trickplay_dir(session_id), raw_token
    if not play_token.file_path:
        raise HTTPException(status_code=403, detail="No direct file for this token")
    _resolve_media_file(play_token.file_path)
    return trickplay.cache_dir(play_token.file_path), raw_token


@router.get("/{session_id}/trickplay")
async def get_trickplay_manifest(
    session_id: str,
    request: Request,
    token: str | None = None,
    interval_seconds: int = Query(
        10,
        ge=1,
        le=600,
        description="Seconds represented by each thumbnail cell",
    ),
):
    """List generated trickplay sprite sheets and their timeline ranges."""
    trickplay_dir, raw_token = await _preview_source(request, session_id, token)
    sprite_paths = []
    if trickplay_dir and trickplay_dir.is_dir():
        sprite_paths = sorted(
            path
            for path in trickplay_dir.glob(trickplay.SPRITE_GLOB)
            if _SPRITE_RE.fullmatch(path.name)
        )

    columns = 10
    rows = 10
    thumbnails_per_sprite = columns * rows
    sprite_duration = thumbnails_per_sprite * interval_seconds
    sprites = []
    for index, sprite_path in enumerate(sprite_paths):
        start_seconds = index * sprite_duration
        url = f"/api/stream/{session_id}/trickplay/{sprite_path.name}"
        if raw_token:
            url = f"{url}?token={raw_token}"
        try:
            size = sprite_path.stat().st_size
        except OSError:
            size = None
        sprites.append(
            {
                "index": index,
                "file_name": sprite_path.name,
                "url": url,
                "start_seconds": start_seconds,
                "end_seconds": start_seconds + sprite_duration,
                "thumbnail_count": thumbnails_per_sprite,
                "size": size,
            }
        )

    return {
        "session_id": session_id,
        "ready": bool(sprites),
        "complete": bool(
            trickplay_dir and (trickplay_dir / trickplay.COMPLETE_MARKER).is_file()
        ),
        "interval_seconds": interval_seconds,
        "columns": columns,
        "rows": rows,
        "thumbnail_width": 160,
        "thumbnail_height": 90,
        "sprite_count": len(sprites),
        "sprites": sprites,
    }


@router.get("/{session_id}/trickplay/{filename}")
async def get_trickplay_sprite(
    session_id: str, filename: str, request: Request, token: str | None = None
):
    """
    Get a trickplay sprite sheet image for video thumbnail previews.

    Sprite sheets are generated on-demand alongside the transcode.
    Each sheet contains a 10x10 grid of thumbnails (one every 10 seconds).
    Returns 404 if the sprite is not yet generated.
    """
    trickplay_dir, _ = await _preview_source(request, session_id, token)
    # Security: validate sprite filename
    if not _SPRITE_RE.fullmatch(filename):
        raise HTTPException(status_code=400, detail="Invalid sprite filename")

    sprite_path = trickplay_dir / filename if trickplay_dir else None

    if not sprite_path or not sprite_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Sprite not yet generated",
        )

    return await media_response(
        request, sprite_path, media_type="image/webp", immutable=True
    )


# ==================== HLS Segments ====================
# NOTE: This catch-all route MUST be declared after /status and /check-position,
# otherwise Starlette's declaration-order matching would intercept those
# specific paths and return 400 ("Invalid segment file name").


@router.get("/{session_id}/{segment_file}")
async def get_segment(
    session_id: str, segment_file: str, request: Request, token: str | None = None
):
    """
    Get HLS segment file (.ts) for a streaming session.

    Segments contain actual video/audio data.
    This endpoint extends the play token TTL on each access.

    Works for all media types.
    """
    _validate_session_id(session_id)
    play_token, raw_token, token_service = await _verify_play_token(
        request, session_id, token
    )

    # Security: validate segment file name (prevent path traversal)
    segment = HLS_SEGMENT.fullmatch(segment_file)
    if not segment:
        raise HTTPException(status_code=400, detail="Invalid segment file name")

    # Object-level authz: the token authorizes exactly one session, and every
    # segment for that session is named "{session_id}_NNN.ts". Reject any
    # segment whose name is not bound to the authorized session so a valid
    # token can't be used to read another session's transcoded output.
    if segment[1] != session_id:
        raise HTTPException(
            status_code=403, detail="Segment does not belong to session"
        )

    # Extend token TTL on segment access
    await token_service.extend_ttl(raw_token)

    # Update session last_accessed_at (throttled to avoid excessive Redis writes)
    session_service = get_transcoding_session_service()
    await session_service.update_session_access(session_id)

    # Serve segment file
    segment_path = hls_playlist_path(session_id).with_name(segment_file)

    if not await asyncio.to_thread(segment_path.exists):
        logger.warning("Segment not found: %s", segment_file)
        raise HTTPException(
            status_code=404, detail="Segment not found. It may not be transcoded yet."
        )

    return await media_response(
        request, segment_path, media_type="video/MP2T", immutable=True
    )


# ==================== Stop Streaming ====================


@router.delete("/{session_id}")
async def stop_stream(
    session_id: str,
    request: Request,
    db: DatabaseSession,
):
    """Stop the owning job, then release its session files and play token.

    Source media and shared trickplay jobs belong to the library.
    """
    from streamarr.modules.media.services.media import (
        cleanup_stream_on_stop,
        stream_cleanup_result,
    )

    _validate_session_id(session_id)
    play, raw_token, token_service = await _verify_play_token(
        request, session_id, stopping=True
    )
    result = await get_transcoding_session_service().terminate_session(session_id)
    if result.get("missing"):
        # A player can outlive the Redis record. Only this compatibility path
        # needs to look up jobs by label. The file cleanup also checks leases.
        container_stopped = False
        try:
            async with ComputingService(db) as service:
                tasks = await service.get_tasks_by_label(
                    "transcode.session_id", session_id
                )
                for task in tasks:
                    if task.get("task_id") and task.get("status") in {
                        "running",
                        "pending",
                    }:
                        await service.terminate_task(task["task_id"])
                        container_stopped = True
        except Exception:
            logger.warning("Could not locate or stop expired session %s", session_id)
        cleanup_result = await cleanup_stream_on_stop(session_id)
    elif result.get("success"):
        container_stopped = result["container_stopped"]
        cleanup_result = stream_cleanup_result(
            session_id, result["temp_files_deleted"], result.get("temp_errors", 0)
        )
    else:
        raise HTTPException(
            503, detail="Runner unavailable. Retry stopping this session."
        )

    await token_service.delete_token(raw_token)
    from uuid import UUID

    from streamarr.modules.acquisition.services.stream_grants import (
        finish_reference,
        media_ref,
    )

    if isinstance(play.user_guid, str):
        await finish_reference(db, UUID(play.user_guid), media_ref(session_id))

    return {
        "message": "Streaming session stopped and cleaned up",
        "session_id": session_id,
        "container_stopped": container_stopped,
        "cleanup": cleanup_result,
    }
