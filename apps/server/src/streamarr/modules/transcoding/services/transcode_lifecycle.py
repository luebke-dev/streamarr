"""Coordinate Coordinator jobs for playback, seek previews and media probing.

The playback decision layer selects a format. This module requests the
corresponding jobs and tracks them through the computing service.

For backwards compatibility the public functions here are re-exported from
:mod:`streamarr.modules.playback.services.play`.
"""

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.core.database import sessionmanager
from streamarr.modules.computing.services.computing import ComputingService

logger = logging.getLogger(__name__)


async def probe_video_full(file_path: str, db: AsyncSession) -> dict | None:
    """
    Probe video file and extract complete stream information using ffprobe.
    Uses ComputingService to select an available analysis runner.
    Returns a dict with all streams (video, audio, subtitle) including language metadata.
    This data is stored in the database for stream selection during playback.

    Args:
        file_path: Path to the video file to probe
        db: Database session (required)

    Returns:
        Dictionary with video, audio, and subtitle stream information
    """
    return await _probe_video_with_computing_service(file_path, db)


async def _probe_video_with_computing_service(
    file_path: str, db: AsyncSession
) -> dict | None:
    """Probe video using ComputingService (delegates to the shared helper)."""
    try:
        logger.info("Probing video file with ComputingService: %s", file_path)
        async with ComputingService(db) as computing_service:
            probe_data = await computing_service.probe_media_file(file_path)
        if not probe_data:
            return None
        return _structure_probe_data(probe_data, file_path)
    except Exception as e:
        logger.error("Error probing video %s with ComputingService: %s", file_path, e)
        return None


def _structure_probe_data(probe_data: dict, file_path: str) -> dict:
    """Structure FFprobe output data for easier access.

    Delegates to the canonical :func:`streamarr.modules.libraries.types.base.structure_probe_data`
    utility and logs the result.
    """
    from streamarr.modules.libraries.types.base import structure_probe_data

    structured_data = structure_probe_data(probe_data)

    logger.info(
        "Probed %s: %s video, %s audio, %s subtitle streams",
        file_path, len(structured_data['video_streams']), len(structured_data['audio_streams']), len(structured_data['subtitle_streams']),
    )

    return structured_data


async def get_active_transcode_container(
    content_id: str,
    db: AsyncSession | None = None,
) -> str | None:
    """
    Check if there's an active FFmpeg compute task transcoding for this content.
    Returns the Docker container ID when available, otherwise the provider task ID.
    """
    if db is None:
        async with sessionmanager.session() as session:
            return await get_active_transcode_container(content_id, session)
    try:
        async with ComputingService(db) as computing_service:
            tasks = await computing_service.list_tasks(
                labels={"content_id": str(content_id)}
            )
        for task in tasks:
            if task.get("status") not in {"pending", "running"}:
                continue
            return task.get("container_id") or task.get("task_id")
        return None
    except Exception as e:
        logging.error("Error checking for active transcode task: %s", e)
        return None


async def probe_video_metadata(file_path: str, db: AsyncSession | None = None) -> dict:
    """
    Probe video file and extract metadata using ffprobe via Coordinator.
    Returns a dict with duration, size, width, height, codec, and bitrate.

    Args:
        file_path: Path to the video file to probe
        db: Optional database session. If provided, uses ComputingService.
    """
    metadata: dict[str, int | float | str | None] = {
        "duration": None,
        "file_size": None,
        "width": None,
        "height": None,
        "codec": None,
        "bitrate": None,
    }

    try:
        if db is None:
            async with sessionmanager.session() as session:
                probe_data = await probe_video_full(file_path, db=session)
        else:
            probe_data = await probe_video_full(file_path, db=db)

        if not probe_data:
            return metadata

        # Extract format info
        fmt = probe_data.get("format", {})
        if fmt:
            duration = fmt.get("duration")
            metadata["duration"] = float(duration) if duration else None

            size = fmt.get("size")
            metadata["file_size"] = int(size) if size else None

            bit_rate = fmt.get("bit_rate")
            metadata["bitrate"] = int(int(bit_rate) / 1000) if bit_rate else None

        # Extract video stream info
        video_streams = probe_data.get("video_streams", [])
        if video_streams:
            video = video_streams[0]
            metadata["width"] = video.get("width")
            metadata["height"] = video.get("height")
            metadata["codec"] = video.get("codec_name")

        return metadata

    except Exception as e:
        logger.error("Error probing video metadata: %s", e)
        return metadata


async def start_trickplay_container(
    input_path: str,
    session_id: str,
) -> str | None:
    """
    Start trickplay sprite generation for a streaming session.

    Launches a Coordinator job that generates sprite sheet thumbnails
    from the source video. Runs as fire-and-forget — failures are logged
    but don't affect playback.

    Uses its own DB session to avoid concurrent session conflicts when
    called via asyncio.create_task.

    Args:
        input_path: Path to the source video file
        session_id: The streaming session ID

    Returns:
        Task ID or None if failed
    """
    try:
        async with sessionmanager.session() as db:

            async with ComputingService(db) as computing_service:
                return await computing_service.start_trickplay_generation(
                    input_path=input_path,
                    session_id=session_id,
                )
    except Exception as e:
        logger.warning("Failed to start trickplay generation for session %s: %s", session_id, e)
        return None


async def start_transcode_container(
    db: AsyncSession,
    input_path: str,
    hls_time: int = 6,
    session_id: str | None = None,
    video_codec: str | None = "h264",
    audio_codec: str = "aac",
    video_bitrate: str | None = None,
    audio_bitrate: str | None = "128k",
    start_position: float | None = None,
    resolution: str | None = None,
    # Stream selection parameters
    audio_stream_index: int | None = None,
    subtitle_stream_index: int | None = None,
    burn_subtitles: bool = False,
    # Session tracking parameters
    user_guid: str | None = None,
    user_name: str | None = None,
    content_type: str = "episode",
    content_id: str | None = None,
    content_title: str | None = None,
    audio_only: bool = False,
    hdr_source: bool = False,
    dolby_vision_profile: int | None = None,
    preferred_host: str | None = None,
    replacing: str | None = None,
    source_size: tuple[int, int] | None = None,
) -> str:
    """Dispatch an HLS job without passing paths for output or executable options."""
    if session_id is None:
        session_id = str(uuid.uuid4())

    async with ComputingService(db) as computing_service:
        return await computing_service.start_transcoding(
            input_path=input_path,
            hls_time=hls_time,
            session_id=session_id,
            video_codec=video_codec,
            audio_codec=audio_codec,
            video_bitrate=video_bitrate,
            audio_bitrate=audio_bitrate,
            start_position=start_position,
            resolution=resolution,
            audio_stream_index=audio_stream_index,
            subtitle_stream_index=subtitle_stream_index,
            burn_subtitles=burn_subtitles,
            user_guid=user_guid,
            user_name=user_name,
            content_type=content_type,
            content_id=content_id,
            content_title=content_title,
            preferred_host=preferred_host,
            replacing=replacing,
            source_size=source_size,
            audio_only=audio_only,
            hdr_source=hdr_source,
            dolby_vision_profile=dolby_vision_profile,
        )
