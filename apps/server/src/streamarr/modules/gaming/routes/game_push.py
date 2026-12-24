"""Android capabilities read only the owner's session cards. No general API access."""

import asyncio
import logging
from datetime import UTC, datetime
from uuid import UUID

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.requests import HTTPConnection

from streamarr.api.dependencies import CurrentUser, DatabaseSession, UserPermissionsDep
from streamarr.core.database import sessionmanager
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.messaging.websocket import get_websocket_manager
from streamarr.modules.auth.security.dependencies import enforce_user_policy
from streamarr.modules.auth.security.token_revocation import assert_not_revoked
from streamarr.modules.devices.models.device import Device
from streamarr.modules.gaming.services import game_push
from streamarr.modules.gaming.services.session_updates import session_cards
from streamarr.modules.link.services import cloud
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import require_media_read_access
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService

router = APIRouter(prefix="/sessions/push")
logger = logging.getLogger(__name__)


class Subscription(BaseModel):
    device: UUID
    games: bool = True
    media: bool = False
    firebase: str | None = Field(
        default=None, min_length=32, max_length=4096, pattern=r"^[a-zA-Z0-9_:.-]+$"
    )


@router.post("")
async def subscribe(
    body: Subscription,
    request: Request,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    response: Response,
):
    response.headers["Cache-Control"] = "no-store"
    if not body.games and not body.media:
        raise HTTPException(422, "Select a notification type")
    if body.games and permissions.max_game_streams <= 0:
        raise HTTPException(403, "Gaming disabled")
    if body.firebase:
        bridge = game_push.bridge_url()
        if not bridge:
            raise HTTPException(503, "Firebase bridge not configured")
        if bridge == game_push.DEFAULT_BRIDGE:
            await cloud.require_registration()
    try:
        token = await game_push.register(
            str(current_user.guid),
            str(body.device),
            body.firebase,
            games=body.games,
            media=body.media,
            login_device=getattr(request.state, "login_device", None),
        )
    except ValueError as exc:
        raise HTTPException(429, "Too many push subscriptions") from exc
    return {"token": token}


def _token(request: HTTPConnection) -> str:
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme != "Push" or len(value) != 43:
        raise HTTPException(401, "Push registration required")
    return value


async def _owner(request: HTTPConnection, session, scope: str | None = "games") -> str:
    token = _token(request)
    device = await game_push.resolve(token)
    if not device:
        raise HTTPException(401, "Push registration expired")
    owner, issued = device
    user = await session.get(User, UUID(owner))
    if not user or not user.is_active:
        raise HTTPException(401, "Account unavailable")
    if user.token_valid_after and user.token_valid_after.replace(
        tzinfo=UTC
    ) > datetime.fromtimestamp(issued, UTC):
        raise HTTPException(401, "Push registration revoked")
    await assert_not_revoked(user.guid, int(issued))
    await enforce_user_policy(user, session, request)
    permissions = await PermissionService(session).resolve_user_permissions(user.guid)
    scopes = await game_push.scopes(token)
    if scope and not scopes.get(scope):
        raise HTTPException(403, "Notification type disabled")
    if permissions.max_game_streams <= 0 and (
        scope == "games" or not scopes.get("media")
    ):
        raise HTTPException(403, "Gaming disabled")
    return owner


@router.delete("", status_code=204)
async def unsubscribe(request: Request):
    await game_push.unregister(_token(request))


@router.get("")
async def cards(request: Request, session: DatabaseSession, response: Response):
    owner = await _owner(request, session)
    response.headers["Cache-Control"] = "private, no-store"
    return await session_cards(owner, session, previews=True)


@router.get("/media")
async def media_card(
    request: Request,
    session: DatabaseSession,
    response: Response,
    local_device: str = Query(min_length=1, max_length=255, pattern=r"\S"),
):
    response.headers["Cache-Control"] = "private, no-store"
    owner = await _owner(request, session, "media")
    from streamarr.modules.acquisition.services.review_alerts import pending_alerts

    user = await session.get(User, UUID(owner))
    alerts = await game_push.pending_logins(_token(request))
    extra: dict = {"sign_ins": alerts} if alerts else {}
    if user:
        reviews = await pending_alerts(session, user, _token(request))
        if reviews:
            extra["reviews"] = reviews
    online = set(get_websocket_manager().get_connected_device_ids_for_user(owner)) - {
        local_device
    }
    if not online or not user:
        return {"sessions": [], **extra}
    permissions = await PermissionService(session).resolve_user_permissions(user.guid)
    rows = await session.execute(
        select(Device, MediaItem)
        .join(MediaItem, MediaItem.guid == Device.current_media_guid)
        .where(
            Device.user_id == user.guid,
            Device.is_active.is_(True),
            Device.device_id.in_(online),
            Device.current_media_type.in_(game_push.MEDIA_KINDS),
            MediaItem.media_type.in_(
                [
                    MediaType.MOVIES,
                    MediaType.EPISODES,
                    MediaType.SONGS,
                    MediaType.AUDIOBOOK_CHAPTERS,
                ]
            ),
        )
        .order_by(Device.is_playing.desc(), Device.playback_updated_at.desc())
    )
    cards = []
    for device, item in rows:
        try:
            require_media_read_access(user, permissions, item)
        except HTTPException:
            continue
        capabilities = (device.device_info or {}).get("capabilities") or {}
        cards.append(
            {
                "owner": owner,
                "device": device.device_id,
                "guid": str(item.guid),
                "kind": device.current_media_type,
                "name": device.name or device.platform or "Streamarr",
                "title": device.current_media_title or item.title,
                "playing": device.is_playing,
                "position": device.current_playback_position,
                "duration": device.current_playback_duration,
                "commands": capabilities.get("supported_commands", []),
            }
        )
    return {"sessions": cards, **extra}


async def _listen(websocket: WebSocket, owner: str, events):
    while True:
        message = await events.get_message(ignore_subscribe_messages=True, timeout=45)
        if not await game_push.resolve(_token(websocket)):
            await websocket.close(code=4001)
            return
        if message:
            scope = "media" if message["data"] in ("media", b"media") else "games"
            if not (await game_push.scopes(_token(websocket))).get(scope):
                continue
            async with sessionmanager.session() as db:
                if await _owner(websocket, db, scope) != owner:
                    await websocket.close(code=4001)
                    return
        await websocket.send_text("sync" if message else "ping")


@router.websocket("/ws")
async def updates(websocket: WebSocket):
    try:
        async with sessionmanager.session() as db:
            owner = await _owner(websocket, db, None)
        redis = await get_redis()
        async with redis.pubsub() as events:
            await events.subscribe(game_push.channel(owner))
            await websocket.accept()
            await websocket.send_text("sync")
            # Leave Redis immediately on a network change, even on an idle channel.
            sending = asyncio.create_task(_listen(websocket, owner, events))
            receiving = asyncio.create_task(websocket.receive())
            try:
                done, _ = await asyncio.wait(
                    (sending, receiving), return_when=asyncio.FIRST_COMPLETED
                )
                if sending in done:
                    await sending
                elif receiving.result()["type"] != "websocket.disconnect":
                    await websocket.close(code=1008)
            finally:
                for task in (sending, receiving):
                    task.cancel()
                await asyncio.gather(sending, receiving, return_exceptions=True)
    except HTTPException:
        await websocket.close(code=4001)
    except (WebSocketDisconnect, OSError):
        return
