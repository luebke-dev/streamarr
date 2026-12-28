"""Host policy shared by gaming, playback and analysis.

The bundled runner's endpoint and credential belong to the deployment.
Additional runner credentials are sealed independently and never serialized
by the admin response. Only IDs are attached to a session or exposed to a player.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import itertools
import os
import re
import socket
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit

import httpx
from cachetools import TTLCache
from cryptography.exceptions import InvalidTag
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    computed_field,
    field_validator,
)

from streamarr.core.credentials import credential_cipher
from streamarr.core.database import sessionmanager
from streamarr.infrastructure.http.http import get_pinned_async_client
from streamarr.modules.computing.services.transcoding import HostTranscoding
from streamarr.modules.settings.services.store import SettingsService

PRIMARY = "default"
STORAGE_KEY = "computing.coordinator_hosts"
Role = Literal["gaming", "files", "video", "analysis"]
ROLES: tuple[Role, ...] = ("gaming", "files", "video", "analysis")
_selection = itertools.count()
_samples: TTLCache[tuple[str, str], Capabilities] = TTLCache(maxsize=64, ttl=3)
_unavailable: TTLCache[tuple[str, str], bool] = TTLCache(maxsize=64, ttl=15)
_sampling: dict[tuple, asyncio.Task] = {}
_ACCEL = r"^(auto|cpu|[a-f0-9]{16})$"
_ID = r"^(default|[a-f0-9]{32})$"


class Unavailable(RuntimeError):
    """No authorized host can accept the requested operation."""


def endpoint(value: str) -> str:
    """A base origin only. Never copy client userinfo, paths or query strings."""
    parts = urlsplit(value)
    host = parts.hostname
    if (
        parts.scheme not in ("http", "https")
        or not host
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or parts.path not in ("", "/")
        or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,252}", host)
        or not re.fullmatch(r"[a-zA-Z0-9.-]+(:[0-9]+)?", parts.netloc)
        or ".." in host
        or parts.port == 0
    ):
        raise ValueError("Expected the HTTP(S) origin of a Coordinator runner")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        if (
            host == "localhost"
            or host.endswith(".localhost")
            or host.replace(".", "").isdecimal()
        ):
            raise ValueError("Use a runner hostname")
        private = (
            ".local",
            ".lan",
            ".internal",
            ".home.arpa",
            ".svc",
            ".svc.cluster.local",
        )
        if parts.scheme == "http" and "." in host and not host.endswith(private):
            raise ValueError("Use HTTPS for public hostnames")
    else:
        if (
            addr.is_link_local
            or addr.is_loopback
            or addr.is_multicast
            or addr.is_unspecified
            or addr.is_reserved
        ):
            raise ValueError("Invalid runner address")
        if not addr.is_private and parts.scheme != "https":
            raise ValueError("Use HTTPS outside a private network")
    port = parts.port
    if (parts.scheme, port) in (("http", 80), ("https", 443)):
        port = None
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=_ID)
    revision: int = Field(default=0, ge=0, strict=True)
    name: str = Field(default="", max_length=80)
    roles: list[Role] = Field(
        default_factory=lambda: list(ROLES), max_length=len(ROLES)
    )
    gaming_gpu: str = Field(default="auto", pattern=_ACCEL)
    steam_apparmor: bool = Field(default=False, strict=True)
    proton_apparmor: bool = Field(default=False, strict=True)
    video_gpu: str = Field(default="auto", pattern=_ACCEL)
    max_transcodes: int = Field(default=0, ge=0, le=64, strict=True)
    transcoding: HostTranscoding = Field(default_factory=HostTranscoding)

    @field_validator("roles")
    @classmethod
    def unique(cls, v):
        if len(set(v)) != len(v):
            raise ValueError("Duplicate role")
        return v

    @field_validator("name")
    @classmethod
    def clean(cls, v):
        if any(not c.isprintable() for c in v):
            raise ValueError("Invalid runner name")
        return v.strip()


class Stored(Policy):
    url: str = ""
    sealed: str = Field(default="", repr=False)


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=1, max_length=320)
    secret: SecretStr = Field(repr=False)
    roles: list[Role] = Field(default_factory=list, max_length=len(ROLES))

    @field_validator("name")
    @classmethod
    def validate_name(cls, v):
        if not v.strip():
            raise ValueError("Missing runner name")
        return Policy.clean(v)

    @field_validator("url")
    @classmethod
    def validate_url(cls, v):
        return endpoint(v.strip())


Codec = Literal["h264", "hevc", "av1", "vp9"]
CODECS: tuple[Codec, ...] = ("h264", "hevc", "av1", "vp9")


class Device(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9]{16}$")
    # Only for upgrading old installations. Do not expose host paths to clients.
    aliases: list[str] = Field(default_factory=list, max_length=6, exclude=True)
    vendor: Literal["Intel", "AMD", "NVIDIA"]
    name: str = Field(max_length=180)
    roles: list[Literal["gaming", "video", "ai"]]
    encoders: list[Codec]
    decode: dict[Codec, bool] = Field(default_factory=dict)
    tested: int | None = Field(default=None, ge=0)
    probing: bool = False
    encoder: Literal["nvenc", "qsv", "vaapi"] | None = None
    memory: int | None = Field(default=None, ge=0)

    @computed_field
    def codecs(self) -> dict[str, dict[str, bool | None]] | None:
        if not self.tested:
            return None
        return {
            codec: {
                "encode": codec in self.encoders if codec != "vp9" else None,
                "decode": self.decode.get(codec),
            }
            for codec in CODECS
        }


class Capabilities(BaseModel):
    protocol: Literal[1]
    hostname: str = Field(max_length=80)
    roles: list[Role]
    devices: list[Device] = Field(max_length=128)
    games: int = Field(ge=0)
    game_limit: int = Field(ge=0)
    transcodes: int = Field(ge=0)
    optimizations: int = Field(default=0, ge=0)
    analysis: int = Field(ge=0)
    encoders: list[str]
    runtime: Literal["docker", "kubernetes"]
    valve_apparmor: bool = False


def _context(id: str, url: str) -> bytes:
    return f"{id}/{url}".encode()


def _cipher():
    # This is the original key derivation domain, independent of the service name.
    # Changing it invalidates credentials for registered hosts.
    return credential_cipher(b"streamarr/lightrays/v1")


def seal(id: str, url: str, secret: str) -> str:
    nonce = os.urandom(12)
    return base64.urlsafe_b64encode(
        nonce + _cipher().encrypt(nonce, secret.encode(), _context(id, url))
    ).decode()


@dataclass(frozen=True)
class Host:
    policy: Policy
    url: str
    secret: str = field(repr=False)

    @property
    def id(self) -> str:
        return self.policy.id

    def token(
        self,
        user: str,
        scope: str | None,
        *,
        session_id: str | None = None,
        minutes: int = 2,
        preview: dict | None = None,
    ) -> str:
        from streamarr.modules.gaming.services.coordinator import (
            create_coordinator_token,
        )

        if not self.secret:
            raise Unavailable("The runner has no credential")
        return create_coordinator_token(
            user,
            scope=scope,
            session_id=session_id,
            secret=self.secret,
            expires_minutes=minutes,
            **({"preview": preview} if preview is not None else {}),
        )

    def headers(
        self, user: str = "streamarr", scope: str | None = "coordinator:media"
    ) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(user, scope)}"}

    async def request(
        self, method: str, path: str, *, timeout_seconds: float = 4, **kwargs
    ) -> httpx.Response:
        client = await get_pinned_async_client(self.url, runner=True)
        response = await client.request(
            method,
            f"{self.url}/api/media/{path}",
            headers=self.headers(),
            timeout=httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 2)),
            follow_redirects=False,
            **kwargs,
        )
        response.raise_for_status()
        return response

    async def sample(self, *, fresh=False) -> Capabilities | None:
        if not self.secret:
            return None
        key = (self.id, self.url)
        if not fresh:
            if self.recently_offline:
                return None
            if (cached := _samples.get(key)) is not None:
                return cached
        # A browser can request many ranges and sprites together. Use one
        # snapshot per host even when the previous cache entry just expired.
        inflight = (*key, asyncio.get_running_loop())
        if inflight not in _sampling:
            task = asyncio.create_task(self._sample(key))
            _sampling[inflight] = task
            task.add_done_callback(lambda _: _sampling.pop(inflight, None))
        return await asyncio.shield(_sampling[inflight])

    async def _sample(self, key) -> Capabilities | None:
        try:
            response = await self.request("GET", "capabilities", timeout_seconds=2)
            result = Capabilities.model_validate_json(response.content)
        except (httpx.HTTPError, ValueError, Unavailable, ValidationError):
            self.mark_offline()
            return None
        _unavailable.pop(key, None)
        _samples[key] = result
        return result

    @property
    def recently_offline(self) -> bool:
        return (self.id, self.url) in _unavailable

    def mark_offline(self):
        key = (self.id, self.url)
        _samples.pop(key, None)
        _unavailable[key] = True

    def gpu(
        self, role: Role, caps: Capabilities, codec: str | None = None
    ) -> str | None:
        if role not in ("gaming", "video"):
            return "cpu"
        which = self.policy.gaming_gpu if role == "gaming" else self.policy.video_gpu
        if which in ("cpu", "auto") or (role == "video" and codec in ("copy", "vp9")):
            return which
        return next(
            (
                d.id
                for d in caps.devices
                if d.id == which
                and role in d.roles
                and (not codec or codec in d.encoders)
            ),
            None,
        )


async def proxy_origin(node: Host) -> str:
    """nginx resolves variable upstreams using DNS, ignoring Docker extra_hosts."""
    origin = endpoint(node.url)
    parts = urlsplit(origin)
    if (
        node.id == PRIMARY
        and parts.scheme == "http"
        and parts.hostname == "host.docker.internal"
    ):
        try:
            address = await asyncio.to_thread(socket.gethostbyname, parts.hostname)
        except OSError:
            raise Unavailable("Cannot resolve the bundled runner gateway") from None
        return endpoint(f"http://{address}:{parts.port or 80}")
    return origin


def host(row: Stored) -> Host:
    from streamarr.modules.gaming.services import coordinator

    config = Policy.model_validate(row.model_dump(exclude={"url", "sealed"}))
    if row.id == PRIMARY:
        return Host(
            config,
            coordinator.COORDINATOR_URL.rstrip("/"),
            coordinator.COORDINATOR_JWT_SECRET,
        )
    try:
        data = base64.urlsafe_b64decode(row.sealed)
        key = (
            _cipher().decrypt(data[:12], data[12:], _context(row.id, row.url)).decode()
        )
    except (InvalidTag, ValueError):
        # A restored or rotated server key must not take all other hosts down.
        key = ""
    return Host(config, endpoint(row.url), key)


async def _legacy_gpu(value) -> str:
    if value in ("software", "cpu"):
        return "cpu"
    if not isinstance(value, str) or not value:
        return "auto"
    if re.fullmatch(r"gpu:[0-9a-f]{16}", value):
        return value[4:]
    if not re.fullmatch(
        r"nvidia:[0-9]+|(?:(?:vaapi|qsv):)?/dev/dri/renderD[0-9]+", value
    ):
        return "auto"
    # Resolve a legacy index on this host alone. If the device is missing, keep
    # a visible unavailable selection rather than silently using a different GPU.
    alias = hashlib.sha256(f"legacy/{value}".encode()).hexdigest()[:16]
    caps = await builtin().sample()
    for device in caps.devices if caps else ():
        if alias in device.aliases:
            return device.id
    return alias


async def registry(db=None) -> list[Stored]:
    if db is None:
        async with sessionmanager.session() as db:
            return await registry(db)
    rows = await SettingsService(db).get(STORAGE_KEY, [])
    result = [Stored.model_validate(row) for row in rows]
    if not any(r.id == PRIMARY for r in result):
        # A missing hardware_acceleration setting means auto. Only an explicit
        # opt-out in the database means CPU, regardless of the previous default.
        old = await SettingsService(db).get_many(
            [
                "coordinator.render_node",
                "transcoding.hardware_acceleration_device",
                "transcoding.hardware_acceleration",
            ],
            default="",
        )
        video = old.get("transcoding.hardware_acceleration_device")
        if old.get("transcoding.hardware_acceleration") is False:
            video = "cpu"
        result.insert(
            0,
            Stored(
                id=PRIMARY,
                gaming_gpu=await _legacy_gpu(old.get("coordinator.render_node")),
                video_gpu=await _legacy_gpu(video),
            ),
        )
    return result


async def hosts(db=None) -> list[Host]:
    return [host(row) for row in await registry(db)]


def builtin() -> Host:
    """Credentials and endpoint are deployment-owned even if all roles are drained."""
    return host(Stored(id=PRIMARY))


async def by_id(id: str, db=None) -> Host:
    for row in await registry(db):
        if row.id == id:
            return host(row)
    raise Unavailable("Runner is no longer registered")


def _rank(
    h: Host,
    cap: Capabilities | None,
    role: Role,
    codec: str | None,
    preferred: str | None,
) -> tuple[bool, bool, int] | None:
    if not cap or role not in cap.roles:
        return None
    choice = h.gpu(role, cap, codec)
    if choice is None:
        return None
    if role == "gaming" and cap.game_limit and cap.games >= cap.game_limit:
        return None
    if (
        role == "video"
        and h.policy.max_transcodes
        and cap.transcodes >= h.policy.max_transcodes
    ):
        return None
    load = {
        "video": cap.transcodes,
        "analysis": cap.analysis,
        "gaming": cap.games,
        "files": 0,
    }[role]
    accelerated = choice != "cpu" and any(
        role in g.roles and (not codec or codec in g.encoders) for g in cap.devices
    )
    return h.id != preferred, not accelerated, load


async def _available(
    role: Role,
    db,
    preferred: str | None,
    codec: str | None,
    fresh: bool,
    *,
    hls: dict | None = None,
    background: bool = False,
    source_size: tuple[int, int] | None = None,
) -> AsyncGenerator[Host]:
    """On shared storage, the first available file host can immediately serve a range.

    Jobs compare the load of all runners. Preserve round-robin ordering amongst
    ties and never send a job, file grant or play token speculatively.
    """
    options = [item for item in await hosts(db) if role in item.policy.roles]
    if role == "video":
        options = [
            item
            for item in options
            if item.policy.transcoding.accepts(codec, hls, source_size)
        ]
    if not options:
        return
    offset = next(_selection) % len(options)
    options = options[offset:] + options[:offset]
    wait_for = asyncio.FIRST_COMPLETED if role == "files" else asyncio.ALL_COMPLETED
    # The worker already checked the previous owner while detecting a failure.
    # Respect its short offline cache instead of waiting for a second timeout.
    probes = {
        asyncio.create_task(
            h.sample(fresh=fresh and not (h.id == preferred and h.recently_offline))
        ): h
        for h in options
    }
    try:
        while probes:
            await asyncio.wait(probes, return_when=wait_for)
            eligible = []
            for task in tuple(probes):
                if task.done():
                    host = probes.pop(task)
                    capacity = task.result()
                    if (
                        background
                        and capacity
                        and (
                            capacity.games
                            or capacity.transcodes
                            or capacity.optimizations
                        )
                    ):
                        continue
                    rank = _rank(host, capacity, role, codec, preferred)
                    if rank is not None:
                        eligible.append((rank, host))
            for _, host in sorted(eligible, key=lambda item: item[0]):
                yield host
    finally:
        # Host.sample shields the shared, bounded inventory request itself.
        # Release only this caller's waiters after granting a single read.
        for task in probes:
            task.cancel()
        if probes:
            await asyncio.gather(*probes, return_exceptions=True)


async def candidates(
    role: Role,
    db=None,
    *,
    preferred: str | None = None,
    codec: str | None = None,
    fresh: bool = False,
) -> list[Host]:
    return [h async for h in _available(role, db, preferred, codec, fresh)]


def _may_retry(response: httpx.Response, role: Role) -> bool:
    if response.status_code == 409 and role == "video":
        raise Unavailable("The shared output still has a writer") from None
    return response.status_code in (404, 429, 503)


async def dispatch(
    role: Role,
    action: str,
    body: dict,
    *,
    db=None,
    preferred: str | None = None,
    codec: str | None = None,
    source_size: tuple[int, int] | None = None,
    timeout_seconds: float = 10,
) -> tuple[Host, httpx.Response]:
    """Never replay an ambiguous POST. A timed-out job may already be running."""
    missing = None
    async with aclosing(
        _available(
            role,
            db,
            preferred,
            codec,
            role == "video",
            hls=(
                {**body["optimize"], "audio_codec": "copy"}
                if "optimize" in body
                else body.get("hls")
            ),
            background="optimize" in body,
            source_size=source_size,
        )
    ) as choices:
        async for node in choices:
            payload = dict(body)
            if role == "video":
                payload["gpu"] = node.policy.video_gpu
                payload["limit"] = node.policy.max_transcodes
                node.policy.transcoding.apply(payload)
            try:
                return node, await node.request(
                    "POST", action, json=payload, timeout_seconds=timeout_seconds
                )
            except httpx.HTTPStatusError as exc:
                if not _may_retry(exc.response, role):
                    raise
                if exc.response.status_code == 404:
                    missing = exc
            except (httpx.ConnectError, httpx.ConnectTimeout):
                node.mark_offline()
                continue
            except httpx.TransportError:
                if action != "files":
                    raise Unavailable("The runner did not confirm the job") from None
    if missing is not None:
        raise missing
    raise Unavailable(f"No available Coordinator host for {role}")
