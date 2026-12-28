import logging
import time
from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.messaging.redis_event import get_redis_event_service
from streamarr.modules.admin.services.admin_playbacks import (
    history_entry,
    playback_changed,
    playback_ref,
)
from streamarr.modules.gaming.services import launchers
from streamarr.modules.gaming.services.coordinator import (
    get_session_record,
    monitored_sessions,
    release_session,
    stop_session,
)
from streamarr.modules.gaming.services.session_updates import queue_sync
from streamarr.modules.playback.schemas.activity import PlaybackSample
from streamarr.modules.playback.services.viewing_history import ViewingHistoryService
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)


async def admin_game_sessions(session: AsyncSession, current_user: User):
    if not current_user.is_superuser:
        raise HTTPException(403, "Administrator required")
    try:
        games = await monitored_sessions(str(current_user.guid))
    except Exception as exc:
        raise HTTPException(503, "Game monitoring unavailable") from exc
    if games:
        owners = {UUID(game["user_id"]) for game in games}
        users = await session.execute(
            select(
                User.guid, User.preferred_username, User.first_name, User.last_name
            ).where(User.guid.in_(owners))
        )
        names = {
            str(uid): login or f"{first} {last}".strip()
            for uid, login, first, last in users
        }
        for game in games:
            game["user_name"] = names.get(game["user_id"])
    return games


async def check_session_access(
    session_id, current_user, *, end=False, admin_owner=None
):
    if admin_owner is not None and not current_user.is_superuser:
        raise HTTPException(403, "Administrator required")
    try:
        record = await get_session_record(session_id)
    except Exception as exc:
        logger.warning("Failed to read coordinator session record: %s", exc)
        record = None
    # Fail closed: an unknown session (no Redis record) is treated as not
    # found rather than proxied to Coordinator, so ownership no longer depends
    # on Coordinator-side auth being active. Superusers may act on any session.
    if admin_owner is not None and record and record.get("user_id") != str(admin_owner):
        raise HTTPException(409, "Game owner changed")
    if (end and admin_owner is None) or not current_user.is_superuser:
        if record is None:
            raise HTTPException(status_code=404, detail="Session not found")
        if record.get("user_id") != str(current_user.guid):
            raise HTTPException(
                status_code=403, detail="Not authorized for this stream"
            )


async def session_changed(owner: UUID, *, sync_push: bool = False) -> None:
    await playback_changed()
    try:
        await get_redis_event_service().publish(
            channel=f"user:{owner}", event="game_sessions_changed", data={}
        )
    except Exception:
        logger.warning("Unable to publish game session change")
    if sync_push:
        await queue_sync(str(owner))


async def record_game_start(
    db: AsyncSession, session_id: str, owner: UUID, media_id: UUID
) -> None:
    """Announce every session, but only record catalog games in viewing history."""
    if not launchers.identify(media_id):
        try:
            await ViewingHistoryService(db).start_game(
                owner, media_id, playback_ref(session_id)
            )
        except Exception as exc:
            logger.warning("Failed to write game stream history: %s", exc)
    await session_changed(owner, sync_push=True)


async def checkpoint_game(
    db,
    session_id: str,
    record: dict,
    elapsed: int,
    *,
    leaving: bool,
    joining: bool = False,
    telemetry: PlaybackSample | None = None,
):
    """Keep the last confirmed duration even if the runner ends a disconnected game."""
    if not leaving and (not telemetry or (not joining and elapsed < 10)):
        return
    if launchers.identify(record.get("media_id")):
        return
    try:
        reference = playback_ref(session_id)
        # Devices report every 2.5 seconds. Coalesce writes across all of them.
        cache = await get_redis()
        key = f"streamarr:game-time:{reference}"
        if leaving and telemetry:
            # The last viewer left. A rapid resume needs a fresh baseline.
            await cache.delete(key)
        elif not leaving and not await cache.set(key, 1, nx=True, ex=30):
            return
        await ViewingHistoryService(db).save_game_time(
            UUID(record["user_id"]),
            UUID(record["media_id"]),
            reference,
            elapsed,
            telemetry=telemetry,
            event="stop" if leaving else "start" if joining else "progress",
        )
    except Exception as exc:
        await db.rollback()
        logger.warning("Failed to save game duration: %s", exc)


async def stop_game(
    session_id: str,
    db,
    current_user,
    *,
    end: bool,
    admin_owner: UUID | None = None,
    expected_parked: bool | None = None,
):
    await check_session_access(
        session_id, current_user, end=end, admin_owner=admin_owner
    )
    try:
        result = await stop_session(
            session_id,
            user_id=str(current_user.guid),
            admin=current_user.is_superuser and (not end or admin_owner is not None),
            end=end,
            expected_parked=expected_parked,
        )
    except Exception as exc:
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 409:
            raise HTTPException(409, "Game connection state changed") from exc
        logger.warning("Coordinator stop failed: %s", exc)
        raise HTTPException(
            status_code=502, detail="Failed to stop streaming session"
        ) from exc

    owner = admin_owner or current_user.guid
    await session_changed(owner, sync_push=True)
    if result.get("status") == "detached":
        return result

    from streamarr.modules.gaming.services.installs.access import release
    from streamarr.modules.watchparty.services.games import game_finished

    await release(db, session_id)
    await game_finished(db, session_id)
    from streamarr.modules.acquisition.services.stream_grants import (
        finish_reference,
        game_ref,
    )

    await finish_reference(db, owner, game_ref(session_id))
    # Release the Redis tracking entry and capture the start time so we
    # can record final play duration in viewing history.
    meta = None
    try:
        meta = await release_session(session_id)
    except Exception as exc:
        logger.warning("Failed to release coordinator session: %s", exc)

    if meta and meta.get("media_id") and meta.get("started_at"):
        try:
            elapsed = max(0, int(time.time() - float(meta["started_at"])))
            if meta.get("user_id"):
                owner = UUID(meta["user_id"])
            from streamarr.modules.media.models.media import MediaItem as GameItem

            launcher = launchers.identify(meta["media_id"])
            title = (
                launcher.title
                if launcher
                else await db.scalar(
                    select(GameItem.title).where(
                        GameItem.guid == UUID(meta["media_id"])
                    )
                )
            )
            db.add(
                history_entry(
                    owner, title, "admin" if admin_owner else "game_ended", elapsed
                )
            )
            if launcher:
                await db.commit()
            else:
                await ViewingHistoryService(db).save_game_time(
                    owner, UUID(meta["media_id"]), playback_ref(session_id), elapsed
                )
        except Exception as exc:
            logger.warning("Failed to update game stream history on stop: %s", exc)

    return result
