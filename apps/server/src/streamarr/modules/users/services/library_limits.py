"""Enforce library policies on connected players, independently of client clocks."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from datetime import UTC, datetime
from math import ceil
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.messaging.tick_lock import tick_lock
from streamarr.infrastructure.messaging.websocket import get_websocket_manager
from streamarr.modules.acquisition.models.media_watch import StreamAccessRequest
from streamarr.modules.acquisition.services import stream_grants
from streamarr.modules.acquisition.services.stream_requests import eligible, state
from streamarr.modules.gaming.services import coordinator, launchers, session_control
from streamarr.modules.gaming.services.game_offerings import platform_allowed
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.media_access import (
    library_for_media_type,
    require_media_play_access,
)
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions
from streamarr.modules.users.services import library_sessions as live
from streamarr.modules.users.services.library_time import effective_times
from streamarr.modules.users.services.library_usage import (
    Interval,
    as_utc,
    prune_usage,
    read_times,
    record_usage,
)
from streamarr.modules.users.services.permission import PermissionService
from streamarr.modules.watchparty.services import games

logger = logging.getLogger(__name__)
POLL = 3
PREFIX = "streamarr:library-time:"


def observed_interval(
    sessions: list[live.Session], now: datetime, previous: dict
) -> Interval | None:
    """Union simultaneous players, excluding pauses, parked games and gaps.

    The short Redis cursor survives API failover. The durable ledger contains
    only account, library and wall time, so clearing history cannot reset it.
    """
    oldest = now.timestamp()
    last = previous.get("at", oldest - POLL)
    if not oldest - live.FRESH <= last <= oldest:
        last = oldest - POLL
    for session in sessions:
        if session.parked:
            continue
        start = last
        if session.since is not None:
            start = max(start, session.since)
        if session.played is not None:
            before = previous.get("games", {}).get(session.game)
            delta = session.played if before is None else session.played - before
            start = max(last, now.timestamp() - max(0, delta))
        oldest = min(oldest, start)
    if oldest >= now.timestamp():
        return None
    return datetime.fromtimestamp(oldest, UTC), now


async def _charge(
    db: AsyncSession,
    cache,
    p: EffectivePermissions,
    sessions: dict[str, list[live.Session]],
    now: datetime,
) -> None:
    timed = [
        key
        for key, status in p.library_time.items()
        if status.budgets and key in sessions
    ]
    if not timed:
        return
    intervals: dict[str, Interval] = {}
    cursors = {}
    for key in timed:
        name = f"{PREFIX}sample:{p.user_id}:{key}"
        previous = json.loads(await cache.get(name) or "{}")
        current = sessions[key]
        interval = observed_interval(current, now, previous)
        if interval:
            intervals[key] = interval
        cursors[name] = json.dumps(
            {
                "at": now.timestamp(),
                "games": {
                    s.game: s.played for s in current if s.game and s.played is not None
                },
            }
        )
    if intervals:
        await record_usage(db, p.user_id, intervals)
        await db.commit()
        p.library_time = await read_times(
            db, p.user_id, effective_times(p.rule_sources), now
        )
    for name, cursor in cursors.items():
        await cache.set(name, cursor, ex=live.FRESH)


def _grant(session: live.Session, entries: list[StreamAccessRequest]):
    for entry in entries:
        if entry.media_item_guid != session.media:
            continue
        if entry.stream_ref == session.reference:
            return entry
        # A book or audio device can report before its first HTTP progress
        # report. The token gate still requires the exact stream reference.
        if (
            session.reference == "media:"
            and entry.stream_ref
            and entry.stream_ref.startswith("media:")
            and (entry.device_guid is None or session.device == entry.device_guid)
        ):
            return entry
    return None


def _remaining(
    user,
    p: EffectivePermissions,
    item: MediaItem | None,
    key: str,
    session: live.Session,
    grants: list[StreamAccessRequest],
    now: datetime,
) -> int | None:
    if (
        not user.is_active
        or not p.access_schedule_active
        or key not in p.allowed_libraries
    ):
        return 0
    if key == "games" and (
        not p.max_game_streams
        or session.party
        and not p.party_join
        or not platform_allowed(p, session.platform)
    ):
        return 0
    clock = p.library_time.get(key)
    remaining = clock.remaining_seconds if clock else None
    if item is None:
        return (
            remaining
            if p.game_launchers_enabled and launchers.identify(session.media)
            else 0
        )
    grant = _grant(session, grants)
    if (
        grant
        and not session.party
        and state(grant, now) in ("active", "starting")
        and eligible(user, p, item)
    ):
        p = stream_grants.exception(p, item.guid)
        seconds = max(0, ceil((as_utc(grant.expires_at) - now).total_seconds()))
        remaining = seconds if remaining is None else min(remaining, seconds)
    try:
        require_media_play_access(user, p, item)
    except HTTPException:
        return 0
    return remaining


async def _stop(db, user, session: live.Session) -> None:
    if session.party:
        await games.revoke(session.party, session.host, session.game, user.guid)
    elif session.companion and session.game:
        await coordinator.request_companion_stop(
            session.game, session.companion, str(session.media)
        )
    elif session.game:
        await session_control.stop_game(
            session.game, db, user, end=True, expected_parked=False
        )
    elif session.device_id:
        await get_websocket_manager().send_remote_control_command(
            user_id=str(user.guid),
            target_device_id=session.device_id,
            command="stop",
            payload={"expected_media_guid": str(session.media)},
            source_channel="library_limit",
        )


async def _notice(cache, owner: UUID, library: str, seconds: int) -> None:
    if seconds > 300:
        return
    bucket = next(limit for limit in (0, 10, 60, 300) if seconds <= limit)
    if await cache.set(
        f"{PREFIX}notice:{owner}:{library}:{bucket}", 1, nx=True, ex=max(30, bucket)
    ):
        await get_websocket_manager().broadcast_to_resource(
            "user",
            str(owner),
            "library_time",
            {"library": library, "remaining_seconds": seconds},
        )


async def enforce_account(
    db: AsyncSession, cache, owner: UUID, sessions: list[live.Session], now: datetime
) -> None:
    user = await db.get(User, owner)
    if not user or user.is_superuser:
        return
    p = await PermissionService(db).resolve_user_permissions(owner)
    items = {
        item.guid: item
        for item in await db.scalars(
            select(MediaItem).where(MediaItem.guid.in_({s.media for s in sessions}))
        )
    }
    libraries: dict[str, list[live.Session]] = defaultdict(list)
    for row in sessions:
        item = items.get(row.media)
        key = library_for_media_type(item.media_type) if item else None
        if not key and row.game and not row.companion and launchers.identify(row.media):
            key = "games"
        if key:
            libraries[key].append(row)
    await _charge(db, cache, p, libraries, now)
    grants = (
        list(
            await db.scalars(
                select(StreamAccessRequest).where(
                    StreamAccessRequest.user_guid == owner,
                    StreamAccessRequest.media_item_guid.in_(items.keys()),
                    StreamAccessRequest.status.in_(("active", "starting")),
                )
            )
        )
        if p.request_access and items
        else []
    )
    for key, rows in libraries.items():
        for session in rows:
            if session.parked:
                continue
            seconds = _remaining(
                user, p, items.get(session.media), key, session, grants, now
            )
            if seconds is None:
                continue
            if seconds == 0:
                try:
                    await _stop(db, user, session)
                except HTTPException as error:
                    logger.debug(
                        "Player changed during time check (%s)", error.status_code
                    )
            await _notice(cache, owner, key, seconds)


async def check_players(cache) -> None:
    now = datetime.now(UTC)
    async with sessionmanager.session() as db:
        if not await cache.exists(PREFIX + "pruned"):
            await prune_usage(db, now)
            await db.commit()
            await cache.set(PREFIX + "pruned", 1, ex=86400)
        users = await live.restricted_users(db)
        if not users:
            return
        sessions = await live.active_media(db, users, now)
        sessions.extend(await live.active_games(db, users))
    by_owner = defaultdict(list)
    for session in sessions:
        by_owner[session.user].append(session)
    for owner, rows in by_owner.items():
        try:
            async with sessionmanager.session() as db:
                await enforce_account(db, cache, owner, rows, datetime.now(UTC))
        except Exception:
            logger.exception("Could not check active library usage")


async def supervise() -> None:
    """One sampler for all API replicas. No scheduled task per account."""
    while True:
        try:
            cache = await get_redis()
            async with tick_lock(
                PREFIX + "sampler", ttl=15, client=cache, renew=True
            ) as acquired:
                if acquired and await cache.set(PREFIX + "tick", 1, nx=True, ex=POLL):
                    await check_players(cache)
        except Exception:
            logger.exception("Library time sample failed")
        await asyncio.sleep(POLL)
