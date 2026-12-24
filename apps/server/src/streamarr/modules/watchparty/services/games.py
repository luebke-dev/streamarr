"""Authorize multiplayer through normal Watch Party membership.

The Coordinator owns all seat reservations. The database only binds one
explicitly shared game to one party. Never delegate a host credential.
"""

import logging
from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlalchemy import select, update

from streamarr.infrastructure.http.http import get_pinned_async_client, host_key
from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.services import coordinator
from streamarr.modules.watchparty.models.party import WatchParty, WatchPartyMember
from streamarr.modules.watchparty.services import events
from streamarr.modules.watchparty.services.access import (
    active_party,
    connected_member,
    playable_party,
)

logger = logging.getLogger(__name__)

GUEST_SCOPE = "coordinator:ws coordinator:guest"


async def host_room(db, room_id, owner, game, *, lock=False):
    """Only an empty room or a room prepared for this game can be linked."""
    query = select(WatchParty).where(
        WatchParty.guid == room_id,
        WatchParty.owner_id == owner,
        active_party(),
        WatchParty.game_session_id.is_(None),
        WatchParty.media_id.is_(None) | (WatchParty.media_id == game.guid),
    )
    if lock:
        query = query.with_for_update(of=WatchParty).execution_options(
            populate_existing=True
        )
    room = await db.scalar(query)
    if room is None:
        raise HTTPException(404, "No available game party")
    return room


async def _command(owner, session_id, room, action, member=None):
    """This internal route accepts only an owner token scoped to one session."""
    try:
        endpoint = await coordinator.session_endpoint(str(owner), session_id, "party")
        if not endpoint:
            raise HTTPException(404, "Session not found")
        url, headers = endpoint
        client = await get_pinned_async_client(host_key(url), runner=True)
        response = await client.post(
            url,
            headers=headers,
            json={
                "room": str(room),
                "action": action,
                **({"member": str(member)} if member else {}),
            },
            timeout=2.5,
            follow_redirects=False,
        )
        if response.status_code == 409:
            raise HTTPException(409, "No free player slot")
        if response.status_code == 404:
            raise HTTPException(404, "Session not found")
        response.raise_for_status()
        return response.json()
    except (
        httpx.HTTPError,
        TimeoutError,
        ValueError,
        OSError,
        runners.Unavailable,
    ) as exc:
        logger.warning("Party game host unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "Game host unavailable") from None


async def publish(db, room_id, owner, game, session_id) -> bool:
    """Recheck the party after boot. An unsuccessful share stays private."""
    try:
        room = await host_room(db, room_id, owner, game, lock=True)
        await _command(owner, session_id, room_id, "open")
        media_id, title = game.guid, game.title
        room.media_id = media_id
        room.media_title = title
        room.media_type = "game"
        room.game_session_id = session_id
        room.allow_control = False
        await db.commit()
    except HTTPException as exc:
        logger.info(
            "Started game privately because the party was unavailable (%d)",
            exc.status_code,
        )
        await db.rollback()
        return False
    await events.media_changed(room_id, owner, media_id, "game", title)
    return True


async def populate_controllers(room):
    """Add live pad assignments only when a member opens the party detail."""
    if not room.game_session_id:
        return
    try:
        state = await _command(
            room.owner_id, room.game_session_id, room.guid, "players"
        )
    except HTTPException:
        return
    if not isinstance(state, dict) or not isinstance(state.get("players"), dict):
        return
    for member in room.members:
        if not member.is_connected:
            continue
        if member.user_id == room.owner_id:
            member.controller = 1
        else:
            pad = state["players"].get(str(member.user_id))
            if type(pad) is int and 2 <= pad <= 4:
                member.controller = pad


async def claim(
    db, session_id: str, user_id: UUID, record: dict, node: runners.Host
) -> dict:
    """A signed, single-use guest ticket works only for the allocated pad."""
    try:
        owner_id = UUID(str(record["user_id"]))
        media_id = UUID(str(record["media_id"]))
    except (ValueError, KeyError):
        raise HTTPException(404, "Session not found") from None
    row = (
        await db.execute(
            select(WatchParty.guid, WatchParty.owner_id)
            .join(WatchPartyMember, WatchPartyMember.party_id == WatchParty.guid)
            .where(
                WatchParty.game_session_id == session_id,
                WatchParty.media_id == media_id,
                WatchParty.owner_id == owner_id,
                WatchParty.owner_id != user_id,
                WatchParty.media_type == "game",
                active_party(),
                connected_member(user_id),
                await playable_party(db, user_id),
            )
            # A kick can change only the member row while we wait on the room.
            # PostgreSQL must lock and recheck both before granting a seat.
            .with_for_update(of=(WatchParty.guid, WatchPartyMember.guid))
        )
    ).one_or_none()
    if not row:
        raise HTTPException(404, "Session not found")
    reservation = await _command(row.owner_id, session_id, row.guid, "grant", user_id)
    try:
        subject = str(UUID(reservation["ticket_id"]))
        controller = int(reservation["controller"])
        if not 2 <= controller <= 4:
            raise ValueError
        ticket = node.token(subject, GUEST_SCOPE, session_id=session_id, minutes=1)
    except (KeyError, ValueError, TypeError, runners.Unavailable):
        raise HTTPException(503, "Party controller unavailable") from None
    # Release the room lock before any optional external TURN negotiation.
    await db.commit()
    return {"ws_ticket": ticket, "controller": controller}


async def revoke(room_id, owner, session_id, member=None):
    """Drop inputs immediately. An offline host also expires unrenewed seats."""
    if not session_id:
        return
    try:
        await _command(
            owner, session_id, room_id, "release" if member else "close", member
        )
    except HTTPException as exc:
        logger.info("Game party disconnect deferred to expiry (%d)", exc.status_code)


async def keep_alive(db, room_id, owner, session_id, member):
    try:
        await _command(owner, session_id, room_id, "renew", member)
    except HTTPException as exc:
        if exc.status_code == 404:
            await game_finished(db, session_id)
            return False
        # A transient network failure should not dissolve the group.
        # The Coordinator will fail closed unless a fresh check succeeds.
    return True


async def game_finished(db, session_id):
    from datetime import UTC, datetime

    result = await db.execute(
        update(WatchParty)
        .where(
            WatchParty.game_session_id == session_id,
            WatchParty.is_active,
        )
        .values(is_active=False, ended_at=datetime.now(UTC))
    )
    if result.rowcount:
        await db.commit()
