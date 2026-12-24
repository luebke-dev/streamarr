"""Private account configuration and owner-only Coordinator publishing."""

import asyncio
import json
import logging
import os
import re
from typing import Annotated, Literal
from uuid import UUID

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import selectinload

from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.core.config import settings
from streamarr.core.credentials import credential_cipher
from streamarr.core.database import sessionmanager
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.broadcast.services import twitch as tw
from streamarr.modules.gaming.services import coordinator
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.users.models.user import TwitchCredential

logger = logging.getLogger(__name__)
router = APIRouter()


def _cipher() -> AESGCM:
    if not settings.secret_key:
        raise HTTPException(503, "Missing server secret")
    return credential_cipher(b"streamarr/twitch/v1")


def _seal(uid: UUID, key: str) -> bytes:
    nonce = os.urandom(12)
    return nonce + _cipher().encrypt(nonce, key.encode(), uid.bytes)


def _open(row: TwitchCredential) -> str:
    try:
        return (
            _cipher()
            .decrypt(row.sealed[:12], row.sealed[12:], row.user_id.bytes)
            .decode()
        )
    except (InvalidTag, ValueError):
        raise HTTPException(409, "Reconfigure Twitch credentials") from None


@router.get("")
async def configured(
    db: DatabaseSession, current_user: CurrentUser, response: Response
):
    response.headers["Cache-Control"] = "private, no-store"
    return {"configured": _creator(current_user.guid) or await db.get(TwitchCredential, current_user.guid) is not None}


@router.put("")
async def configure(
    request: Request,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    if not permissions or permissions.max_game_streams <= 0:
        raise HTTPException(403, "Game streaming disabled")
    # Keep secrets out of validation errors, public settings and OpenAPI examples.
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Invalid Twitch credential") from None
    key = body.get("key") if isinstance(body, dict) else None
    if not isinstance(key, str) or not re.fullmatch(r"live_[a-zA-Z0-9_-]{11,251}", key):
        raise HTTPException(400, "Invalid Twitch credential")
    uid = current_user.guid
    await db.merge(TwitchCredential(user_id=uid, sealed=_seal(uid, key)))
    await db.commit()
    return {"configured": True}


async def _control(uid: UUID, sid: str, action: str, key: str = ""):
    if not re.fullmatch("[0-9a-f]{16}", sid):
        raise HTTPException(404, "Unknown game session")
    try:
        node = await coordinator.session_host(sid)
        token = node.token(str(uid), f"coordinator:twitch:{sid}", minutes=1)
    except coordinator.runners.Unavailable:
        raise HTTPException(503, "Coordinator authentication unavailable") from None
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            response = await client.post(
                f"{node.url}/api/twitch/{sid}",
                headers={"Authorization": f"Bearer {token}"},
                json={"action": action, "key": key},
            )
            if response.status_code in (403, 404, 409):
                raise HTTPException(
                    response.status_code, "Broadcast unavailable for this session"
                )
            response.raise_for_status()
            data = response.json()
            status = data["status"]
            elapsed = data.get("elapsed_seconds")
            if status == "live" and type(elapsed) is int and elapsed >= 0:
                return {"status": status, "elapsed_seconds": elapsed}
            if status in ("off", "starting", "live", "failed"):
                return {"status": status}
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        pass
    raise HTTPException(502, "Twitch publishing unavailable")


@router.delete("")
async def disconnect(db: DatabaseSession, current_user: CurrentUser):
    row = await db.get(TwitchCredential, current_user.guid)
    if row:
        try:
            sessions, _ = await coordinator.owned_sessions(str(current_user.guid))
        except Exception:
            raise HTTPException(503, "Cannot check active broadcasts") from None
        for session in sessions:
            await _control(current_user.guid, session["session_id"], "stop")
        account = _account(row)
        if account.get("access_token"):
            try:
                await tw.request(
                    "POST",
                    "revoke",
                    data={
                        "client_id": account["client_id"],
                        "token": account["access_token"],
                    },
                )
            except HTTPException:
                logger.warning("Twitch token revocation unavailable")
        await db.delete(row)
        await db.commit()
    return {"configured": False}


def _account(row):
    raw = _open(row)
    return json.loads(raw) if raw.startswith("{") else {"key": raw}


def _save(row, account):
    row.sealed = _seal(row.user_id, json.dumps(account))


async def _linked(db, uid):
    row = await db.get(
        TwitchCredential, uid, with_for_update=True, populate_existing=True
    )
    if not row or "access_token" not in (account := _account(row)):
        raise HTTPException(409, "Connect Twitch first")
    if account["client_id"] != await tw.client_id(db):
        raise HTTPException(409, "Reconnect Twitch")
    if await tw.renew(account):
        _save(row, account)
    await db.commit()
    return account


def _creator(uid):
    return str(uid) == os.environ.get("CONTENTCREATORR_OWNER")


async def _studio(meta=None, *, clip=False, device=False, pause=False, edit=False):
    url = os.environ.get("CONTENTCREATORR_URL", "").rstrip("/")
    secret = os.environ.get("CONTENTCREATORR_TOKEN", "")
    if not url or len(secret) < 24:
        raise HTTPException(503, "Configure ContentCreatorr")
    path = "/api/streamarr"
    if pause:
        path += "/pause"
    elif device:
        path += "/device"
    elif clip:
        path += "/clip"
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False) as http:
            response = await http.request(
                "PATCH" if edit else "POST" if clip or meta else "GET",
                url + path,
                headers={"Authorization": "Bearer " + secret},
                json={} if clip else meta,
            )
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "ContentCreatorr unavailable") from None


@router.get("/account")
async def account_info(
    db: DatabaseSession, current_user: CurrentUser, response: Response
):
    response.headers["Cache-Control"] = "private, no-store"
    if _creator(current_user.guid):
        return {
            "configured": True,
            "relay": True,
            "studio_url": os.getenv("CONTENTCREATORR_URL","") if os.getenv("CONTENTCREATORR_URL","").startswith("https://") else "",
            "login": "ContentCreatorr",
            "linked": False,
        }
    row = await db.get(TwitchCredential, current_user.guid)
    account = _account(row) if row else {}
    if row and not account.get("login"):
        original = row.sealed
        login = await tw.lookup_login(db, account["key"])
        if login:
            # Don't overwrite a concurrent key change with an old lookup.
            current = await db.get(
                TwitchCredential,
                current_user.guid,
                with_for_update=True,
                populate_existing=True,
            )
            if current and current.sealed == original:
                account["login"] = login
                _save(current, account)
                await db.commit()
    cid = await tw.client_id(db)
    return {
        "configured": bool(row),
        "client_id": cid,
        "linked": bool(account.get("access_token")),
        "login": account.get("login", ""),
        "automatic": account.get("automatic", False),
        "tags": account.get("tags", False),
    }


class AppConfig(BaseModel):
    client_id: str = Field(pattern=r"^(?:[a-zA-Z0-9]{10,64})?$")


@router.put("/app")
async def configure_app(
    body: AppConfig, db: DatabaseSession, current_user: CurrentSuperuser
):
    await SettingsService(db).set(tw.SETTING, body.client_id)
    return {"client_id": body.client_id}


@router.post("/connect")
async def connect(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    response: Response,
):
    if not permissions or permissions.max_game_streams <= 0:
        raise HTTPException(403, "Game streaming disabled")
    cid = await tw.client_id(db)
    if not cid:
        raise HTTPException(409, "Set Twitch client ID")
    uid = current_user.guid
    cache = await get_redis()
    if not await cache.set(f"twitch:begin:{uid}", 1, nx=True, ex=5):
        raise HTTPException(429, "Try again later")
    data = await tw.request(
        "POST", "device", data={"client_id": cid, "scopes": tw.SCOPES}
    )
    code = data["user_code"]
    if not re.fullmatch("[A-Za-z0-9-]{4,24}", code):
        raise HTTPException(502, "Unexpected activation code")
    interval = max(5, int(data["interval"]))
    ttl = min(1800, int(data["expires_in"]))
    flow = os.urandom(16).hex()
    pending = json.dumps([flow, cid, data["device_code"], interval])
    await cache.set(f"twitch:device:{uid}", _seal(uid, pending).hex(), ex=ttl)
    response.headers["Cache-Control"] = "private, no-store"
    return {"flow": flow, "code": code, "interval": interval, "expires": ttl}


class Activation(BaseModel):
    flow: str = Field(pattern="^[a-f0-9]{32}$")


@router.post("/activate")
async def activate(
    body: Activation,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    if not permissions or permissions.max_game_streams <= 0:
        raise HTTPException(403, "Game streaming disabled")
    uid = current_user.guid
    cache = await get_redis()
    name = f"twitch:device:{uid}"
    pending = await cache.get(name)
    if not pending:
        raise HTTPException(410, "Expired")
    flow, cid, device, interval = json.loads(
        _open(TwitchCredential(user_id=uid, sealed=bytes.fromhex(pending)))
    )
    if flow != body.flow or cid != await tw.client_id(db):
        raise HTTPException(410, "Expired")
    if not await cache.set(f"twitch:poll:{uid}:{flow}", 1, nx=True, ex=interval):
        return {"linked": False}
    account = await tw.link(cid, device)
    if not account:
        return {"linked": False}
    if not await cache.eval(
        "if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) else return 0 end",
        1,
        name,
        pending,
    ):
        raise HTTPException(410, "Expired")
    row = TwitchCredential(user_id=uid)
    _save(row, account)
    await db.merge(row)
    await db.commit()
    return {"linked": True}


class Automation(BaseModel):
    automatic: bool
    tags: bool


@router.put("/automation")
async def automation(body: Automation, db: DatabaseSession, current_user: CurrentUser):
    row = await db.get(TwitchCredential, current_user.guid, with_for_update=True)
    if not row or "access_token" not in (account := _account(row)):
        raise HTTPException(409, "Connect Twitch first")
    account.update(body.model_dump())
    _save(row, account)
    await db.commit()
    return body


@router.get("/channel")
async def channel(db: DatabaseSession, current_user: CurrentUser, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    if _creator(current_user.guid):
        return await _studio()
    return await tw.channel_info(await _linked(db, current_user.guid))


async def _sync_channel(uid, sid, media_id):
    # Don't delay publishing or change channel metadata on a rejected launch.
    try:
        for _ in range(10):
            await asyncio.sleep(1)
            status = (await _control(uid, sid, "status"))["status"]
            if status == "live":
                break
            if status != "starting":
                return
        else:
            return
        async with sessionmanager.session() as db:
            account = await _linked(db, uid)
            game = await db.get(
                MediaItem,
                UUID(str(media_id)),
                options=[
                    selectinload(MediaItem.genres),
                    selectinload(MediaItem.external_ids),
                ],
            )
            if game and (await _control(uid, sid, "status"))["status"] == "live":
                await tw.sync_game(account, game)
    except Exception as exc:
        logger.warning("Twitch channel sync failed (%s)", type(exc).__name__)


class BroadcastMetadata(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    tags: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]] = Field(max_length=24)


async def _live_control(uid: UUID, sid: str, action: str, metadata: BroadcastMetadata | None):
    if not _creator(uid):
        raise HTTPException(403, "ContentCreatorr required")
    if (await _control(uid, sid, "status"))["status"] != "live":
        raise HTTPException(409, "No live broadcast")
    if action == "metadata":
        if metadata is None:
            raise HTTPException(422, "Missing broadcast metadata")
        result = await _studio({"sid": sid, **metadata.model_dump()}, edit=True)
        if result.get("ok") is not True:
            raise HTTPException(502, "Unconfirmed ContentCreatorr state")
        return {"status": "updated"}
    if action in ("pause", "resume"):
        paused = action == "pause"
        reply = await _studio({"sid": sid, "paused": paused}, pause=True)
        if reply.get("paused") is not paused:
            raise HTTPException(502, "Unconfirmed ContentCreatorr state")
        return {"status": "paused" if paused else "live"}
    if action != "clip":
        url = os.environ.get("CONTENTCREATORR_URL", "").rstrip("/")
        if not url.startswith("https://"):
            raise HTTPException(503, "ContentCreatorr requires HTTPS")
        reply = await _studio({"device": action, "sid": sid}, device=True)
        return {
            "url": "wss://" + url[8:] + "/api/streamarr/device",
            "ticket": reply["ticket"],
        }
    await _studio(clip=True)
    return {"status": "queued"}


@router.post("/{sid}/{action}")
async def control(
    tasks: BackgroundTasks,
    sid: str,
    action: Literal["start", "stop", "status", "clip", "mic", "facecam", "pause", "resume", "metadata"],
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    response: Response,
    metadata: BroadcastMetadata | None = None,
):
    response.headers["Cache-Control"] = "private, no-store"
    uid = current_user.guid
    key = ""
    if action in ("start", "clip", "mic", "facecam", "pause", "resume", "metadata"):
        if not permissions or permissions.max_game_streams <= 0:
            raise HTTPException(403, "Game streaming disabled")
        record = await coordinator.get_session_record(sid)
        if not record or record.get("user_id") != str(uid):
            raise HTTPException(404, "Unknown game session")
        if action != "start":
            return await _live_control(uid, sid, action, metadata)
        if _creator(uid):
            game = None
            if record.get("media_id"):
                game = await db.get(
                    MediaItem,
                    UUID(str(record["media_id"])),
                    options=[selectinload(MediaItem.genres)],
                )
            title = game.title[:100] if game else "Streamarr"
            genres = [g.name for g in game.genres] if game else []
            await _studio(
                {"sid": sid, "title": title, "category": title, "tags": tw.game_tags(title, genres)}
            )
            return await _control(uid, sid, "relay")
        row = await db.get(TwitchCredential, uid)
        if not row:
            raise HTTPException(409, "Configure Twitch first")
        account = _account(row)
        if account.get("access_token"):
            account = await _linked(db, uid)
        key = account["key"]
    result = await _control(uid, sid, action, key)
    if (
        action == "start"
        and result["status"] == "starting"
        and (account.get("automatic") or account.get("tags"))
        and record.get("media_id")
    ):
        tasks.add_task(_sync_channel, uid, sid, record["media_id"])
    return result
