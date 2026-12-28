"""A short-lived invitation for one personal game on a shared display.

The player approves a specific title and screen from their own signed-in device.
The screen only gets the usual one-use, pad-only guest ticket. No account or
owner token is exchanged, even when both devices use the same local network.
"""

import hashlib
from contextlib import suppress
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.services import coordinator, launchers
from streamarr.modules.gaming.services.container_profiles import permitted_game
from streamarr.modules.gaming.services.game_offerings import platform_allowed
from streamarr.modules.link.services.cloud import game_ice
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.media.services.media_access import get_visible_media_item
from streamarr.modules.watchparty.models.party import generate_session_code
from streamarr.modules.watchparty.services import games
from streamarr.modules.watchparty.services.access import party_viewer, require_party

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


PAD_SCOPE = "coordinator:ws coordinator:pad"
ASK_SCOPE = "coordinator:ws coordinator:ask"
_SESSION = r"^[a-f0-9]{16}$"


class Controller(BaseModel):
    """The host operates one lobby, even for games on separate runners."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["open", "close", "status", "approve", "deny", "disconnect"]
    session_id: str | None = Field(default=None, pattern=_SESSION)
    display: Pairing | None = None
    player: int | None = Field(default=None, ge=1, le=4, strict=True)
    source_id: str | None = Field(default=None, pattern=_SESSION)
    lobby_id: UUID | None = None
    request_id: UUID | None = None
    seat: int | None = Field(default=None, ge=1, le=4, strict=True)

    @model_validator(mode="after")
    def check_target(self):
        if bool(self.session_id) == bool(self.display):
            raise ValueError("Select exactly one display")
        if (self.action in ("approve", "disconnect")) != bool(self.player):
            raise ValueError("Select a controller slot")
        if self.display and (
            self.player not in (1, None) or self.action in ("open", "close", "deny")
        ):
            raise ValueError("Only the host can manage the lobby")
        for field, required in (
            (self.request_id, self.action in ("approve", "deny")),
            (self.lobby_id, self.action in ("approve", "deny", "close")),
            (self.source_id, self.action == "approve"),
            (self.seat, self.action == "approve"),
        ):
            if required != bool(field):
                raise ValueError("Invalid couch lobby command")
        return self


class _Grant(ScreenRequest):
    room: UUID
    screen: UUID
    owner: UUID | None = None
    session: str | None = None


def _key(code: str) -> str:
    return "streamarr:couch:" + hashlib.sha256(code.encode("ascii")).hexdigest()


def _missing() -> HTTPException:
    return HTTPException(404, "Couch Play invitation unavailable")


async def _game(db, media_id, user, permissions, *, hosting=False):
    require_party(permissions, create=hosting, control=True)
    if (
        not permissions
        or permissions.max_game_streams <= 0
        or launchers.identify(media_id)
    ):
        raise _missing()
    from streamarr.modules.media.services.media_access import require_library_time

    game = await get_visible_media_item(db, media_id, user, permissions)
    require_library_time(permissions, game.media_type)
    if game.media_type != MediaType.GAMES or not await permitted_game(
        db, game, permissions
    ):
        raise _missing()
    return game


async def _participant(db, media_id, user_id, *, hosting=False):
    try:
        user, permissions = await party_viewer(db, user_id)
    except ValueError:
        raise _missing() from None
    await _game(db, media_id, user, permissions, hosting=hosting)
    return user, permissions


async def create(db, data: ScreenRequest, user, permissions):
    await _game(db, data.media_id, user, permissions, hosting=True)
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
    screen, screen_permissions = await _participant(
        db, grant.media_id, grant.screen, hosting=True
    )
    platforms = screen_permissions.game_platforms
    if platforms is not None:
        # A temporary display grant can only further narrow the owner for this start.
        if permissions.game_platforms is not None:
            platforms = {
                key: label
                for key, label in platforms.items()
                if key in permissions.game_platforms
            }
        if not platforms:
            raise _missing()
        permissions = permissions.model_copy(update={"game_platforms": platforms})
        if not await permitted_game(db, game, permissions):
            raise _missing()
    return grant, game, screen, permissions


async def preview(db, data: Lookup, user, permissions):
    grant, game, screen, _ = await _invitation(db, data, user, permissions)
    return {
        "room": grant.room,
        "title": game.title,
        "slot": grant.slot,
        "screen": screen.first_name,
    }


async def reserve(db, data: Pairing, user, permissions):
    grant, _, _, permissions = await _invitation(db, data, user, permissions)
    reserved = grant.model_copy(update={"owner": user.guid})
    if not await _swap(data.code, grant, reserved, PENDING_SECONDS):
        raise _missing()
    return reserved, permissions


async def attach(data: Pairing, grant: _Grant, session: str):
    await games.command(grant.owner, session, grant.room, "lend", grant.screen)
    ready = grant.model_copy(update={"session": session})
    if not await _swap(data.code, grant, ready):
        await games.revoke(grant.room, grant.owner, session)
        raise _missing()


async def release_reservation(data: Pairing, grant: _Grant) -> None:
    # Only the pending owner's exact grant can be returned. Never recreate
    # a code after the screen or another client has cancelled it.
    if grant.session or not await _swap(
        data.code, grant, grant.model_copy(update={"owner": None}), PENDING_SECONDS
    ):
        raise _missing()


async def cancel(data: Pairing, grant: _Grant):
    await _swap(data.code, grant, None)


async def close(data: Display, grant: _Grant):
    if await _swap(data.code, grant, None) and grant.owner and grant.session:
        await games.revoke(grant.room, grant.owner, grant.session)


async def _verified_display(db, grant: _Grant, user, permissions):
    if grant.screen != user.guid or not grant.owner or not grant.session:
        raise _missing()
    await _game(db, grant.media_id, user, permissions, hosting=True)
    _, owner_permissions = await _participant(db, grant.media_id, grant.owner)
    record = await coordinator.get_session_record(grant.session)
    if (
        not record
        or record.get("user_id") != str(grant.owner)
        or record.get("media_id") != str(grant.media_id)
        or not platform_allowed(permissions, record.get("platform"))
        or not platform_allowed(owner_permissions, record.get("platform"))
    ):
        raise _missing()
    return record


async def _owned_game(db, sid, user, permissions):
    record = await coordinator.get_session_record(sid)
    if (
        not record
        or record.get("user_id") != str(user.guid)
        or not record.get("media_id")
        or not platform_allowed(permissions, record.get("platform"))
    ):
        raise _missing()
    await _game(db, UUID(record["media_id"]), user, permissions)
    return record


async def _answer(host, sid, data, approval=None):
    # The source Coordinator owns the waiting socket. The host can choose
    # a different game host for each player, including a paired display.
    await coordinator.session_command(
        str(host.guid),
        sid,
        "controller",
        {
            "action": "answer",
            "lobby_id": str(data.lobby_id),
            "request_id": str(data.request_id),
            "approval": approval,
        },
    )
    return {}


async def _phone_ticket(record, sid, nonce, scope, minutes):
    try:
        node = await coordinator.session_host(sid, record)
        if not node.secret:
            raise _missing()
        return node.token(
            str(UUID(nonce)), scope, session_id=f"pad:{sid}", minutes=minutes
        )
    except (TypeError, KeyError, ValueError, runners.Unavailable):
        raise HTTPException(503, "Controller pairing unavailable") from None


async def _approve_phone(db, user, permissions, data, record, sid):
    if data.source_id != sid or data.display:
        await _owned_game(db, data.source_id, user, permissions)
    owner = record["user_id"]
    result = await coordinator.session_command(
        owner, sid, "controller", {"action": "invite", "player": data.player}
    )
    # Only the waiting phone gets the pad ticket. The physical controller
    # index is stored on the destination runner, never chosen by the guest.
    nonce = result["ticket_id"]
    try:
        ticket = await _phone_ticket(record, sid, nonce, PAD_SCOPE, 1)
        return await _answer(
            user,
            data.source_id,
            data,
            {"ticket": ticket, "session_id": sid, "seat": data.seat},
        )
    except HTTPException:
        # A disconnected phone or a second answer must not occupy a seat.
        with suppress(HTTPException):
            await coordinator.session_command(
                owner, sid, "controller", {"action": "cancel", "ticket_id": nonce}
            )
        raise


async def controller(db, data: Controller, user, permissions):
    """The QR only allows asking. Only a signed-in host can approve."""
    require_party(permissions, create=True, control=True)
    if data.display:
        grant = await _read(data.display)
        record = await _verified_display(db, grant, user, permissions)
        sid = grant.session
    else:
        sid = data.session_id
        record = await _owned_game(db, sid, user, permissions)
    if not sid:
        raise _missing()
    if data.action == "approve":
        return await _approve_phone(db, user, permissions, data, record, sid)
    if data.action == "deny":
        return await _answer(user, sid, data)

    result = await coordinator.session_command(
        record["user_id"],
        sid,
        "controller",
        data.model_dump(
            mode="json", exclude_none=True, exclude={"session_id", "display"}
        ),
    )
    if data.action == "open":
        nonce = result["lobby_id"]
        return {
            "session_id": sid,
            "ticket": await _phone_ticket(record, sid, nonce, ASK_SCOPE, 5),
            "lobby_id": nonce,
            "expires_in": result["expires_in"],
        }
    if data.action == "close":
        return {}
    fields = {"controllers", "connected", "reserved"}
    if not data.display:
        fields.update(("pending", "lobby_id"))
    return {k: v for k, v in result.items() if k in fields}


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
        record = await _verified_display(db, grant, user, permissions)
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
