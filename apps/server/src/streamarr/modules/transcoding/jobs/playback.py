"""Playback worker domain helpers."""

from __future__ import annotations

import asyncio
import logging

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.redis_event import get_redis_event_service
from streamarr.modules.computing.services.computing import ComputingService
from streamarr.modules.computing.services.runners import PRIMARY
from streamarr.modules.playback.services.play import start_transcode_container
from streamarr.modules.transcoding.services.transcoding_session import (
    get_transcoding_session_service,
    hls_playlist_path,
)

logger = logging.getLogger(__name__)


async def _completed_manifest(session_id):
    """A runner may have restarted after it finished encoding."""

    def complete():
        try:
            with hls_playlist_path(session_id).open("rb") as playlist:
                playlist.seek(0, 2)
                playlist.seek(max(0, playlist.tell() - 128))
                return playlist.read().rstrip().endswith(b"#EXT-X-ENDLIST")
        except OSError:
            return False

    return await asyncio.to_thread(complete)


class TranscodeMonitorWorker:
    def __init__(self, max_retries: int) -> None:
        self.max_retries = max_retries

    async def monitor_active_transcodes(self) -> dict:
        logger.debug("Checking active transcoding sessions")
        try:
            session_service = get_transcoding_session_service()
            sessions = await session_service.get_all_sessions(active_only=True)
            if not sessions:
                return {"checked": 0, "restarted": 0, "failed": 0}

            result = await self._monitor_sessions(session_service, sessions)
            if result["restarted"] or result["failed"]:
                logger.info("Transcode monitor: %s", result)
            return result
        except Exception as exc:
            logger.error("Transcode monitor failed: %s", exc, exc_info=True)
            raise

    async def _monitor_sessions(self, session_service, sessions) -> dict:
        pending = [s for s in sessions if s.status not in ("completed", "failed")]
        if not pending:
            return {"checked": 0, "restarted": 0, "failed": 0, "completed": 0}
        checked = restarted = failed = completed = 0
        async with sessionmanager.session() as db:
            redis_service = get_redis_event_service()

            async def _publish(channel, event, data):
                await redis_service.publish(channel=channel, event=event, data=data)

            async with ComputingService(db) as computing_service:
                try:
                    owners = {s.runner_id or PRIMARY for s in pending}
                    jobs = await computing_service.list_tasks(owners=owners)
                    live = {job["task_id"]: job["status"] for job in jobs}
                except Exception as exc:
                    logger.warning(
                        "Cannot check transcode inventory (%s)", type(exc).__name__
                    )
                    return {"checked": 0, "restarted": 0, "failed": 0, "completed": 0}
                for session in pending:
                    checked += 1
                    task_status = live.get(session.container_id)
                    if task_status is None and await _completed_manifest(
                        session.session_id
                    ):
                        task_status = "completed"
                    if task_status in ("running", "pending"):
                        continue
                    if task_status == "completed":
                        # ffmpeg reached the end of the media and exited cleanly,
                        # so every segment is on disk and the player may well
                        # still be working through them. Restarting here
                        # re-encodes from position 0 over the very files the
                        # client is downloading - which shows up as the stream
                        # stalling every few minutes, plus a wasted GPU pass per
                        # cycle, forever.
                        await session_service.mark_completed(session.session_id)
                        completed += 1
                        continue

                    outcome = await session_service.recover_crashed_session(
                        session,
                        self.max_retries,
                        restart_fn=self._restart_fn(db),
                        publish_fn=_publish,
                    )
                    restarted += 1 if outcome == "restarted" else 0
                    failed += 1 if outcome == "failed" else 0
        return {
            "checked": checked,
            "restarted": restarted,
            "failed": failed,
            "completed": completed,
        }

    @staticmethod
    def _restart_fn(db):
        async def _restart(session):
            await start_transcode_container(
                db=db,
                input_path=session.input_path,
                hdr_source=session.hdr_source,
                dolby_vision_profile=session.dolby_vision_profile,
                source_size=session.source_size,
                preferred_host=session.runner_id,
                replacing=session.container_id,
                audio_only=session.audio_only,
                audio_stream_index=session.audio_stream_index,
                subtitle_stream_index=session.subtitle_stream_index,
                burn_subtitles=session.burn_subtitles,
                session_id=session.session_id,
                video_codec=session.video_codec,
                audio_codec=session.audio_codec,
                video_bitrate=session.video_bitrate,
                audio_bitrate=session.audio_bitrate,
                start_position=session.start_position or 0,
                resolution=session.resolution,
                user_guid=session.user_guid,
                user_name=session.user_name,
                content_type=session.content_type,
                content_id=session.content_id,
                content_title=session.content_title,
            )

        return _restart
