"""Android capabilities read only the owner's session cards. No general API access."""

import asyncio
import logging
from datetime import UTC, datetime
from uuid import UUID

from fastapi import (
    APIRouter,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from pydantic import BaseModel, Field
from starlette.requests import HTTPConnection

from streamarr.api.dependencies import CurrentUser, DatabaseSession, UserPermissionsDep
from streamarr.auth.dependencies import _enforce_user_policy
from streamarr.auth.token_revocation import assert_refresh_usable
from streamarr.database import sessionmanager
from streamarr.models.user import User
from streamarr.services import game_push
from streamarr.services.lightrays import owned_sessions
from streamarr.services.permission import PermissionService
from streamarr.services.rate_limiter import get_redis

router = APIRouter(prefix="/sessions/push")
logger = logging.getLogger(__name__)


class Subscription(BaseModel):
    device: UUID
    firebase: str | None = Field(
        default=None, min_length=32, max_length=4096, pattern=r"^[a-zA-Z0-9_:.-]+$"
    )


@router.post("")
async def subscribe(
    body: Subscription,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    response: Response,
):
    response.headers["Cache-Control"] = "no-store"
    if permissions.max_game_streams <= 0:
        raise HTTPException(403, "Gaming disabled")
    if body.firebase and not game_push.bridge_url():
        raise HTTPException(503, "Firebase bridge not configured")
    try:
        token = await game_push.register(
            str(current_user.guid), str(body.device), body.firebase
        )
    except ValueError as exc:
        raise HTTPException(429, "Too many push subscriptions") from exc
    return {"token": token}


def _token(request: HTTPConnection) -> str:
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme != "Push" or len(value) != 43:
        raise HTTPException(401, "Push registration required")
    return value


async def _owner(request: HTTPConnection, session) -> str:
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
    await assert_refresh_usable(user.guid, game_push.credential_key(token), int(issued))
    await _enforce_user_policy(user, session, request)
    permissions = await PermissionService(session).resolve_user_permissions(user.guid)
    if permissions.max_game_streams <= 0:
        raise HTTPException(403, "Gaming disabled")
    return owner


@router.delete("", status_code=204)
async def unsubscribe(request: Request):
    await game_push.unregister(_token(request))


async def session_cards(owner: str, session, previews: bool):
    try:
        items, _ = await owned_sessions(owner, previews=previews)
        if items:
            settings = await game_push.inactivity_settings(session)
            for item in items:
                item["inactivity_minutes"] = settings.minutes if settings.enabled else 0
        return items
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="Game sessions unavailable"
        ) from exc


@router.get("")
async def cards(request: Request, session: DatabaseSession, response: Response):
    owner = await _owner(request, session)
    response.headers["Cache-Control"] = "private, no-store"
    return await session_cards(owner, session, previews=True)


async def _listen(websocket: WebSocket, owner: str, events):
    while True:
        message = await events.get_message(ignore_subscribe_messages=True, timeout=45)
        if not await game_push.resolve(_token(websocket)):
            await websocket.close(code=4001)
            return
        if message:
            async with sessionmanager.session() as db:
                if await _owner(websocket, db) != owner:
                    await websocket.close(code=4001)
                    return
        await websocket.send_text("sync" if message else "ping")


@router.websocket("/ws")
async def updates(websocket: WebSocket):
    try:
        async with sessionmanager.session() as db:
            owner = await _owner(websocket, db)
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


async def queue_sync(owner: str):
    """The game launch and stop paths never wait for the bridge or Lightrays polling."""
    try:
        async with asyncio.timeout(1):
            redis = await get_redis()
            if await redis.zscore(game_push.OWNERS, owner):
                from streamarr.workers.game_push import sync_game_push

                await sync_game_push.kiq(owner)
    except Exception:
        logger.warning("Android game updates deferred to scheduled reconciliation")
