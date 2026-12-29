"""Schedule typed Coordinator jobs. No host paths, Docker or Kubernetes clients."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.computing.services import runners
from streamarr.modules.computing.services.job_client import (
    collect_jobs,
    job_request,
    remote_id,
)
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.settings.services.transcoding import read_transcoding_settings
from streamarr.modules.transcoding.formats import ffmpeg_size, validate_codecs

logger = logging.getLogger(__name__)


class ComputingService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, tb):
        pass

    async def list_tasks(
        self, labels: dict[str, str] | None = None, *, owners: set[str] | None = None
    ) -> list[dict[str, Any]]:
        jobs, _ = await collect_jobs(self.db, owners=owners)
        return [
            j
            for j in jobs
            if all(j.get("labels", {}).get(k) == v for k, v in (labels or {}).items())
        ]

    async def get_tasks_by_label(self, key: str, value: str):
        return await self.list_tasks({key: value})

    async def terminate_task(self, task_id: str) -> bool:
        await job_request(task_id, "DELETE", self.db)
        return True

    async def analyze(
        self, file_path: str, kind: str, *, timeout_seconds: float = 310, **options
    ) -> bytes:
        from streamarr.modules.computing.services.media_probe import _inspect_file

        return (
            await _inspect_file(
                file_path, kind, int(timeout_seconds), db=self.db, **options
            )
            or b""
        )

    async def probe_media_file(
        self, file_path: str, timeout_seconds: int = 30
    ) -> dict | None:
        from streamarr.modules.computing.services.media_probe import probe_local_file

        return await probe_local_file(file_path, timeout_seconds, db=self.db)

    async def start_transcoding(
        self,
        *,
        input_path: str,
        session_id: str,
        hls_time: int,
        video_codec: str | None,
        audio_codec: str,
        video_bitrate: str | None,
        audio_bitrate: str | None,
        start_position: float | None,
        resolution: str | None,
        audio_stream_index: int | None,
        subtitle_stream_index: int | None,
        burn_subtitles: bool,
        user_guid: str | None,
        user_name: str | None,
        content_type: str,
        content_id: str | None,
        content_title: str | None,
        audio_only: bool = False,
        hdr_source: bool = False,
        dolby_vision_profile: int | None = None,
        preferred_host: str | None = None,
        replacing: str | None = None,
        source_size: tuple[int, int] | None = None,
    ) -> str:
        from streamarr.modules.transcoding.schemas.transcoding import (
            TranscodingSessionCreate,
        )
        from streamarr.modules.transcoding.services.transcoding_session import (
            get_transcoding_session_service,
        )

        prefs = await read_transcoding_settings(SettingsService(self.db))
        resolution = ffmpeg_size(resolution)
        codec = (
            "copy"
            if audio_only
            else ("hevc" if video_codec == "h265" else video_codec or "h264")
        )
        if (
            not audio_only
            and codec == "copy"
            and burn_subtitles
            and subtitle_stream_index is not None
        ):
            codec = "h264"
        # A client fallback or a subtitle burn can change the negotiated
        # encoder. Host rules can narrow the permitted set but never expand it.
        validate_codecs(prefs, codec, audio_codec or "aac")
        audio_stream_index = max(0, audio_stream_index or 0)
        if subtitle_stream_index is not None and subtitle_stream_index < 0:
            subtitle_stream_index = None
        hls = {
            "video_codec": codec,
            "audio_codec": audio_codec,
            "video_bitrate": video_bitrate,
            "audio_bitrate": audio_bitrate or "128k",
            "hls_time": prefs.get("hls_segment_duration") or hls_time,
            "thread_count": prefs.get("thread_count") or 0,
            "default_crf": prefs.get("default_crf"),
            "audio_only": audio_only,
            "start_position": start_position,
            "resolution": resolution,
            "audio_stream_index": audio_stream_index,
            "subtitle_stream_index": subtitle_stream_index,
            "burn_subtitles": burn_subtitles,
            "hdr_source": hdr_source,
        }
        if dolby_vision_profile is not None:
            hls["dolby_vision_profile"] = dolby_vision_profile
        session_service = get_transcoding_session_service()
        # Validate IDs and playback state before a runner can start writing.
        session = TranscodingSessionCreate(
            session_id=session_id,
            user_guid=uuid.UUID(str(user_guid)) if user_guid is not None else None,
            user_name=user_name,
            content_type=content_type,
            content_id=uuid.UUID(str(content_id)) if content_id else uuid.uuid4(),
            content_title=content_title,
            runtime_type="coordinator",
            video_codec=codec,
            audio_codec=audio_codec,
            video_bitrate=video_bitrate,
            audio_bitrate=audio_bitrate or "128k",
            resolution=resolution,
            source_size=source_size,
            start_position=start_position,
            input_path=str(input_path),
            hdr_source=hdr_source,
            dolby_vision_profile=dolby_vision_profile,
            audio_only=audio_only,
            audio_stream_index=audio_stream_index,
            subtitle_stream_index=subtitle_stream_index,
            burn_subtitles=burn_subtitles,
        )
        host, response = await runners.dispatch(
            "video",
            "jobs",
            {
                "input_path": str(input_path),
                "session_id": session_id,
                "content_id": str(session.content_id),
                "hls": hls,
                "image": prefs.get("ffmpeg_image"),
            },
            db=self.db,
            codec=codec,
            source_size=session.source_size,
            preferred=preferred_host,
            timeout_seconds=120,
        )
        job = response.json()
        task_id = remote_id(host, job)
        session.container_id = task_id
        session.runner_id = host.id
        session.gpu = job.get("gpu")
        try:
            await session_service.create_session(session, replacing=replacing)
        except BaseException:
            try:
                await self.terminate_task(task_id)
            except Exception:
                logger.warning(
                    "Failed to roll back unrecorded Coordinator job %s", task_id
                )
            raise
        return task_id

    async def start_optimization(
        self, path: str, session_id: str, spec: dict, source_size: tuple[int, int]
    ) -> str:
        """A low-priority file job. Never create a playback or accept FFmpeg arguments."""
        prefs = await read_transcoding_settings(SettingsService(self.db))
        codec = spec["video_codec"]
        validate_codecs(prefs, codec, "copy")
        node, response = await runners.dispatch(
            "video",
            "jobs",
            {
                "input_path": path,
                "session_id": session_id,
                "image": prefs.get("ffmpeg_image"),
                "optimize": {
                    **spec,
                    "default_crf": prefs.get("default_crf"),
                    "thread_count": prefs.get("thread_count") or 0,
                },
            },
            db=self.db,
            codec=codec,
            source_size=source_size,
            timeout_seconds=120,
        )
        return remote_id(node, response.json())

    async def start_trickplay_generation(
        self, input_path: str, session_id: str
    ) -> str | None:
        from streamarr.modules.playback.services import trickplay

        if await asyncio.to_thread(trickplay.is_complete, input_path):
            await asyncio.to_thread(trickplay.mark_used, input_path)
            return None
        key = await asyncio.to_thread(trickplay.cache_key, input_path)
        try:
            node, response = await runners.dispatch(
                "analysis",
                "jobs",
                {
                    "input_path": str(input_path),
                    "session_id": session_id,
                    "cache_key": key,
                },
                db=self.db,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 409:
                return None  # Another runner owns the shared cache lease.
            raise
        return remote_id(node, response.json())
