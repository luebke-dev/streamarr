"""A short-lived invitation for one personal game on a shared display.

The player approves a specific title and screen from their own signed-in device.
The screen only gets the usual one-use, pad-only guest ticket. No account or
owner token is exchanged, even when both devices use the same local network.
"""

import hashlib
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.services import coordinator, launchers
from streamarr.modules.link.services.cloud import game_ice
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.media.services.media_access import get_visible_media_item
from streamarr.modules.watchparty.models.party import generate_session_code
from streamarr.modules.watchparty.services import games
from streamarr.modules.watchparty.services.access import party_viewer

PENDING_SECONDS = 180
# Shorter than the Coordinator's 35s grant. A dead screen can't renew later.
SCREEN_SECONDS = 30


class ScreenRequest(BaseModel):
    media_id: UUID
    slot: int = Field(ge=2, le=4)


class Lookup(BaseModel):
    code: str = Field(pattern=r"^[A-HJ-NP-Z2-9]{8}$")


class Pairing(Lookup):
    room: UUID


class Display(Pairing):
    action: Literal["poll", "ticket", "heartbeat", "close"]


class _Grant(ScreenRequest):
    room: UUID
    screen: UUID
    owner: UUID | None = None
    session: str | None = None


def _key(code: str) -> str:
    return "streamarr:couch:" + hashlib.sha256(code.encode("ascii")).hexdigest()


def _missing() -> HTTPException:
    return HTTPException(404, "Couch Play invitation unavailable")


async def _game(db, media_id, user, permissions):
    if (
        not permissions
        or permissions.max_game_streams <= 0
        or launchers.identify(media_id)
    ):
        raise _missing()
    game = await get_visible_media_item(db, media_id, user, permissions)
    if game.media_type != MediaType.GAMES:
        raise _missing()
    return game


async def _participant(db, media_id, user_id):
    try:
        user, permissions = await party_viewer(db, user_id)
    except ValueError:
        raise _missing() from None
    await _game(db, media_id, user, permissions)
    return user


async def create(db, data: ScreenRequest, user, permissions):
    await _game(db, data.media_id, user, permissions)
    grant = _Grant(**data.model_dump(), room=uuid4(), screen=user.guid)
    redis = await get_redis()
    for _ in range(3):
        code = generate_session_code()
        if await redis.set(
            _key(code), grant.model_dump_json(), nx=True, ex=PENDING_SECONDS
        ):
            return {"code": code, "room": grant.room, "expires_in": PENDING_SECONDS}
    raise HTTPException(503, "Unable to allocate a Couch Play invitation")


async def _read(data: Lookup):
    raw = await (await get_redis()).get(_key(data.code))
    if not raw:
        raise _missing()
    grant = _Grant.model_validate_json(raw)
    if isinstance(data, Pairing) and grant.room != data.room:
        raise _missing()
    return grant


# Only the version just authorized may be reserved, attached, renewed or
# closed. Concurrent approvals and a close during launch cannot resurrect it.
_COMPARE = """
if redis.call("GET", KEYS[1]) ~= ARGV[1] then return 0 end
if ARGV[2] == '' then return redis.call("DEL", KEYS[1]) end
redis.call("SET", KEYS[1], ARGV[2], "EX", ARGV[3])
return 1
"""


async def _swap(code, old: _Grant, new: _Grant | None, seconds=SCREEN_SECONDS):
    redis = await get_redis()
    return await redis.eval(
        _COMPARE,
        1,
        _key(code),
        old.model_dump_json(),
        new.model_dump_json() if new else "",
        seconds,
    )


async def _invitation(db, data: Lookup, user, permissions):
    grant = await _read(data)
    if grant.owner or grant.screen == user.guid:
        raise _missing()
    game = await _game(db, grant.media_id, user, permissions)
    screen = await _participant(db, grant.media_id, grant.screen)
    return grant, game, screen


async def preview(db, data: Lookup, user, permissions):
    grant, game, screen = await _invitation(db, data, user, permissions)
    return {
        "room": grant.room,
        "title": game.title,
        "slot": grant.slot,
        "screen": screen.first_name,
    }


async def reserve(db, data: Pairing, user, permissions):
    grant, _, _ = await _invitation(db, data, user, permissions)
    reserved = grant.model_copy(update={"owner": user.guid})
    if not await _swap(data.code, grant, reserved, PENDING_SECONDS):
        raise _missing()
    return reserved


async def attach(data: Pairing, grant: _Grant, session: str):
    await games.command(grant.owner, session, grant.room, "lend", grant.screen)
    ready = grant.model_copy(update={"session": session})
    if not await _swap(data.code, grant, ready):
        await games.revoke(grant.room, grant.owner, session)
        raise _missing()


async def cancel(data: Pairing, grant: _Grant):
    await _swap(data.code, grant, None)


async def close(data: Display, grant: _Grant):
    if await _swap(data.code, grant, None) and grant.owner and grant.session:
        await games.revoke(grant.room, grant.owner, grant.session)


async def display(db, data: Display, user, permissions, *, via_link: bool):
    grant = await _read(data)
    if grant.screen != user.guid:
        raise _missing()
    if data.action == "close":
        await close(data, grant)
        return {"status": "closed"}
    if not grant.owner or not grant.session:
        return {"status": "starting" if grant.owner else "pending"}

    sid, owner = grant.session, grant.owner
    try:
        await _game(db, grant.media_id, user, permissions)
        await _participant(db, grant.media_id, owner)
        record = await coordinator.get_session_record(sid)
        if (
            not record
            or record.get("user_id") != str(owner)
            or record.get("media_id") != str(grant.media_id)
        ):
            raise _missing()
    except HTTPException:
        await close(data, grant)
        raise
    if data.action == "poll":
        return {"status": "ready"}

    if data.action == "heartbeat":
        result = await games.command(owner, sid, grant.room, "renew", grant.screen)
        if result.get("controller") != 1:
            raise HTTPException(409, "Display disconnected")
        reply: dict[str, object] = {"status": "connected"}
    else:
        try:
            node = await coordinator.session_host(sid, record)
        except runners.Unavailable:
            raise HTTPException(503, "Game runner unavailable") from None
        ice = await game_ice(str(owner), sid, None, via_link=via_link)
        ticket = await games.command(owner, sid, grant.room, "watch", grant.screen)
        reply = {
            "status": "ready",
            "session_id": sid,
            "websocket_url": coordinator.session_websocket_url(sid, node.id),
            "ice_servers": ice or [],
            **games.viewer_ticket(ticket, node, sid, (1,)),
        }
    if not await _swap(data.code, grant, grant):
        await games.revoke(grant.room, owner, sid)
        raise _missing()
    return reply
