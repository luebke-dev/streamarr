"""Authorize multiplayer through ordinary party membership.

The Coordinator owns all seat reservations. The database only binds one
explicitly shared game to one party. Never delegate a host credential.
"""

import logging
from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlalchemy import or_, select, update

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


async def host_room(db, room_id, owner, *, lock=False):
    """The host or a member with playback control can start the shared game."""
    query = (
        select(WatchParty)
        .join(WatchPartyMember, WatchPartyMember.party_id == WatchParty.guid)
        .where(
            WatchParty.guid == room_id,
            or_(WatchParty.owner_id == owner, WatchParty.allow_control),
            connected_member(owner),
            active_party(),
            await playable_party(db, owner),
            WatchParty.game_session_id.is_(None),
        )
    )
    if lock:
        query = query.with_for_update(
            of=(WatchParty.guid, WatchPartyMember.guid)
        ).execution_options(populate_existing=True)
    room = await db.scalar(query)
    if room is None:
        raise HTTPException(404, "No available game party")
    return room


async def command(owner, session_id, room, action, member=None, *, target=None):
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
                **({"target": str(target)} if target else {}),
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
        room = await host_room(db, room_id, owner, lock=True)
        result = await command(owner, session_id, room_id, "open")
        # A concurrent mode edit cannot change the hardware of a running game.
        room.game_mode = "single" if result.get("controllers") == 1 else "multi"
        room.game_host_id = owner
        room.current_time = 0
        room.is_playing = False
        room.playback_rate = 1
        media_id, title = game.guid, game.title
        room.media_id = media_id
        room.media_title = title
        room.media_type = "game"
        room.game_session_id = session_id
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
    """Keep spectators separate from the controller assignments."""
    if not room.game_session_id or not room.game_host_id:
        return
    try:
        state = await command(
            room.game_host_id, room.game_session_id, room.guid, "players"
        )
    except HTTPException:
        return
    if not isinstance(state, dict) or not isinstance(state.get("players"), dict):
        return
    players = state["players"]
    viewers = set(state.get("viewers", []))
    pads = 1 if room.game_mode == "single" else 4
    for member in room.members:
        if not member.is_connected:
            continue
        if member.user_id == room.game_host_id:
            member.watching = True
            if 1 not in players.values():
                member.controller = 1
        else:
            member.watching = str(member.user_id) in viewers
            pad = players.get(str(member.user_id))
            if type(pad) is int and (pad == 1 if pads == 1 else 2 <= pad <= pads):
                member.controller = pad
    room.controllers_available = max(0, pads - 1 - len(players))


async def member_room(
    db, session_id, user_id, *, room_id=None, owner_id=None, media_id=None
):
    """Recheck visibility and lock the membership and room against concurrent kicks."""
    query = (
        select(WatchParty.guid, WatchParty.game_host_id, WatchParty.game_mode)
        .join(WatchPartyMember, WatchPartyMember.party_id == WatchParty.guid)
        .where(
            WatchParty.game_session_id == session_id,
            WatchParty.game_host_id.is_not(None),
            WatchParty.media_type == "game",
            active_party(),
            connected_member(user_id),
            await playable_party(db, user_id),
        )
        .with_for_update(of=(WatchParty.guid, WatchPartyMember.guid))
    )
    if room_id is not None:
        query = query.where(WatchParty.guid == room_id)
    if owner_id is not None:
        query = query.where(
            WatchParty.media_id == media_id,
            WatchParty.game_host_id == owner_id,
            WatchParty.game_host_id != user_id,
        )
    row = (await db.execute(query)).one_or_none()
    if not row:
        raise HTTPException(404, "Session not found")
    return row


async def change_controller(db, room_id, user_id, data):
    """Derive the actor from the login, never a caller-provided controller number."""
    sid = data.game_session_id
    row = await member_room(db, sid, user_id, room_id=room_id)
    owner = row.game_host_id
    actor = None if user_id == owner else user_id
    if (actor is None and (row.game_mode != "single" or data.action == "unclaim")) or (
        data.action == "pass" and row.game_mode != "single"
    ):
        raise HTTPException(409, "This controller cannot be reassigned")
    target = data.target
    if target:
        if target == user_id:
            raise HTTPException(400, "Select another player")
        try:
            await member_room(db, sid, target, room_id=room_id)
        except ValueError:
            raise HTTPException(404, "Session not found") from None
    await command(
        owner,
        sid,
        room_id,
        data.action,
        actor,
        target=None if target == owner else target,
    )
    await db.commit()
    await events.roster_changed(room_id)


def viewer_ticket(reservation, node, session_id, allowed):
    try:
        subject = str(UUID(reservation["ticket_id"]))
        controller = reservation["controller"]
        if type(controller) is not int or controller not in allowed:
            raise ValueError
        ticket = node.token(subject, GUEST_SCOPE, session_id=session_id, minutes=1)
    except (KeyError, ValueError, TypeError, runners.Unavailable):
        raise HTTPException(503, "Party viewer unavailable") from None
    # Zero identifies a genuine guest ticket with no input capability. The
    # absence of this field is reserved for ordinary owner credentials.
    return {"ws_ticket": ticket, "controller": controller}


async def watch(
    db, session_id: str, user_id: UUID, record: dict, node: runners.Host
) -> dict:
    """Every new peer starts as a spectator. A reconnect can retain its pad."""
    try:
        owner_id = UUID(str(record["user_id"]))
        media_id = UUID(str(record["media_id"]))
    except (ValueError, KeyError):
        raise HTTPException(404, "Session not found") from None
    row = await member_room(
        db, session_id, user_id, owner_id=owner_id, media_id=media_id
    )
    reservation = await command(owner_id, session_id, row.guid, "watch", user_id)
    allowed = (0, 1) if row.game_mode == "single" else (0, 2, 3, 4)
    result = viewer_ticket(reservation, node, session_id, allowed)
    await db.commit()
    return result


async def depart(db, room_id, owner, session_id, member):
    if not session_id:
        return
    if owner == member:
        await revoke(room_id, owner, session_id)
        await game_finished(db, session_id)
    else:
        await revoke(room_id, owner, session_id, member)
        await events.roster_changed(room_id)


async def revoke(room_id, owner, session_id, member=None):
    """Drop inputs immediately. An offline host also expires unrenewed seats."""
    if not session_id:
        return
    try:
        await command(
            owner, session_id, room_id, "release" if member else "close", member
        )
    except HTTPException as exc:
        logger.info("Game party disconnect deferred to expiry (%d)", exc.status_code)


async def keep_alive(db, room_id, owner, session_id, member):
    try:
        await command(owner, session_id, room_id, "renew", member)
    except HTTPException as exc:
        if exc.status_code == 404:
            await game_finished(db, session_id)
            return False
        # A transient network failure should not dissolve the group.
        # The Coordinator will fail closed unless a fresh check succeeds.
    return True


async def game_finished(db, session_id):
    """Finish the game, keeping the group intact for its next activity."""
    room_id = await db.scalar(
        update(WatchParty)
        .where(WatchParty.game_session_id == session_id, WatchParty.is_active)
        .values(
            game_session_id=None,
            game_host_id=None,
            media_id=None,
            media_type=None,
            media_title=None,
            current_time=0,
            is_playing=False,
        )
        .returning(WatchParty.guid)
    )
    if room_id:
        await db.commit()
        await events.roster_changed(room_id)
