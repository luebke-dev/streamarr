"""Coordinator cloud gaming service — HTTP client for the Coordinator WebRTC server."""

import asyncio
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, cast
from urllib.parse import urljoin, urlparse, urlunparse

import httpx
from fastapi import HTTPException
from jose import jwt

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.http.http import (
    CONNECT_ONLY_EXCEPTIONS,
    get_pinned_async_client,
    host_key,
    request_with_resilience,
)
from streamarr.modules.computing.services import runners

logger = logging.getLogger(__name__)


def _breaker_key(host: runners.Host) -> str:
    """Per-host circuit-breaker key for the Coordinator service."""
    return f"coordinator:{host_key(host.url)}"


# Coordinator owns the actual timeout. Keep the Redis record for the longest
# supported reconnect window plus one reaper interval after the last live
# observation. This is a cache TTL, never a limit on the length of a game.
SESSION_BOOKKEEPING_SECONDS = 3600 + 60

COORDINATOR_URL = os.environ.get("COORDINATOR_URL", "http://coordinator:8080")
COORDINATOR_PUBLIC_URL = os.environ.get("COORDINATOR_PUBLIC_URL", "")
COORDINATOR_DEFAULT_RUNTIME_PROFILE = os.environ.get(
    "COORDINATOR_DEFAULT_RUNTIME_PROFILE", "gow-app"
)
COORDINATOR_JWT_SECRET = os.environ.get("COORDINATOR_JWT_SECRET", "")

# Audience the Coordinator server validates tokens against (see Rust fix S-M3).
# Minted on every backend-issued token so they pass the upcoming aud check.
COORDINATOR_JWT_AUDIENCE = "coordinator"

# A GOW cold start (image pull + container boot) can take well over the
# default 30s. Give ``/api/launch`` a generous *read* timeout so a slow —
# but succeeding — launch doesn't ReadTimeout into a 502 while Coordinator
# quietly finishes building the session (which would leave it orphaned).
# ``launch`` is non-idempotent, so a large timeout is the right lever here
# rather than a retry. ``connect`` stays short so a dead host fails fast.
COORDINATOR_LAUNCH_READ_TIMEOUT_SECS = float(
    os.environ.get("COORDINATOR_LAUNCH_READ_TIMEOUT_SECS", "180")
)

# One-shot guard so a missing-secret misconfiguration is logged loudly once
# instead of silently sending unauthenticated requests on every call.
_warned_missing_secret = False


def create_coordinator_token(
    user_id: str,
    expires_minutes: int = 30,
    scope: str | None = None,
    *,
    session_id: str | None = None,
    secret: str | None = None,
    preview: dict | None = None,
) -> str:
    """Create a short-lived JWT for authenticating with Coordinator.

    Returns an empty string when no shared secret is configured (auth
    disabled). In that case a warning is logged once so an accidentally
    unset ``COORDINATOR_JWT_SECRET`` — which would make Coordinator reject every
    request — is visible rather than silent.
    """
    global _warned_missing_secret
    key = COORDINATOR_JWT_SECRET if secret is None else secret
    if not key:
        if not _warned_missing_secret:
            logger.warning(
                "COORDINATOR_JWT_SECRET is not set; sending UNAUTHENTICATED "
                "requests to Coordinator. If Coordinator enforces auth every call "
                "will be rejected — set COORDINATOR_JWT_SECRET."
            )
            _warned_missing_secret = True
        return ""

    payload: dict = {
        "sub": user_id,
        "aud": COORDINATOR_JWT_AUDIENCE,
        "exp": datetime.now(UTC) + timedelta(minutes=expires_minutes),
        "iat": datetime.now(UTC),
    }
    if scope:
        payload["scope"] = scope
    if session_id:
        payload["sid"] = session_id
    if preview is not None:
        payload["preview"] = preview
    return jwt.encode(payload, key, algorithm="HS256")


async def session_host(session_id: str, record: dict | None = None) -> runners.Host:
    """Keep control, TURN, previews and reconnect on the owner even when it drains."""
    if record is None:
        record = await get_session_record(session_id)
    ident = (record or {}).get("runner_id", runners.PRIMARY)
    if ident == runners.PRIMARY:
        return runners.builtin()
    return await runners.by_id(ident)


@dataclass(frozen=True)
class SetupAccess:
    """Extra signed scope. An ordinary game gesture never has this capability."""

    attempt: uuid.UUID
    grant: uuid.UUID
    session_id: str

    def scope(self, owner: str, action: str, session_id: str) -> str:
        if (
            owner != f"setup-{self.attempt.hex}"
            or self.session_id != session_id
            or action not in ("snapshot", "keyboard-mouse")
        ):
            raise PermissionError("Mismatched setup grant")
        return f"coordinator:automation:{self.attempt}:{self.grant}:{session_id}"


async def session_endpoint(
    owner: str,
    session_id: str,
    action: Literal[
        "snapshot", "input", "keyboard-mouse", "party", "controller", "installation"
    ],
    *,
    setup: SetupAccess | None = None,
    node: runners.Host | None = None,
) -> tuple[str, dict[str, str]] | None:
    """Address exactly one action on the host that owns this game."""
    if not re.fullmatch(r"[a-f0-9]{16}", session_id):
        return None
    node = node or await session_host(session_id)
    scope = f"coordinator:{action}:{session_id}"
    if setup:
        scope += " " + setup.scope(owner, action, session_id)
    token = node.token(owner, scope, minutes=1)
    return f"{node.url}/api/{action}/{session_id}", {"Authorization": f"Bearer {token}"}


async def session_command(
    owner: str,
    session_id: str,
    action: Literal["party", "controller", "installation"],
    body: dict,
    *,
    node: runners.Host | None = None,
) -> dict:
    """This internal route accepts only an owner token scoped to one session."""
    try:
        endpoint = (
            await session_endpoint(str(owner), session_id, action, node=node)
            if node
            else await session_endpoint(str(owner), session_id, action)
        )
        if not endpoint:
            raise HTTPException(404, "Session not found")
        url, headers = endpoint
        client = await get_pinned_async_client(host_key(url), runner=True)
        response = await client.post(
            url,
            headers=headers,
            json=body,
            timeout=2.5,
            follow_redirects=False,
        )
        if response.status_code == 409:
            raise HTTPException(409, "No free player slot")
        if response.status_code == 404:
            raise HTTPException(404, "Session not found")
        if response.status_code == 400:
            raise HTTPException(400, "Invalid controller")
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise ValueError("Invalid game host response")
        return result
    except (
        httpx.HTTPError,
        TimeoutError,
        ValueError,
        OSError,
        runners.Unavailable,
    ) as exc:
        logger.warning("Game host unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "Game host unavailable") from None


_SNAPSHOT_LIMIT = 12 * 1024 * 1024


async def snapshot_frame(
    owner: str, session_id: str, *, setup: SetupAccess | None = None
) -> bytes | None:
    """Fetch one native JPEG. Never fall back to a cached notification image."""
    endpoint = (
        await session_endpoint(owner, session_id, "snapshot", setup=setup)
        if setup
        else await session_endpoint(owner, session_id, "snapshot")
    )
    if endpoint is None:
        return None
    url, headers = endpoint
    client = await get_pinned_async_client(host_key(url), runner=True)
    async with client.stream(
        "GET", url, headers=headers, timeout=5.0, follow_redirects=False
    ) as response:
        mime = (
            response.headers.get("content-type", "").partition(";")[0].strip().lower()
        )
        if response.status_code != 200 or mime != "image/jpeg":
            return None
        image = bytearray()
        async for part in response.aiter_bytes(chunk_size=65536):
            if len(image) + len(part) > _SNAPSHOT_LIMIT:
                return None
            image.extend(part)
        if not image.startswith(b"\xff\xd8\xff") or not image.endswith(b"\xff\xd9"):
            return None
        return bytes(image)


def _launch_options(
    policy: runners.Policy,
    app_id: str | None,
    app_env: dict[str, str] | None,
    *,
    build: dict | None = None,
) -> dict:
    from streamarr.modules.gaming.services.container_profiles import RUNNER_LIMITS

    environment = {
        key: value for key, value in (app_env or {}).items() if key not in RUNNER_LIMITS
    }
    options: dict = {}
    if environment:
        options["app_env"] = environment
    if _valve_apparmor(policy, environment, app_id, build=build):
        options["valve_apparmor"] = True
    return options


def _valve_apparmor(
    policy: runners.Policy,
    env: dict[str, str],
    app_id: str | None,
    *,
    build: dict | None = None,
) -> bool:
    """A host can opt into the fixed sandbox separately for each managed use."""
    if not app_id:
        return False
    if app_id.startswith("guest:"):
        # Only the two private installation phases have a separate, signed
        # build scope and setup owner. Ordinary guests never inherit this policy.
        return bool(
            build
            and build.get("phase") in {"setup", "test"}
            and policy.proton_apparmor
            and env.get("STREAMARR_GE_PROTON") == "1"
            and "STREAMARR_LAUNCHER" not in env
        )
    if "STREAMARR_LAUNCHER" in env:
        return bool(
            env["STREAMARR_LAUNCHER"] == "steam"
            and env.get("STREAMARR_LAUNCHER_BINDING")
            and policy.steam_apparmor
        )
    return env.get("STREAMARR_GE_PROTON") == "1" and policy.proton_apparmor


async def select_game_host(target: str | None = None) -> runners.Host:
    choices = await runners.candidates("gaming", fresh=True)
    if target is not None:
        choices = [host for host in choices if host.id == target]
    if not choices:
        raise runners.Unavailable("No eligible game runner is available")
    return choices[0]


async def preview_ticket(owner: str, sid: str, limits: dict) -> str | None:
    try:
        node = await session_host(sid)
        return node.token(
            owner,
            "coordinator:ws",
            session_id=f"preview:{sid}",
            minutes=1,
            preview=limits,
        )
    except runners.Unavailable:
        # Keep the user's session list available even without a preview.
        return None


async def _launch_host(
    media_id, build, target_host, docker_image, fresh
) -> runners.Host:
    if build:
        if not (media_id and docker_image and target_host and fresh):
            raise ValueError(
                "A managed build requires a new session on its selected host"
            )
        return await select_game_host(target_host)
    return await select_game_host() if media_id is not None else runners.builtin()


class ProfileInUse(Exception):
    """Another game or launch owns the same writable profile."""


async def launch_session(
    *,
    render_node: str | None = None,
    title: str = "Steam (GOW)",
    width: int = 1920,
    height: int = 1080,
    fps: int = 60,
    bitrate_kbps: int = 10000,
    controllers: int = 1,
    fresh: bool = False,
    couch: bool = False,
    packet_size: int = 1200,
    audio_channels: int = 2,
    user_id: str | None = None,
    app_id: str | None = None,
    runtime_profile: str | None = None,
    docker_image: str | None = None,
    app_env: dict[str, str] | None = None,
    app_mounts: list[dict] | None = None,
    keyboard_layout: str | None = None,
    mouse_speed: float | None = None,
    media_id: str | None = None,
    platform: str | None = None,
    build: dict | None = None,
    target_host: str | None = None,
) -> dict:
    """Launch a streaming session via Coordinator API.

    Returns the raw Coordinator response dict containing at least
    ``session_id`` and ``ws_url``.

    The ``user_id`` is also used as the Coordinator JWT subject so Coordinator can
    bind the session to the authenticated Streamarr user. Capability, device,
    mount, and container-name choices are resolved by Coordinator from a
    server-side ``runtime_profile``. ``docker_image`` is the only optional image
    override and is intended for values already validated by Streamarr.
    ``app_mounts`` carries sanctioned host→container bind mounts (each a
    ``{"host", "container", "ro"}`` dict) resolved from the admin-controlled
    container profile / per-game config; Coordinator enforces the host-path
    allowlist.

    The launch request goes through the shared resilience wrapper (retry +
    backoff on transient connect failures / 5xx, plus a per-host circuit
    breaker). Because ``/api/launch`` is **not** idempotent, retries are
    restricted to connection-level failures where the server cannot have
    processed the request, so a retry never spawns a duplicate session.

    When ``media_id`` is provided, launch and Redis bookkeeping are performed
    atomically: the freshly-launched session is recorded, and if recording
    fails the launch is rolled back (the orphaned Coordinator session is stopped
    and any partial Redis record released) before the error propagates — no
    verwaiste Session is left behind. When ``media_id`` is ``None`` the caller
    is responsible for bookkeeping (see :func:`record_session`) and behaviour
    is unchanged.
    """
    if not user_id:
        user_id = "streamarr-backend"
    node = await _launch_host(media_id, build, target_host, docker_image, fresh)
    if media_id is not None:
        choice = node.policy.gaming_gpu
        render_node = "software" if choice == "cpu" else "gpu:" + choice

    # Fail closed on the security-sensitive launch shape. A launch carrying an
    # admin-vetted ``docker_image`` / ``app_mounts`` proves that vetting to
    # Coordinator via the ``coordinator:image`` scope in a *signed* token. With no
    # ``COORDINATOR_JWT_SECRET`` the request would go out UNAUTHENTICATED and that
    # scope claim would be meaningless — anything that can reach the Coordinator
    # host could then drive container image/mount selection. Refuse rather than
    # send an unauthenticated image/mount-bearing request. (A default-profile
    # launch without image/mounts still works in local dev without a secret.)
    from streamarr.modules.gaming.services.container_profiles import (
        runner_limits,
    )

    limits = runner_limits(app_env or {})
    fps = min(fps, limits.pop("fps", fps))
    bitrate_kbps = min(bitrate_kbps, limits.pop("bitrate_kbps", bitrate_kbps))
    if (docker_image or app_mounts or limits) and not node.secret:
        raise RuntimeError(
            "Refusing to launch a container with a custom docker_image/app_mounts "
            "while COORDINATOR_JWT_SECRET is unset: the request would be "
            "unauthenticated and the coordinator:image scope meaningless. "
            "Set COORDINATOR_JWT_SECRET."
        )

    # Per-user persistent storage: Coordinator derives `apps_state/<app_id>`
    # from the `app_id` field we pass below, and handles both the local
    # mkdir and the bind mount at `/home/retro`. No mount injection needed.

    payload = {
        "title": title,
        "width": width,
        "height": height,
        "fps": fps,
        "bitrate_kbps": bitrate_kbps,
        "controllers": controllers,
        "packet_size": packet_size,
        "audio_channels": audio_channels,
        "runtime_profile": runtime_profile or COORDINATOR_DEFAULT_RUNTIME_PROFILE,
        "start_virtual_compositor": True,
        "start_audio_server": True,
    }
    scope = "coordinator:image coordinator:couch" if couch else "coordinator:image"
    if build:
        payload["build"] = build
        scope += f" coordinator:build:{uuid.UUID(build['attempt'])}"
    if fresh:
        payload["fresh"] = True
    if render_node:
        payload["render_node"] = render_node
    # Per-app state identifier. Defaults to `{user_id}-default` when
    # `app_id` wasn't supplied so each user still gets an isolated
    # `/home/retro` regardless of which game they launch. Callers that want
    # per-game isolation (e.g. separate saves per game) pass an explicit
    # `<user_id>-<game_guid>` style id.
    effective_app_id = app_id or f"{user_id}-default"
    payload["app_id"] = effective_app_id
    if docker_image:
        payload["docker_image"] = docker_image
    if limits:
        payload["runner_limits"] = limits
    payload.update(_launch_options(node.policy, effective_app_id, app_env, build=build))
    # Sanctioned per-game/profile host→container bind mounts (e.g. a Wine game
    # folder), resolved from the container profile + extra_data.coordinator.mounts.
    # Sent as the new ``app_mounts`` field only when non-empty; the deprecated
    # raw ``mounts`` field is intentionally not used. Each entry is a
    # ``{"host": str, "container": str, "ro": bool}`` dict. Like ``docker_image``
    # these are admin-mediated (profiles/extra_data are admin/superuser-set), so
    # they ride the same ``coordinator:image`` scope; Coordinator enforces the
    # authoritative host-path allowlist.
    if app_mounts:
        payload["app_mounts"] = app_mounts
    if keyboard_layout:
        payload["keyboard_layout"] = keyboard_layout
    if mouse_speed is not None:
        payload["mouse_speed"] = mouse_speed

    logger.info(
        "Launching Coordinator session title=%r profile=%s image=%s resolution=%dx%d",
        title,
        payload["runtime_profile"],
        docker_image or "<default>",
        width,
        height,
    )
    launch_timeout = httpx.Timeout(
        connect=10.0,
        read=COORDINATOR_LAUNCH_READ_TIMEOUT_SECS,
        write=10.0,
        pool=10.0,
    )
    async with httpx.AsyncClient(timeout=launch_timeout, trust_env=False) as client:
        resp = await request_with_resilience(
            lambda: client.post(
                f"{node.url}/api/launch",
                json=payload,
                # `coordinator:image` marks the backend as having vetted the
                # container image server-side (it always comes from an
                # admin-managed container profile or a superuser-set per-game
                # override, never from the end user), which the Coordinator S-C1
                # gate requires for any `docker_image`.
                headers={
                    **(node.headers(user_id, scope) if node.secret else {}),
                    **({"X-Streamarr-Media-Id": media_id} if media_id else {}),
                },
            ),
            breaker_key=_breaker_key(node),
            # Non-idempotent POST: only retry when the request provably never
            # reached the server, so we never launch a duplicate session.
            retry_exceptions=CONNECT_ONLY_EXCEPTIONS,
            # ...and never replay a 5xx response either: the server may have
            # already spawned the session, so a retry could duplicate it.
            retry_on_server_error=False,
        )
        if resp.status_code == 423:
            raise ProfileInUse
        resp.raise_for_status()
        data = resp.json()
        if (app_env or {}).get("STREAMARR_LAUNCHER_BINDING"):
            data["profile_host"] = node.id
        data["websocket_url"] = session_websocket_url(
            data.get("session_id", ""), node.id, data.get("ws_url")
        )
        logger.info(
            "Coordinator session launched session_id=%s", data.get("session_id")
        )

    # Optional atomic bookkeeping: record the session and roll back the launch
    # if recording fails, so a Coordinator-side session is never left orphaned.
    if media_id is not None:
        session_id = data.get("session_id")
        try:
            await record_session(
                user_id=user_id,
                session_id=session_id,
                media_id=media_id,
                runner_id=node.id,
                app_id=effective_app_id,
                platform=platform,
            )
        except Exception as exc:
            logger.error(
                "Coordinator bookkeeping failed for session_id=%s; rolling back: %s",
                session_id,
                exc,
            )
            await _rollback_launch(session_id, user_id=user_id, node=node)
            raise

    return data


async def _rollback_launch(
    session_id: str | None, *, user_id: str, node: runners.Host
) -> None:
    """Best-effort cleanup of a launched-but-unrecorded Coordinator session.

    Releases any partial Redis bookkeeping and asks Coordinator to tear down the
    container so a failed bookkeeping step doesn't leave a verwaiste Session.
    Both steps are best-effort — rollback must never mask the original error.
    """
    if not session_id:
        return
    try:
        await release_session(session_id)
    except Exception:
        logger.warning(
            "rollback: failed to release redis record for session_id=%s",
            session_id,
            exc_info=True,
        )
    try:
        await stop_session(session_id, user_id=user_id, node=node, end=True)
    except Exception:
        logger.warning(
            "rollback: failed to stop orphaned coordinator session_id=%s",
            session_id,
            exc_info=True,
        )


def _device_state(state: dict, device: dict, now: float) -> tuple[dict, bool]:
    """Track responsive players only. Coordinator still enforces admission and ownership."""
    clients = {
        k: v for k, v in state.get("clients", {}).items() if now - v["seen"] < 12
    }
    current = device["id"]
    action = device["action"]
    target = device.get("target")
    owner = state.get("owner")
    if owner not in clients:
        owner = None
    if current not in clients and len(clients) >= 2:
        # A dropped socket can be replaced before its heartbeat expires.
        del clients[min(clients, key=lambda k: clients[k]["seen"])]
    row = clients.setdefault(current, {"kind": device["kind"]})
    row["seen"] = now
    if not row.get("disconnect"):
        if action == "listen" or (action == "join" and not row.get("joined")):
            owner = current
        row["joined"] = True
        if action == "disconnect" and target in clients and target != current:
            clients[target]["disconnect"] = True
    writer = owner == current or not owner
    if action == "leave":
        clients.pop(current)
    available = [k for k, v in clients.items() if not v.get("disconnect")]
    if owner not in available:
        owner = available[0] if available else None
    return {"clients": clients, "owner": owner}, writer and not row.get("disconnect")


async def get_session_context(sid: str) -> dict:
    redis = await get_redis()
    context = {
        k: json.loads(v)
        for k, v in (await redis.hgetall(f"{_session_key(sid)}:context")).items()
    }
    updated = context.pop("media_updated_at", None)
    if updated and context.get("media"):
        context["media_age_seconds"] = max(0, time.time() - updated)
    return context


def active_companion(media, age):
    return bool(
        isinstance(media, dict)
        and media.get("guid")
        and media.get("kind") in ("movie", "episode", "song")
        and not media.get("paused")
        and not media.get("parked")
        and 0 <= age <= 12
    )


async def request_companion_stop(sid: str, playback_id: str, guid: str):
    redis = await get_redis()
    await redis.set(f"{_session_key(sid)}:stop:{playback_id}", guid, ex=12)


async def update_session_context(
    sid: str, values: dict, device: dict | None = None
) -> dict | None:
    """Atomically select one audio and PiP publisher across backend workers."""
    from redis.exceptions import WatchError

    redis = await get_redis()
    key = f"{_session_key(sid)}:context"
    peers = f"{_session_key(sid)}:devices"
    async with redis.pipeline() as pipe:
        while True:
            try:
                payload = values.copy()
                state = None
                if device:
                    await pipe.watch(peers)
                    previous = json.loads(await pipe.get(peers) or "{}")
                    state, writer = _device_state(previous, device, time.time())
                    if not writer:
                        payload.pop("media", None)
                    pipe.multi()
                    pipe.set(peers, json.dumps(state), ex=12)
                if "fps" in payload:
                    payload["sampled_at"] = time.time()
                    payload["client_kind"] = device.get("kind") if device else None
                if "media" in payload:
                    payload["media_updated_at"] = time.time()
                if payload:
                    pipe.hset(
                        key, mapping={k: json.dumps(v) for k, v in payload.items()}
                    )
                pipe.expire(_session_key(sid), SESSION_BOOKKEEPING_SECONDS + 60)
                pipe.expire(key, SESSION_BOOKKEEPING_SECONDS if device else 120)
                media = payload.get("media") or {}
                playback_id = media.get("playback_id")
                if state and playback_id:
                    pipe.get(f"{_session_key(sid)}:stop:{playback_id}")
                results = await pipe.execute()
                if state and playback_id and results[-1] == media["guid"]:
                    state["stop_playback_id"] = playback_id
                return state
            except WatchError:
                continue


def _build_snapshot(result: dict) -> bool:
    # A previous Coordinator may respond with its in-memory list. Only a
    # successful inventory from Docker can prove that a version is idle.
    if result.get("builds_checked") is not True or not isinstance(
        result.get("sessions"), list
    ):
        return False
    for row in result["sessions"]:
        if not isinstance(row, dict):
            return False
        attempt = uuid.UUID(str(row["build_attempt"]))
        if row.get("user_id") != f"setup-{attempt.hex}":
            uuid.UUID(str(row["user_id"]))
        if not re.fullmatch(r"[a-f0-9]{16}", row["session_id"]):
            return False
    return True


async def _game_snapshots(
    user: str, scope: str
) -> tuple[list[dict], dict[str, list], set[str]]:
    """Collect live sessions from every runner, including hosts draining games."""
    hosts = await runners.hosts()

    async def fetch(node):
        if not node.secret:
            return None
        try:
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
                response = await client.get(
                    f"{node.url}/api/sessions", headers=node.headers(user, scope)
                )
                response.raise_for_status()
                result = response.json()
                if "coordinator:builds" in scope and (
                    not isinstance(result, dict) or not _build_snapshot(result)
                ):
                    return None
                sessions = [dict(row, runner_id=node.id) for row in result["sessions"]]
                if not all(isinstance(row.get("session_id"), str) for row in sessions):
                    return None
                return sessions, result.get("ice_servers", [])
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            return None

    snapshots = await asyncio.gather(*(fetch(h) for h in hosts))
    rows, ice, unavailable = [], {}, set()
    for node, snapshot in zip(hosts, snapshots, strict=True):
        if snapshot is None:
            unavailable.add(node.id)
        else:
            rows.extend(snapshot[0])
            ice[node.id] = snapshot[1]
    if hosts and not ice:
        raise runners.Unavailable("Game runners unavailable")
    return rows, ice, unavailable


async def installation_snapshots() -> tuple[list[dict], set[str], set[str]]:
    """Only registered, responding hosts can confirm that a pinned version ended."""
    rows, responded, missing = await _game_snapshots(
        "installations", "coordinator:monitor coordinator:builds"
    )
    return [row for row in rows if row.get("build_attempt")], set(responded), missing


async def monitored_sessions(admin_id: str, *, timing: bool = False) -> list[dict]:
    """Read the live workload list without reserving, repairing or releasing slots."""
    rows, _, _ = await _game_snapshots(admin_id, "coordinator:monitor")
    if not rows:
        return []

    fields = (
        "sampled_at",
        "client_kind",
        "resolution",
        "fps",
        "ping",
        "loss",
        "codec",
        "mbps",
    )
    redis = await get_redis()
    async with redis.pipeline(transaction=False) as pipe:
        for row in rows:
            key = _session_key(row["session_id"])
            pipe.hmget(key, "user_id", "started_at", "runner_id", "platform")
            pipe.hmget(f"{key}:context", *fields, "media", "media_updated_at")
        records = await pipe.execute()

    now = time.time()
    items = []
    for row, (owner, start, pinned, platform), sample in zip(
        rows, records[::2], records[1::2], strict=True
    ):
        if pinned and pinned != row["runner_id"]:
            continue
        item = {
            k: row.get(k)
            for k in (
                "session_id",
                "runner_id",
                "user_id",
                "title",
                "devices",
                "input_idle_seconds",
                "target_kbps",
            )
        }
        if timing:
            item["media_id"] = row.get("media_id")
            if owner == row["user_id"] and platform:
                item["platform"] = platform
            item.update(_session_times(row))
        if row.get("capture") in ("Vulkan", "CUDA", "CPU"):
            item["capture"] = row["capture"]
        if owner == row["user_id"]:
            if start:
                item["duration_seconds"] = max(0, int(now - float(start)))
            sample, raw_media, updated = sample[:-2], sample[-2], sample[-1]
            if row["devices"] and raw_media and updated:
                media = json.loads(raw_media)
                if active_companion(media, now - float(updated)):
                    item["companion"] = {
                        k: media[k]
                        for k in (
                            "guid",
                            "kind",
                            "position",
                            "duration",
                            "playback_id",
                            "encoder_ref",
                        )
                        if k in media
                    }
            if row["devices"] and sample[0] and now - float(sample[0]) < 15:
                item["stats"] = {
                    k: json.loads(v)
                    for k, v in zip(fields, sample, strict=True)
                    if v is not None
                }
        items.append(item)
    return sorted(items, key=lambda item: (-item["devices"], item["session_id"]))


def _session_times(row: dict) -> dict:
    # The Coordinator owns the clock. Input inactivity includes cutscenes
    # and the Redis reservation also includes time spent parked.
    parked = row.get("parked", row["devices"] == 0)
    times = {"parked": parked}
    for key in ("play_seconds", "parked_seconds", "park_remaining_seconds"):
        value = row.get(key)
        if (key == "play_seconds" or parked) and type(value) is int and value >= 0:
            times[key] = value
    return times


async def owned_sessions(
    user_id: str, *, previews: bool = False, require_complete: bool = False
) -> tuple[list[dict], list[dict]]:
    """Intersect the live owner-scoped workload list with Streamarr's media records."""
    scope = "coordinator:list coordinator:preview" if previews else "coordinator:list"
    rows, ice, unavailable = await _game_snapshots(user_id, scope)
    redis = await get_redis()
    items = []
    for row in rows:
        sid = row["session_id"]
        record = await get_session_record(sid)
        # The idle-timeout Redis entry can expire during long, active games.
        if not record and row.get("media_id"):
            await record_session(
                user_id=user_id,
                session_id=sid,
                media_id=row["media_id"],
                runner_id=row["runner_id"],
                app_id=row.get("app_id"),
            )
            record = await get_session_record(sid)
        if not record or record["user_id"] != user_id or not record.get("media_id"):
            continue
        if record.get("runner_id", runners.PRIMARY) != row["runner_id"]:
            continue
        if row.get("media_id") and row["media_id"] != record["media_id"]:
            continue
        context = await get_session_context(sid)
        items.append(
            {
                "session_id": sid,
                "media_id": record["media_id"],
                **({"platform": record["platform"]} if record.get("platform") else {}),
                "title": row["title"],
                "devices": row["devices"],
                # A party guest does not consume one of the owner's device slots.
                **_session_times(row),
                **(
                    {"local_pads": row["local_pads"]}
                    if row.get("local_pads") in (2, 3, 4)
                    else {}
                ),
                "context": context,
                "input_idle_seconds": row.get("input_idle_seconds", -1),
                **(
                    {"preview": row["preview"]}
                    if previews and row.get("preview")
                    else {}
                ),
            }
        )
    # A shared game's final disconnect can expire entirely inside Coordinator.
    # Only reconcile after a successful live snapshot. Exclude launches in flight.
    live = {row["session_id"] for row in rows}
    key = _user_set_key(user_id)
    now = time.time()
    check_recent = bool(unavailable and require_complete)
    # redis-py also types the unscored response. With scores every row is
    # a (session ID, timestamp) pair.
    scored = await redis.zrangebyscore(
        key, "-inf", now if check_recent else now - 60, withscores=True
    )
    for value, started in cast(list[tuple[str | bytes, float]], scored):
        sid = value.decode() if isinstance(value, bytes) else value
        if sid.startswith("reserve:"):
            continue
        if sid not in live:
            if unavailable:
                prior = await get_session_record(sid)
                if not prior or prior.get("runner_id", runners.PRIMARY) in unavailable:
                    if require_complete:
                        # Keep the last notification until the owner host can
                        # confirm that the session really ended.
                        raise runners.Unavailable("Incomplete game snapshot")
                    continue
            if started <= now - 60:
                await redis.zrem(key, sid)
        else:
            # Keep long-running sessions in the concurrency count. XX and
            # EXPIRE cannot resurrect a stop that raced the live snapshot.
            pipe = redis.pipeline()
            pipe.zadd(key, {sid: now}, xx=True)
            pipe.expire(key, SESSION_BOOKKEEPING_SECONDS + 60)
            pipe.expire(_session_key(sid), SESSION_BOOKKEEPING_SECONDS + 60)
            await pipe.execute()
    # Per-session relay requests resolve fresh TURN data on their own host.
    return items, ice.get(runners.PRIMARY, next(iter(ice.values()), []))


def session_websocket_url(
    session_id: str, runner_id: str = runners.PRIMARY, ws_url: str | None = None
) -> str:
    # Remote hosts use the Streamarr proxy. Never send a join ticket to an
    # address supplied by an additional runner, including on reconnect.
    path = f"/api/coordinator-ws/{session_id}"
    return (
        _browser_websocket_url(ws_url or path) if runner_id == runners.PRIMARY else path
    )


async def stop_session(
    session_id: str,
    *,
    user_id: str,
    admin: bool = False,
    end: bool = False,
    expected_parked: bool | None = None,
    node: runners.Host | None = None,
) -> dict:
    """Stop an active Coordinator streaming session."""
    body: dict[str, str | bool] = {"session_id": session_id}
    if expected_parked is not None:
        body["expected_parked"] = expected_parked
    scopes = []
    if admin:
        scopes.append("coordinator:admin")
    if end:
        scopes.append("coordinator:end")
        if re.fullmatch(r"setup-[a-f0-9]{32}", str(user_id)):
            if not re.fullmatch(r"[a-f0-9]{16}", session_id):
                raise ValueError("Invalid installation session")
            scopes.append(f"coordinator:installation:{session_id}")
    logger.info("Stopping Coordinator session session_id=%s", session_id)
    node = node or await session_host(session_id)
    async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
        resp = await request_with_resilience(
            lambda: client.post(
                f"{node.url}/api/stop",
                json=body,
                headers=node.headers(user_id, scope=" ".join(scopes) or None),
            ),
            breaker_key=_breaker_key(node),
        )
        resp.raise_for_status()
        logger.info("Coordinator session stopped session_id=%s", session_id)
        return resp.json()


async def get_stats(session_id: str, *, user_id: str, admin: bool = False) -> dict:
    """Get container stats for an active Coordinator session."""
    logger.debug("Fetching Coordinator stats for session_id=%s", session_id)
    node = await session_host(session_id)
    async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
        resp = await request_with_resilience(
            lambda: client.get(
                f"{node.url}/api/stats/{session_id}",
                headers=node.headers(
                    user_id, scope="coordinator:admin" if admin else None
                ),
            ),
            breaker_key=_breaker_key(node),
        )
        resp.raise_for_status()
        return resp.json()


# ── Active-session bookkeeping (Redis) ─────────────────────────────────────
#
# Coordinator itself keeps no per-user state, so the backend tracks active
# sessions to enforce ``permissions.max_game_streams`` and to feed the
# game stream into the user's viewing history.
#
# Layout:
#   streamarr:coordinator:user:{user_id}        (sorted set; score = started_ts,
#                                            member = session_id)
#   streamarr:coordinator:session:{session_id}  (hash; user_id, media_id,
#                                            started_ts) — TTL refreshed
#                                            on writes


def _user_set_key(user_id: str) -> str:
    return f"streamarr:coordinator:user:{user_id}"


def _session_key(session_id: str) -> str:
    return f"streamarr:coordinator:session:{session_id}"


async def reserved_media_ids() -> set[str]:
    """Protect parked games and their PiP media without using an admin identity."""
    redis = await get_redis()
    prefix = _session_key("")
    keys = [
        key
        async for key in redis.scan_iter(match=_session_key("*"), count=128)
        if ":" not in key[len(prefix) :]
    ]
    if not keys:
        return set()
    async with redis.pipeline(transaction=False) as pipe:
        for key in keys:
            pipe.hget(key, "media_id")
            pipe.hget(f"{key}:context", "media")
        results = await pipe.execute()
    media = {guid for guid in results[::2] if guid}
    for raw in results[1::2]:
        companion = json.loads(raw) if raw else None
        if companion and companion.get("guid"):
            media.add(str(companion["guid"]))
    return media


# Atomic reserve-a-slot: prune stale entries, and only if the user is still
# below the cap, add a short-lived reservation placeholder to the active-set
# and return the (post-prune, pre-reserve) count. Returns -1 when the cap is
# already reached. Doing the prune+check+add in a single Lua script closes the
# TOCTOU window between counting and launching two concurrent sessions.
_RESERVE_SLOT_LUA = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, ARGV[1])
if ARGV[6] ~= '' then
    local pending = 'reserve:' .. ARGV[6] .. ':'
    for _, sid in ipairs(redis.call('ZRANGE', KEYS[1], 0, -1)) do
        if string.sub(sid, 1, #pending) == pending then
            return -2
        end
        if string.sub(sid, 1, 8) ~= 'reserve:' then
            local session = redis.call('HMGET', ARGV[8] .. sid, 'app_id', 'media_id')
            if session[1] == ARGV[6] and session[2] ~= ARGV[7] then
                return -2
            end
        end
    end
end
local count = redis.call('ZCARD', KEYS[1])
if count >= tonumber(ARGV[2]) then
    return -1
end
redis.call('ZADD', KEYS[1], ARGV[3], ARGV[4])
redis.call('EXPIRE', KEYS[1], ARGV[5])
return count
"""


async def reserve_session_slot(
    user_id: str, max_streams: int, *, app_id: str = "", media_id: str = ""
) -> str | None:
    """Atomically reserve a concurrency slot for a new session.

    Returns a reservation token that counts toward ``max_game_streams`` until
    it is either superseded by the real :func:`record_session` entry or freed
    with :func:`release_session_slot`. Returns ``None`` when the user is
    already at the cap, so the caller can reject the launch before starting a
    Coordinator session. This closes the count→check→launch TOCTOU gap.
    """

    r = await get_redis()
    now = time.time()
    # One atomic reservation covers all runners sharing this user's storage.
    # An abandoned launch only needs to survive the request timeout and cleanup.
    token = f"reserve:{app_id}:{uuid.uuid4().hex}"
    pending_ttl = min(
        SESSION_BOOKKEEPING_SECONDS, COORDINATOR_LAUNCH_READ_TIMEOUT_SECS + 60
    )
    result = await r.eval(
        _RESERVE_SLOT_LUA,
        1,
        _user_set_key(user_id),
        now - SESSION_BOOKKEEPING_SECONDS,
        max_streams,
        now - SESSION_BOOKKEEPING_SECONDS + pending_ttl,
        token,
        SESSION_BOOKKEEPING_SECONDS + 60,
        app_id,
        media_id,
        _session_key(""),
    )
    if int(result) == -2:
        raise ProfileInUse
    if int(result) < 0:
        return None
    return token


async def release_session_slot(user_id: str, token: str) -> None:
    """Free a reservation placeholder created by :func:`reserve_session_slot`."""
    if not token:
        return

    r = await get_redis()
    await r.zrem(_user_set_key(user_id), token)


async def record_session(
    *,
    user_id: str,
    session_id: str,
    media_id: str,
    runner_id: str = runners.PRIMARY,
    app_id: str | None = None,
    platform: str | None = None,
) -> float:
    """Record a freshly-launched coordinator session for ``user_id``.

    Returns the start timestamp (epoch seconds) so callers can correlate
    it with viewing-history updates.
    """

    r = await get_redis()
    started_at = time.time()
    user_key = _user_set_key(user_id)
    sess_key = _session_key(session_id)

    pipe = r.pipeline()
    pipe.zadd(user_key, {session_id: started_at})
    pipe.expire(user_key, SESSION_BOOKKEEPING_SECONDS + 60)
    pipe.hset(
        sess_key,
        mapping={
            "user_id": user_id,
            "media_id": media_id,
            "platform": platform or "",
            "app_id": app_id or "",
            "runner_id": runner_id,
            "started_at": str(started_at),
        },
    )
    pipe.expire(sess_key, SESSION_BOOKKEEPING_SECONDS + 60)
    await pipe.execute()
    return started_at


async def release_session(session_id: str) -> dict | None:
    """Remove tracking entries for a stopped session.

    Returns the recorded session metadata (``user_id``, ``media_id``,
    ``started_at``) or ``None`` if no record exists — callers use this
    to update viewing history after the stream ends.
    """

    r = await get_redis()
    sess_key = _session_key(session_id)
    # get_redis enables decode_responses for both hash keys and values.
    data = cast(dict[str, str], await r.hgetall(sess_key))
    if not data:
        return None

    user_id = data.get("user_id")
    pipe = r.pipeline()
    if user_id:
        pipe.zrem(_user_set_key(user_id), session_id)
    pipe.delete(sess_key, f"{sess_key}:context", f"{sess_key}:devices")
    await pipe.execute()

    try:
        started_at = float(data.get("started_at", "0"))
    except ValueError:
        started_at = 0.0
    return {
        "user_id": user_id,
        "media_id": data.get("media_id"),
        "started_at": started_at,
    }


async def get_session_record(session_id: str) -> dict | None:
    """Return Streamarr's Redis metadata for a Coordinator session."""

    r = await get_redis()
    data = await r.hgetall(_session_key(session_id))
    return data or None


def _browser_websocket_url(ws_url: str) -> str:
    """Return a browser-usable WebSocket URL or same-origin relative path."""
    if not ws_url:
        return ""
    if ws_url.startswith("ws://") or ws_url.startswith("wss://"):
        return ws_url
    if not COORDINATOR_PUBLIC_URL:
        return ws_url

    absolute = urljoin(COORDINATOR_PUBLIC_URL.rstrip("/") + "/", ws_url.lstrip("/"))
    parsed = urlparse(absolute)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return urlunparse(parsed._replace(scheme=scheme))


async def _runner_request(
    admin_id: str, *, settings: dict | None = None, host: str = runners.PRIMARY
) -> dict:
    node = runners.builtin() if host == runners.PRIMARY else await runners.by_id(host)
    if not node.secret:
        raise RuntimeError("Runner administration requires signed requests")
    write = settings is not None
    action, scope = ("settings", "configure") if write else ("inventory", "inventory")
    async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
        response = await client.request(
            "PUT" if write else "GET",
            f"{node.url}/api/runner-{action}",
            headers=node.headers(admin_id, scope=f"coordinator:{scope}"),
            json=settings,
        )
        response.raise_for_status()
        return response.json()


async def runner_inventory(admin_id: str, host: str = runners.PRIMARY) -> dict:
    return await _runner_request(admin_id, host=host)


async def save_runner_settings(
    admin_id: str, settings: dict, host: str = runners.PRIMARY
) -> dict:
    return await _runner_request(admin_id, settings=settings, host=host)
