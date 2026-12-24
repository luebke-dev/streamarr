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
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, Field
from redis.asyncio import Redis

from streamarr.core.config import settings
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.services.coordinator import _user_set_key, owned_sessions
from streamarr.modules.link.services import cloud
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)
DEFAULT_BRIDGE = cloud.DEFAULT_ORIGIN + "/push"
PREFIX = "streamarr:game-push:"
OWNERS = PREFIX + "owners"
INACTIVITY_KEY = "coordinator.inactivity_notification"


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


def _firebase_token(key: str, ciphertext: str) -> bytes:
    data = urlsafe_b64decode(ciphertext)
    return _cipher().decrypt(data[:12], data[12:], key.encode())


def _push_id(value: object) -> str:
    """The push pool decodes text and our sorted-set queries never request scores."""
    if not isinstance(value, str):
        raise TypeError("Expected a text identifier in the push registry")
    return value


async def _device_ids(redis: Redis, key: str, *, active_only: bool) -> list[str]:
    members = (
        await redis.zrangebyscore(key, time.time(), "+inf")
        if active_only
        else await redis.zrange(key, 0, -1)
    )
    return [_push_id(member) for member in members]


async def _registrations(redis, owner: str, names: list[str]):
    """Read the bounded set in two batches, including any dangling slots."""
    if not names:
        return []
    refs = [PREFIX + owner + ":" + name for name in names]
    keys = await redis.mget(refs)
    present = [key for key in keys if key]
    rows = dict(zip(present, await redis.mget(present), strict=True)) if present else {}
    return [
        (name, ref, key, json.loads(rows[key]) if rows.get(key) else None)
        for name, ref, key in zip(names, refs, keys, strict=True)
    ]


def _same_installation(
    key: str, record: list, login_device: str | None, firebase: str | None
) -> bool:
    if login_device and len(record) > 5 and record[5] == login_device:
        return True
    if firebase and record[3]:
        try:
            return secrets.compare_digest(
                _firebase_token(key, record[3]), firebase.encode()
            )
        except (InvalidTag, ValueError):
            # A legacy token that cannot be decrypted does not establish identity.
            return False
    return False


async def register(
    owner: str,
    device: str,
    firebase: str | None,
    *,
    games: bool = True,
    media: bool = False,
    login_device: str | None = None,
) -> str:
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
        names = await _device_ids(redis, devices, active_only=False)
        pipe = redis.pipeline()
        retained = 0
        # Older clients generated a new installation UUID on every LAN/Link switch.
        # Match only within this account. Never collapse two unknown installations.
        for name, old_ref, previous, record in await _registrations(
            redis, owner, names
        ):
            if record and record[:2] != [owner, name]:
                retained += 1
                continue
            if (
                record
                and name != device
                and not _same_installation(previous, record, login_device, firebase)
            ):
                retained += 1
                continue
            if previous:
                pipe.delete(previous, previous + ":logins", previous + ":reviews")
            pipe.delete(old_ref)
            pipe.zrem(devices, name)
        if retained >= 16:
            raise ValueError("Too many active Android devices")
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
        names = await _device_ids(redis, devices, active_only=False)
        refs = [PREFIX + owner + ":" + name for name in names]
        keys = [_push_id(key) for key in await redis.mget(refs) if key] if refs else []
        pipe = redis.pipeline()
        pipe.delete(devices, PREFIX + "state:" + owner, *refs, *keys)
        for key in keys:
            pipe.delete(key + ":logins", key + ":reviews")
        pipe.zrem(OWNERS, owner)
        pipe.publish(channel(owner), "revoked")
        await pipe.execute()


async def unregister(token: str) -> None:
    await _unregister_key(await get_redis(), credential_key(token))


async def _unregister_key(redis, key: str) -> None:
    raw = await redis.getdel(key)
    if raw:
        owner, device, *_ = json.loads(raw)
        await redis.delete(key + ":logins", key + ":reviews")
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
                row.get("parked", row["devices"] == 0),
                policy.enabled and row.get("input_idle_seconds", -1) >= threshold,
            )
            for row in rows
        )
    )


MEDIA_KINDS = {"movie", "episode", "song", "audio", "music", "audiobook", "audiobook_chapter"}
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


async def device_changed(
    owner: str, login_device: str, guid: str, removed: bool
) -> None:
    await _queue_notice(owner, ":logins", guid, login_device, removed)


async def review_changed(owner: str, guid: str) -> None:
    await _queue_notice(owner, ":reviews", guid)


async def _queue_notice(
    owner: str,
    suffix: str,
    guid: str,
    login_device: str | None = None,
    removed: bool = False,
) -> None:
    """Queue opaque identifiers for existing installations; FCM only wakes the app."""
    redis = await get_redis()
    devices = PREFIX + "devices:" + owner
    if not await redis.zcard(devices):
        return
    wake = False
    async with redis.lock(PREFIX + "enroll:" + owner, timeout=5, blocking_timeout=2):
        names = await _device_ids(redis, devices, active_only=True)
        for name, ref, key, record in await _registrations(redis, owner, names):
            if not record or record[:2] != [owner, name]:
                continue
            if login_device and len(record) > 5 and record[5] == login_device:
                if removed:
                    await redis.delete(key, ref, key + ":logins", key + ":reviews")
                    await redis.zrem(devices, name)
                continue
            if removed:
                await redis.lrem(key + suffix, 0, guid)
            elif _scopes(record).get("media"):
                pipe = redis.pipeline()
                pipe.lpush(key + suffix, guid)
                pipe.ltrim(key + suffix, 0, 24 if suffix == ":reviews" else 7)
                pipe.expire(key + suffix, 86400)
                await pipe.execute()
                wake = True
    if wake:
        await _wake_media(owner, redis)


async def pending_logins(token: str) -> list[str]:
    return await _pending(token, ":logins")


async def pending_reviews(token: str) -> list[str]:
    return await _pending(token, ":reviews")


async def _pending(token: str, suffix: str) -> list[str]:
    redis = await get_redis()
    key = credential_key(token) + suffix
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
    devices = await _device_ids(redis, PREFIX + "devices:" + owner, active_only=True)
    if not devices:
        return True
    async with httpx.AsyncClient(timeout=7, trust_env=False) as client:
        calls = []
        for name, _, key, record in await _registrations(redis, owner, devices):
            if record and record[:2] == [owner, name] and record[3] and _scopes(record).get(scope):
                calls.append(_wake_device(redis, client, key, record[3]))
        return all(await asyncio.gather(*calls))


async def _wake_device(
    redis, client: httpx.AsyncClient, key: str, ciphertext: str
) -> bool:
    try:
        token = _firebase_token(key, ciphertext).decode()
        cooldown = PREFIX + "cooldown:" + hashlib.sha256(token.encode()).hexdigest()
        if await redis.exists(cooldown):
            return False
        bridge = bridge_url()
        payload: dict[str, object] = {"token": token}
        if bridge == DEFAULT_BRIDGE:
            private = cloud.key()
            if private is None:
                # The local WebSocket signal was already delivered.
                return True
            # The bridge forwards only this proof to Link. A fresh nonce keeps
            # the signed fingerprint from becoming a stable device identifier.
            nonce = secrets.token_urlsafe(16)
            binding = cloud.encode(hashlib.sha256(f"{nonce}:{token}".encode()).digest())
            payload["proof"] = cloud.sign(private, "push-wake", binding, nonce=nonce)
        async with asyncio.timeout(8):
            response = await client.post(bridge + "/v1/wake", json=payload)
        if bridge == DEFAULT_BRIDGE and response.status_code == 403:
            # Unlinked servers use the direct path until the next registration.
            return True
        if response.status_code == 429:
            retry = int(response.headers.get("Retry-After", "60"))
            await redis.set(cooldown, "1", ex=max(1, min(86400, retry)))
            return False
        if response.status_code == 410:
            await _unregister_key(redis, key)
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
        try:
            rows, _ = await owned_sessions(owner, require_complete=True)
        except runners.Unavailable:
            return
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
            # even after Coordinator has dropped the last user session key.
            await redis.set(state, "pending", ex=86400)


async def sync_registered(policy: InactivitySettings) -> None:
    redis = await get_redis()
    now = time.time()
    await redis.zremrangebyscore(OWNERS, "-inf", now)
    for offset in range(0, await redis.zcard(OWNERS), 8):
        owners = [
            _push_id(owner) for owner in await redis.zrange(OWNERS, offset, offset + 7)
        ]
        if not owners:
            continue
        pending = await redis.mget([PREFIX + "pending-media:" + uid for uid in owners])
        revisions = {
            owner: _push_id(rev)
            for owner, rev in zip(owners, pending, strict=True)
            if rev
        }
        results = await asyncio.gather(
            *(_send_media(owner, redis, rev) for owner, rev in revisions.items()),
            *(sync_owner(owner, policy) for owner in owners),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, Exception):
                logger.warning(
                    "Session push reconciliation deferred (%s)", type(result).__name__
                )
