"""Transcoding session service for managing streaming sessions in Redis."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import redis.asyncio as redis

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.storage import HLS_ROOT, HLS_SESSION_ID, hls_owner
from streamarr.modules.computing.services import runners
from streamarr.modules.computing.services.computing import collect_jobs, job_request
from streamarr.modules.transcoding.schemas.transcoding import (
    TranscodingSession,
    TranscodingSessionCreate,
    TranscodingSessionRead,
    TranscodingSessionsResponse,
)

logger = logging.getLogger(__name__)


def hls_playlist_path(session_id: str) -> Path:
    if not HLS_SESSION_ID.fullmatch(session_id):
        raise ValueError("Invalid transcode session ID")
    return HLS_ROOT / f"{session_id}.m3u8"


def _inspect_hls(session_id: str, *, read_playlist: bool) -> tuple[bool, int, int]:
    playlist = hls_playlist_path(session_id)
    count = sum(
        1
        for path in HLS_ROOT.glob(f"{session_id}_*.ts")
        if hls_owner(path) == session_id
    )
    if not read_playlist:
        return playlist.exists(), count, 0
    try:
        return True, count, playlist.read_text().count("#EXTINF:")
    except FileNotFoundError:
        return False, count, 0


async def hls_status(
    session_id: str, *, read_playlist: bool = False
) -> tuple[bool, int, int]:
    """Report playlist presence, available segments and optional manifest total."""
    return await asyncio.to_thread(
        _inspect_hls, session_id, read_playlist=read_playlist
    )


# Redis key prefix for transcoding sessions
REDIS_KEY_PREFIX = "streamarr:transcoding:session:"
REDIS_SESSIONS_SET = "streamarr:transcoding:sessions"


class TranscodingSessionService:
    """Service for managing transcoding sessions in Redis."""

    def __init__(self, client: redis.Redis | None = None):
        self._redis = client

    async def _get_redis(self) -> redis.Redis:
        return self._redis if self._redis is not None else await get_redis()

    def _get_session_key(self, session_id: str) -> str:
        """Get Redis key for a session."""
        return f"{REDIS_KEY_PREFIX}{session_id}"

    def _get_session_lock_key(self, session_id: str) -> str:
        """Get Redis key for the per-session write mutex."""
        return f"{REDIS_KEY_PREFIX}lock:{session_id}"

    @asynccontextmanager
    async def _session_lock(self, session_id: str, ttl: int = 5):
        """Serialize read-modify-write updates to a single session's JSON blob."""
        r = await self._get_redis()
        lock_key = self._get_session_lock_key(session_id)
        owner = uuid4().hex
        for _ in range(100):
            if await r.set(lock_key, owner, nx=True, ex=ttl):
                break
            await asyncio.sleep(0.02)
        else:
            raise TimeoutError("Timed out waiting for the playback session")
        try:
            yield
        finally:
            # Do not release a replacement lock after an expired lease.
            try:
                async with r.pipeline() as pipe:
                    await pipe.watch(lock_key)
                    if await pipe.get(lock_key) in (owner, owner.encode()):
                        pipe.multi()
                        pipe.delete(lock_key)
                        await pipe.execute()
            except Exception as exc:
                logger.debug("Session lock release failed for %s: %s", session_id, exc)

    def _get_quarantine_key(self, content_id: str) -> str:
        """Get Redis key for a quarantined content id."""
        return f"streamarr:transcoding:quarantine:{content_id}"

    async def quarantine_content(
        self, content_id: str, ttl_seconds: int = 600, reason: str = "repeated_failure"
    ) -> None:
        """Mark a ``content_id`` as un-transcodable for ``ttl_seconds``.

        Subsequent ``play_media``/``seek_media`` calls should reject quickly
        and avoid repeated FFmpeg work on the same bad input.
        """
        try:
            r = await self._get_redis()
            await r.set(self._get_quarantine_key(content_id), reason, ex=ttl_seconds)
            logger.warning(
                "Quarantined content %s for %ss (reason: %s)",
                content_id,
                ttl_seconds,
                reason,
            )
        except Exception as e:
            logger.warning("Failed to quarantine content %s: %s", content_id, e)

    async def is_quarantined(self, content_id: str) -> str | None:
        """Return the quarantine reason if ``content_id`` is currently blocked."""
        try:
            r = await self._get_redis()
            value = await r.get(self._get_quarantine_key(content_id))
            if value is None:
                return None
            return value.decode() if isinstance(value, bytes) else str(value)
        except Exception as e:
            logger.warning("Failed to check quarantine for %s: %s", content_id, e)
            return None

    async def create_session(
        self, session_data: TranscodingSessionCreate, *, replacing: str | None = None
    ) -> TranscodingSession:
        """Create a new transcoding session in Redis."""
        r = await self._get_redis()

        session = TranscodingSession.model_validate(
            session_data.model_dump(mode="json")
        )

        async with self._session_lock(session.session_id):
            previous = await self.get_session(session.session_id)
            if replacing is not None and (
                previous is None
                or previous.status != "restarting"
                or previous.container_id != replacing
            ):
                # A stop or seek won the race during the network round trip.
                # The caller rolls back the newly accepted job.
                raise runners.Unavailable("The original session is no longer active")
            if previous and previous.status == "restarting":
                session.started_at = previous.started_at
                session.retry_count = previous.retry_count
                session.last_retry_at = previous.last_retry_at
            pipe = r.pipeline()
            pipe.set(
                self._get_session_key(session.session_id),
                session.model_dump_json(),
                ex=7200,
            )
            pipe.sadd(REDIS_SESSIONS_SET, session.session_id)
            await pipe.execute()
        from streamarr.modules.admin.services.admin_playbacks import playback_changed

        await playback_changed()

        logger.info(
            "Created transcoding session: %s for %s %s",
            session.session_id,
            session.content_type,
            session.content_id,
        )

        return session

    async def get_session(self, session_id: str) -> TranscodingSession | None:
        """Get a transcoding session by ID."""
        r = await self._get_redis()

        session_key = self._get_session_key(session_id)
        session_data = await r.get(session_key)

        return self._decode(session_id, session_data)

    @staticmethod
    def _decode(session_id, data):
        if not data:
            return None
        try:
            return TranscodingSession.model_validate_json(data)
        except (ValueError, TypeError):
            logger.warning("Cannot read transcode session %s", session_id)
            return None

    async def get_session_logs(
        self,
        session: TranscodingSession,
        tail_lines: int = 100,
    ) -> str:
        """Ask the runner that actually started this job."""
        if not session.container_id:
            return "No job found for this session"
        try:
            job = await job_request(session.container_id)
            return "\n".join(
                job.get("logs", "").splitlines()[-max(1, min(500, tail_lines)) :]
            )
        except Exception:
            return "Runner logs unavailable"

    async def get_session_runtime_status(self, session: TranscodingSession) -> dict:
        if not session.container_id:
            return {}
        try:
            job = await job_request(session.container_id)
            return {
                "coordinator": {
                    "host": session.runner_id,
                    "status": job["status"],
                    "gpu": job.get("gpu"),
                }
            }
        except Exception:
            return {"coordinator_error": "Runner unavailable"}

    async def update_session_access(
        self, session_id: str, throttle_seconds: int = 60
    ) -> bool:
        """Update the last accessed time for a session.

        To avoid excessive Redis writes on every segment request, the update is
        throttled: if ``last_accessed_at`` was updated less than
        ``throttle_seconds`` ago the write is skipped.
        """
        session = await self.get_session(session_id)
        if not session:
            return False

        now = datetime.now(UTC)
        if throttle_seconds and session.last_accessed_at:
            elapsed = (now - session.last_accessed_at).total_seconds()
            if elapsed < throttle_seconds:
                return True  # Skip write, still considered successful

        async with self._session_lock(session_id):
            r = await self._get_redis()
            session = await self.get_session(session_id)
            if not session:
                return False

            session.last_accessed_at = datetime.now(UTC)

            session_key = self._get_session_key(session_id)
            session_data_json = json.dumps(session.to_redis_dict())

            # Refresh expiry (2h)
            await r.set(session_key, session_data_json, ex=7200)

        return True

    async def update_session_container(
        self, session_id: str, container_id: str
    ) -> bool:
        """Update the container ID for a session."""
        r = await self._get_redis()

        session = await self.get_session(session_id)
        if not session:
            return False

        session.container_id = container_id
        session.last_accessed_at = datetime.now(UTC)

        session_key = self._get_session_key(session_id)
        session_data_json = json.dumps(session.to_redis_dict())

        await r.set(session_key, session_data_json, ex=7200)

        return True

    async def get_all_sessions(
        self, active_only: bool = False
    ) -> list[TranscodingSession]:
        """Get all transcoding sessions."""
        r = await self._get_redis()

        session_ids = [
            sid.decode() if isinstance(sid, bytes) else sid
            for sid in await r.smembers(REDIS_SESSIONS_SET)
        ]
        sessions = []
        # Avoid one Redis round trip for every active viewer.
        for start in range(0, len(session_ids), 256):
            batch = session_ids[start : start + 256]
            rows = await r.mget([self._get_session_key(sid) for sid in batch])
            stale = []
            for sid, raw in zip(batch, rows, strict=True):
                session = self._decode(sid, raw)
                if session is None:
                    stale.append(sid)
                elif session.is_active or not active_only:
                    sessions.append(session)
            if stale:
                await r.srem(REDIS_SESSIONS_SET, *stale)

        # Sort by started_at descending
        sessions.sort(key=lambda s: s.started_at, reverse=True)

        return sessions

    async def get_sessions_with_status(
        self, active_only: bool = False, *, auto_cleanup: bool = True
    ) -> TranscodingSessionsResponse:
        """Join the Redis view with one execution snapshot from each runner."""
        sessions = await self.get_all_sessions(active_only=active_only)
        if not sessions:
            return self._response([])
        try:
            jobs, offline = await collect_jobs()
            statuses = {j["task_id"]: j["status"] for j in jobs}
            removed = (
                await self._prune(sessions, statuses, offline)
                if auto_cleanup
                else set()
            )
            response = self._response(
                [s for s in sessions if s.session_id not in removed]
            )
            for session in response.sessions:
                session.container_status = statuses.get(
                    session.container_id,
                    "unknown" if session.runner_id in offline else "not_found",
                )
        except Exception as exc:
            logger.warning("Failed to query media runners: %s", type(exc).__name__)
            response = self._response(sessions)
            for session in response.sessions:
                session.container_status = "unknown"

        for session in response.sessions:
            try:
                _, count, total = await hls_status(
                    session.session_id, read_playlist=True
                )
                session.transcoded_segments = count
                if total:
                    session.total_segments = total
                    session.transcode_progress = min(count / total, 1.0)
            except Exception as e:
                logger.debug(
                    "Failed to compute transcode progress for session %s: %s",
                    session.session_id,
                    e,
                )

        return response

    async def get_sessions_response(
        self, active_only: bool = False, auto_cleanup: bool = True
    ) -> TranscodingSessionsResponse:
        """Get sessions formatted as API response.

        Args:
            active_only: Only return active sessions
            auto_cleanup: Automatically clean up stale sessions before returning
        """
        # Auto-cleanup stale sessions (containers that are no longer running)
        if auto_cleanup:
            try:
                cleaned = await self.cleanup_stale_sessions()
                if cleaned > 0:
                    logger.info("Auto-cleaned %s stale sessions", cleaned)
            except Exception as e:
                logger.warning("Auto-cleanup failed: %s", e)

        sessions = await self.get_all_sessions(active_only=active_only)

        return self._response(sessions)

    @staticmethod
    def _response(sessions):
        session_reads = [TranscodingSessionRead.from_session(s) for s in sessions]
        active_count = sum(1 for s in sessions if s.is_active)

        return TranscodingSessionsResponse(
            sessions=session_reads,
            total=len(sessions),
            active_count=active_count,
        )

    async def get_user_sessions(self, user_guid: str) -> list[TranscodingSession]:
        """Get all sessions for a specific user."""
        all_sessions = await self.get_all_sessions()
        return [s for s in all_sessions if s.user_guid == user_guid]

    async def terminate_active_content_sessions(
        self,
        content_id: str,
        *,
        user_guid: str | None = None,
        exclude_session_id: str | None = None,
    ) -> list[dict]:
        """Terminate active sessions for a media item.

        Route each stop to its original host, including during draining.
        """
        sessions = await self.get_all_sessions(active_only=True)
        results = []
        for session in sessions:
            if session.content_id != content_id:
                continue
            if user_guid is not None and session.user_guid != user_guid:
                continue
            if exclude_session_id and session.session_id == exclude_session_id:
                continue
            results.append(await self.terminate_session(session.session_id))
        return results

    async def delete_session(self, session_id: str) -> bool:
        """Delete a session from Redis (does not stop container)."""
        r = await self._get_redis()

        session_key = self._get_session_key(session_id)

        pipe = r.pipeline()
        pipe.delete(session_key)
        pipe.srem(REDIS_SESSIONS_SET, session_id)
        await pipe.execute()

        from streamarr.modules.admin.services.admin_playbacks import playback_changed

        await playback_changed()
        logger.info("Deleted transcoding session: %s", session_id)

        return True

    async def increment_retry(
        self, session_id: str, *, expected: TranscodingSession | None = None
    ) -> int:
        """Claim this retry. A stale snapshot returns zero, a missing session -1."""
        async with self._session_lock(session_id):
            r = await self._get_redis()
            session = await self.get_session(session_id)
            if not session:
                return -1

            if expected and (
                session.container_id != expected.container_id
                or session.last_retry_at != expected.last_retry_at
                or session.status in ("completed", "failed")
            ):
                return 0
            session.retry_count += 1
            session.status = "restarting"
            session.last_accessed_at = datetime.now(UTC)
            session.last_retry_at = datetime.now(UTC)

            session_key = self._get_session_key(session_id)
            await r.set(session_key, json.dumps(session.to_redis_dict()), ex=7200)
            return session.retry_count

    async def mark_failed(self, session_id: str) -> bool:
        """Mark a session as failed."""
        r = await self._get_redis()
        session = await self.get_session(session_id)
        if not session:
            return False

        session.status = "failed"
        session.is_active = False
        session.last_accessed_at = datetime.now(UTC)

        session_key = self._get_session_key(session_id)
        await r.set(session_key, json.dumps(session.to_redis_dict()), ex=7200)

        # The sweep only looks at active sessions, so a failed one keeps its
        # segments on disk forever unless they are dropped here.
        from streamarr.modules.storage.services.storage_cleanup import (
            cleanup_session_temp_files,
        )

        await asyncio.to_thread(cleanup_session_temp_files, session_id)

        from streamarr.core.database import sessionmanager
        from streamarr.modules.admin.services.admin_playbacks import (
            history_entry,
            playback_changed,
        )

        try:
            async with sessionmanager.session() as db:
                db.add(
                    history_entry(
                        session.user_guid,
                        session.content_title,
                        "encoder_failed",
                        (session.last_accessed_at - session.started_at).total_seconds(),
                    )
                )
                await db.commit()
        except Exception:
            logger.warning("Could not record encoder failure")
        await playback_changed()
        logger.info("Marked session %s as failed", session_id)
        return True

    async def mark_completed(self, session_id: str) -> bool:
        """Mark a session whose transcode finished encoding the whole media.

        The player may still be reading the last segments. Keep the session
        active and stop the monitor from restarting this job.
        """
        r = await self._get_redis()
        session = await self.get_session(session_id)
        if not session:
            return False

        session.status = "completed"
        session.last_accessed_at = datetime.now(UTC)

        session_key = self._get_session_key(session_id)
        await r.set(session_key, json.dumps(session.to_redis_dict()), ex=7200)

        logger.info("Marked session %s as completed (transcode finished)", session_id)
        return True

    async def mark_active(
        self, session_id: str, container_id: str | None = None
    ) -> bool:
        """Mark a session as active again (after successful restart)."""
        r = await self._get_redis()
        session = await self.get_session(session_id)
        if not session:
            return False

        session.status = "active"
        session.is_active = True
        session.last_accessed_at = datetime.now(UTC)
        if container_id:
            session.container_id = container_id

        session_key = self._get_session_key(session_id)
        await r.set(session_key, json.dumps(session.to_redis_dict()), ex=7200)
        return True

    async def terminate_session(self, session_id: str) -> dict:
        """Terminate a transcoding session by stopping its container/job and removing from Redis."""
        session = await self.get_session(session_id)

        if not session:
            return {"success": False, "missing": True, "message": "Session not found"}

        result = {
            "success": True,
            "session_id": session_id,
            "container_stopped": False,
            "job_deleted": False,
        }

        if session.container_id and session.runtime_type == "coordinator":
            try:
                await job_request(session.container_id, "DELETE")
                result["container_stopped"] = True
            except Exception:
                # A disconnected runner might still be writing to the shared
                # volume. Preserve the session so stop/cleanup can be retried.
                result.update(success=False, container_error="Runner unavailable")
                return result

        async with self._session_lock(session_id):
            current = await self.get_session(session_id)
            if current and current.container_id != session.container_id:
                result.update(success=False, container_error="Session owner changed")
                return result
            await self.delete_session(session_id)

        # Release segments now. The periodic sweep also repairs interrupted stops.
        from streamarr.modules.storage.services.storage_cleanup import (
            cleanup_session_temp_files,
        )

        temp_result = await asyncio.to_thread(cleanup_session_temp_files, session_id)
        result["temp_files_deleted"] = temp_result["deleted"]
        if temp_result["errors"]:
            result["temp_errors"] = temp_result["errors"]

        return result

    async def recover_crashed_session(
        self,
        session: "TranscodingSession",
        max_retries: int,
        *,
        restart_fn=None,
        publish_fn=None,
    ) -> str:
        """Attempt to recover a crashed transcoding session.

        Handles the full recovery flow:
        - If retries are exhausted, marks as failed and publishes a
          ``transcode_failed`` event.
        - Otherwise, calls ``restart_fn`` to re-create the container and
          publishes a ``transcode_restarting`` event.

        Args:
            session: The transcoding session to recover.
            max_retries: Maximum number of restart attempts.
            restart_fn: Async callable that restarts the transcode
                container.  Signature::

                    async def restart_fn(session) -> None

            publish_fn: Optional async callable to publish WebSocket events.
                Signature::

                    async def publish_fn(channel, event, data) -> None

        Returns:
            ``"failed"`` if retries are exhausted or the restart itself
            raised, ``"restarted"`` on success, or ``"skipped"`` when no
            action was needed.
        """
        # Exponential backoff between restart attempts: never restart faster
        # than the schedule below, regardless of how often the monitor runs.
        # This prevents busy-loop restarts when ffmpeg fails immediately.
        if session.last_retry_at is not None:
            # 30s after first retry, 2min after second, 8min after third, ...
            min_wait = 30 * (4 ** max(session.retry_count - 1, 0))
            elapsed = (datetime.now(UTC) - session.last_retry_at).total_seconds()
            if elapsed < min_wait:
                logger.debug(
                    "Backoff active for session %s: waited %.0fs of %ss",
                    session.session_id,
                    elapsed,
                    min_wait,
                )
                return "skipped"

        logger.warning(
            "Transcode container stopped for session %s (retry %s/%s)",
            session.session_id,
            session.retry_count,
            max_retries,
        )

        if session.retry_count >= max_retries:
            await self.mark_failed(session.session_id)
            await self.quarantine_content(
                session.content_id, ttl_seconds=600, reason="container_crashed"
            )

            if session.user_guid and publish_fn:
                try:
                    await publish_fn(
                        channel=f"user:{session.user_guid}",
                        event="transcode_failed",
                        data={
                            "session_id": session.session_id,
                            "content_id": session.content_id,
                            "content_title": session.content_title,
                            "error": "container_crashed",
                            "retries_exhausted": True,
                        },
                    )
                except Exception as e:
                    logger.warning("Failed to publish transcode_failed event: %s", e)

            return "failed"

        retry_count = await self.increment_retry(session.session_id, expected=session)
        if retry_count == 0:
            return "skipped"
        if retry_count < 0:
            return "failed"
        logger.info(
            "Restarting transcode for session %s (attempt %s/%s)",
            session.session_id,
            retry_count,
            max_retries,
        )

        try:
            if restart_fn:
                await restart_fn(session)

            await self.mark_active(session.session_id)

            if session.user_guid and publish_fn:
                try:
                    await publish_fn(
                        channel=f"user:{session.user_guid}",
                        event="transcode_restarting",
                        data={
                            "session_id": session.session_id,
                            "content_id": session.content_id,
                            "content_title": session.content_title,
                            "retry_count": retry_count,
                            "max_retries": max_retries,
                        },
                    )
                except Exception as e:
                    logger.warning(
                        "Failed to publish transcode_restarting event: %s", e
                    )

            logger.info("Successfully restarted transcode for %s", session.session_id)
            return "restarted"

        except runners.Unavailable:
            # Lost connectivity or an occupied storage lease is not a bad file.
            async with self._session_lock(session.session_id):
                current = await self.get_session(session.session_id)
                if (
                    current
                    and current.status == "restarting"
                    and current.retry_count == retry_count
                ):
                    current.retry_count = max(0, retry_count - 1)
                    current.last_accessed_at = session.last_accessed_at
                    r = await self._get_redis()
                    await r.set(
                        self._get_session_key(session.session_id),
                        current.model_dump_json(),
                        xx=True,
                        keepttl=True,
                    )
            return "skipped"
        except Exception as e:
            logger.error(
                "Failed to restart transcode for %s: %s",
                session.session_id,
                e,
                exc_info=True,
            )
            if retry_count >= max_retries:
                await self.mark_failed(session.session_id)
                await self.quarantine_content(
                    session.content_id,
                    ttl_seconds=600,
                    reason="restart_failed",
                )
            return "failed"

    async def cleanup_stale_sessions(self) -> int:
        """Only prune stopped jobs last seen more than five minutes ago."""
        sessions = await self.get_all_sessions()
        if not sessions:
            return 0
        try:
            jobs, offline = await collect_jobs()
            statuses = {j["task_id"]: j["status"] for j in jobs}
            return len(await self._prune(sessions, statuses, offline))
        except Exception as exc:
            logger.warning("Unable to clean media sessions: %s", type(exc).__name__)
            return 0

    async def _prune(self, sessions, statuses, offline) -> set[str]:
        from streamarr.modules.storage.services.storage_cleanup import (
            cleanup_session_temp_files,
        )

        removed = set()
        now = datetime.now(UTC)
        for session in sessions:
            if not session.is_active or session.runner_id in offline:
                continue
            if statuses.get(session.container_id) in {"running", "pending"}:
                continue
            if (now - session.last_accessed_at).total_seconds() < 300:
                continue
            # Recheck after the network round trip to avoid racing a seek or recovery.
            async with self._session_lock(session.session_id):
                current = await self.get_session(session.session_id)
                if (
                    current is None
                    or current.container_id != session.container_id
                    or current.last_accessed_at != session.last_accessed_at
                ):
                    continue
                await self.delete_session(session.session_id)
                removed.add(session.session_id)
            await asyncio.to_thread(cleanup_session_temp_files, session.session_id)
        return removed


# Global service instance
_session_service: TranscodingSessionService | None = None


def get_transcoding_session_service() -> TranscodingSessionService:
    """Get the global transcoding session service instance."""
    global _session_service
    if _session_service is None:
        _session_service = TranscodingSessionService()
    return _session_service
