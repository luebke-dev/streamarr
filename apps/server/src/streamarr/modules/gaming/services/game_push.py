"""Owner-scoped Android game notifications. Transports only carry invalidations."""

import asyncio
import hashlib
import json
import logging
import os
import secrets
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, Field

from streamarr.core.config import settings
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.gaming.services.lightrays import _user_set_key, owned_sessions
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)
DEFAULT_BRIDGE = "https://api.streamarr.luebke.dev/push"
PREFIX = "streamarr:game-push:"
OWNERS = PREFIX + "owners"
INACTIVITY_KEY = "lightrays.inactivity_notification"


class InactivitySettings(BaseModel):
    enabled: bool = Field(default=True, strict=True)
    minutes: int = Field(default=30, strict=True, ge=1, le=1440)


async def inactivity_settings(session) -> InactivitySettings:
    value = await SettingsService(session).get(INACTIVITY_KEY, {})
    return InactivitySettings.model_validate(value)


def bridge_url() -> str:
    url = os.getenv("STREAMARR_PUSH_BRIDGE_URL", DEFAULT_BRIDGE).strip().rstrip("/")
    parsed = urlsplit(url)
    if not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
        return ""
    if parsed.scheme == "https" or (
        parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        return url
    return ""


def channel(owner: str) -> str:
    return PREFIX + "wake:" + owner


def credential_key(token: str) -> str:
    return PREFIX + "device:" + hashlib.sha256(token.encode()).hexdigest()


def _cipher() -> AESGCM:
    return AESGCM(
        hashlib.sha256(b"streamarr/push/v1\0" + settings.secret_key.encode()).digest()
    )


async def register(owner: str, device: str, firebase: str | None, *, games: bool = True, media: bool = False, login_device: str | None = None) -> str:
    redis = await get_redis()
    ttl = jwt_handler.refresh_token_expire_days * 86400
    now = time.time()
    devices = PREFIX + "devices:" + owner
    token = secrets.token_urlsafe(32)
    key = credential_key(token)
    nonce = os.urandom(12)
    encrypted = (
        urlsafe_b64encode(
            nonce + _cipher().encrypt(nonce, firebase.encode(), key.encode())
        ).decode()
        if firebase
        else ""
    )
    # Replacing a registration invalidates the old read capability for this installation.
    async with redis.lock(PREFIX + "enroll:" + owner, timeout=5, blocking_timeout=2):
        await redis.zremrangebyscore(devices, "-inf", now)
        ref = PREFIX + owner + ":" + device
        previous = await redis.get(ref)
        if not previous and await redis.zcard(devices) >= 16:
            raise ValueError("Too many active Android devices")
        pipe = redis.pipeline()
        if previous:
            pipe.delete(previous)
        pipe.set(key, json.dumps([owner, device, now, encrypted, {"games": games, "media": media}, login_device]), ex=ttl)
        pipe.set(ref, key, ex=ttl)
        pipe.zadd(devices, {device: now + ttl})
        pipe.expire(devices, ttl)
        pipe.zadd(OWNERS, {owner: now + ttl})
        await pipe.execute()
    return token


async def resolve(token: str) -> tuple[str, float] | None:
    redis = await get_redis()
    key = credential_key(token)
    raw = await redis.get(key)
    if raw:
        owner, device, issued, _ = json.loads(raw)[:4]
        if await redis.get(PREFIX + owner + ":" + device) == key:
            return owner, issued
    return None


def _scopes(record: list) -> dict[str, bool]:
    # Installations registered before media push opted into games only.
    return record[4] if len(record) > 4 else {"games": True}


async def scopes(token: str) -> dict[str, bool]:
    redis = await get_redis()
    raw = await redis.get(credential_key(token))
    return _scopes(json.loads(raw)) if raw else {}


async def revoke_owner(owner: str) -> None:
    """Remove every device, including registrations issued in the logout second."""
    redis = await get_redis()
    devices = PREFIX + "devices:" + owner
    async with redis.lock(PREFIX + "enroll:" + owner, timeout=5, blocking_timeout=2):
        names = await redis.zrange(devices, 0, -1)
        refs = [PREFIX + owner + ":" + name for name in names]
        keys = [key for key in await redis.mget(refs) if key] if refs else []
        pipe = redis.pipeline()
        pipe.delete(devices, PREFIX + "state:" + owner, *refs, *keys)
        pipe.zrem(OWNERS, owner)
        pipe.publish(channel(owner), "revoked")
        await pipe.execute()


async def unregister(token: str) -> None:
    redis = await get_redis()
    key = credential_key(token)
    raw = await redis.getdel(key)
    if raw:
        owner, device, *_ = json.loads(raw)
        await redis.execute_command(
            "EVAL",
            "if redis.call('get',KEYS[1]) == ARGV[1] then redis.call('del',KEYS[1]); "
            "redis.call('zrem',KEYS[2],ARGV[2]); "
            "if redis.call('zcard',KEYS[2]) == 0 then redis.call('zrem',KEYS[3],ARGV[3]); end; "
            "end return 1",
            3,
            PREFIX + owner + ":" + device,
            PREFIX + "devices:" + owner,
            OWNERS,
            key,
            device,
            owner,
        )


def fingerprint(rows: list[dict], policy: InactivitySettings) -> str:
    threshold = policy.minutes * 60
    return json.dumps(
        sorted(
            (
                row["session_id"],
                row["devices"],
                policy.enabled and row.get("input_idle_seconds", -1) >= threshold,
            )
            for row in rows
        )
    )


MEDIA_KINDS = {"movie", "episode", "song", "audio", "music", "audiobook", "audiobook_chapter", "home_video"}
_tasks: set[asyncio.Task] = set()


async def _send_media(owner: str, redis, revision: str) -> None:
    try:
        if await _deliver(owner, redis, "media"):
            await redis.execute_command(
                "EVAL", "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('del',KEYS[1]) end return 0",
                1, PREFIX + "pending-media:" + owner, revision,
            )
    except Exception:
        logger.warning("Media push will retry during reconciliation")


async def device_changed(owner: str, login_device: str, guid: str, removed: bool) -> None:
    """Queue opaque identifiers for existing installations; FCM only wakes the app."""
    redis = await get_redis()
    devices = PREFIX + "devices:" + owner
    if not await redis.zcard(devices):
        return
    wake = False
    async with redis.lock(PREFIX + "enroll:" + owner, timeout=5, blocking_timeout=2):
        for name in await redis.zrangebyscore(devices, time.time(), "+inf"):
            ref = PREFIX + owner + ":" + name
            key = await redis.get(ref)
            raw = await redis.get(key) if key else None
            if not raw:
                continue
            record = json.loads(raw)
            if len(record) > 5 and record[5] == login_device:
                if removed:
                    await redis.delete(key, ref, key + ":logins")
                    await redis.zrem(devices, name)
                continue
            if removed:
                await redis.lrem(key + ":logins", 0, guid)
            elif _scopes(record).get("media"):
                pipe = redis.pipeline()
                pipe.lpush(key + ":logins", guid)
                pipe.ltrim(key + ":logins", 0, 7)
                pipe.expire(key + ":logins", 86400)
                await pipe.execute()
                wake = True
    if wake:
        await _wake_media(owner, redis)


async def pending_logins(token: str) -> list[str]:
    redis = await get_redis()
    key = credential_key(token) + ":logins"
    pipe = redis.pipeline()
    pipe.lrange(key, 0, -1)
    pipe.delete(key)
    return (await pipe.execute())[0]


async def _wake_media(owner: str, redis) -> None:
    revision = secrets.token_hex(8)
    await redis.set(PREFIX + "pending-media:" + owner, revision, ex=3600)
    task = asyncio.create_task(_send_media(owner, redis, revision))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def media_changed(owner: str, device: str, guid=None, kind=None, playing=False) -> None:
    """Invalidate the owner's snapshot on transitions, never on progress ticks."""
    if not device:
        return
    try:
        async with asyncio.timeout(1):
            redis = await get_redis()
            if not await redis.zscore(OWNERS, owner):
                return
            key = PREFIX + "media:" + owner + ":" + device
            if guid and str(kind).lower() in MEDIA_KINDS:
                state = f"{guid}:{kind}:{bool(playing)}"
                if await redis.set(key, state, ex=86400, get=True) == state:
                    return
            elif not await redis.delete(key):
                return
            await _wake_media(owner, redis)
    except Exception:
        logger.warning("Media push unavailable")


async def _deliver(owner: str, redis, scope: str = "games") -> bool:
    await redis.publish(channel(owner), "media" if scope == "media" else "sync")
    if not bridge_url():
        return True
    devices = await redis.zrangebyscore(
        PREFIX + "devices:" + owner, time.time(), "+inf"
    )
    if not devices:
        return True
    refs = await redis.mget([PREFIX + owner + ":" + device for device in devices])
    keys = [key for key in refs if key]
    if not keys:
        return True
    async with httpx.AsyncClient(timeout=5) as client:
        calls = []
        for key, raw in zip(keys, await redis.mget(keys), strict=True):
            if raw:
                record = json.loads(raw)
                user, _, _, ciphertext = record[:4]
                if owner == user and ciphertext and _scopes(record).get(scope):
                    calls.append(_wake_device(redis, client, key, ciphertext))
        return all(await asyncio.gather(*calls))


async def _wake_device(
    redis, client: httpx.AsyncClient, key: str, ciphertext: str
) -> bool:
    try:
        data = urlsafe_b64decode(ciphertext)
        token = _cipher().decrypt(data[:12], data[12:], key.encode()).decode()
        cooldown = PREFIX + "cooldown:" + hashlib.sha256(token.encode()).hexdigest()
        if await redis.exists(cooldown):
            return False
        async with asyncio.timeout(8):
            response = await client.post(
                bridge_url() + "/v1/wake", json={"token": token}
            )
        if response.status_code == 429:
            retry = int(response.headers.get("Retry-After", "60"))
            await redis.set(cooldown, "1", ex=max(1, min(86400, retry)))
            return False
        if response.status_code == 410:
            await redis.delete(key)
            return True
        return response.status_code == 204
    except Exception:
        logger.warning("Android bridge delivery failed")
        return False


async def _record_idle(owner: str, rows: list[dict], policy: InactivitySettings, redis) -> None:
    """One history entry per inactivity period, independently of transport retries."""
    from uuid import UUID

    from streamarr.core.database import sessionmanager
    from streamarr.modules.notifications.schemas.notification import NotificationCreate
    from streamarr.modules.notifications.services.notification import (
        NotificationService,
    )

    for row in rows:
        key = PREFIX + "idle:" + owner + ":" + row["session_id"]
        if not policy.enabled or row.get("input_idle_seconds", -1) < policy.minutes * 60:
            await redis.delete(key)
            continue
        if not row.get("media_id") or await redis.exists(key):
            continue
        async with sessionmanager.session() as db:
            await NotificationService(db).create(NotificationCreate(
                user_id=UUID(owner),
                subject=str(row.get("title") or "Streamarr")[:255],
                message=f"No input for {policy.minutes} minutes.",
                extra_data=json.dumps({
                    "kind": "idle_game", "session_id": row["session_id"],
                    "media_id": row["media_id"], "minutes": policy.minutes,
                }),
                send_email=False,
            ))
        await redis.set(key, "1", ex=7 * 86400)


async def sync_owner(
    owner: str, policy: InactivitySettings, *, explicit: bool = False
) -> None:
    redis = await get_redis()
    state = PREFIX + "state:" + owner
    previous = await redis.get(state)
    if not explicit and not previous and not await redis.exists(_user_set_key(owner)):
        return
    async with redis.lock(PREFIX + "lock:" + owner, timeout=40, blocking_timeout=2):
        rows, _ = await owned_sessions(owner)
        current = fingerprint(rows, policy)
        if current == await redis.get(state):
            return
        try:
            await _record_idle(owner, rows, policy, redis)
        except Exception:
            logger.warning("Could not save idle game notice")
        if await _deliver(owner, redis):
            if rows:
                await redis.set(state, current, ex=86400)
            else:
                await redis.delete(state)
        else:
            # An end event can arrive before the first snapshot. Keep retrying
            # even after Lightrays has dropped the last user session key.
            await redis.set(state, "pending", ex=86400)


async def sync_registered(policy: InactivitySettings) -> None:
    redis = await get_redis()
    now = time.time()
    await redis.zremrangebyscore(OWNERS, "-inf", now)
    for offset in range(0, await redis.zcard(OWNERS), 8):
        owners = await redis.zrange(OWNERS, offset, offset + 7)
        pending = await redis.mget([PREFIX + "pending-media:" + owner for owner in owners]) if owners else []
        results = await asyncio.gather(
            *(_send_media(owner, redis, rev) for owner, rev in zip(owners, pending, strict=True) if rev),
            *(sync_owner(owner, policy) for owner in owners), return_exceptions=True
        )
        for result in results:
            if isinstance(result, Exception):
                logger.warning(
                    "Session push reconciliation deferred (%s)", type(result).__name__
                )
