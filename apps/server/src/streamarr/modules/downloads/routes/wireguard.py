"""Admin-only WireGuard controls for the two bundled downloader services."""

import asyncio
import base64
import ipaddress
import secrets
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import text

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.core.config import settings
from streamarr.core.credentials import credential_cipher
from streamarr.infrastructure.http.http import make_async_client
from streamarr.modules.downloads.service_auth import DownloaderAuth
from streamarr.modules.downloads.services.downloader import BUNDLED_ENDPOINTS

Service = Literal["usenet", "torrent"]
router = APIRouter(prefix="/internal/{service}/wireguard")
_MAX_PROFILE = 16 * 1024
_PUBLIC_ERRORS = frozenset(
    {
        "busy",
        "confirm_direct",
        "duplicate_device",
        "invalid_address",
        "invalid_dns",
        "invalid_key",
        "invalid_mtu",
        "invalid_profile",
        "endpoint_ip",
        "full_tunnel",
        "single_peer",
        "unsupported_option",
        "profile_required",
        "unreadable_profile",
    }
)


class WireGuardStatus(BaseModel):
    model_config = ConfigDict(strict=True)

    enabled: bool
    configured: bool
    state: Literal["direct", "connecting", "connected", "offline", "blocked"]
    endpoint: str | None = None
    last_handshake_at: int | None = None
    sent_bytes: int = Field(ge=0)
    received_bytes: int = Field(ge=0)
    # Opaque comparison value used only between the coordinator and services.
    device_id: str | None = Field(
        default=None, exclude=True, pattern=r"^[a-zA-Z0-9_-]{43}$"
    )

    @field_validator("endpoint")
    @classmethod
    def endpoint_is_ip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        raw, _, port = value.rpartition(":")
        ip = ipaddress.ip_address(raw.removeprefix("[").removesuffix("]"))
        if "%" in raw or not 1 <= int(port) <= 65535:
            raise ValueError("Invalid endpoint")
        return f"[{ip}]:{int(port)}" if ip.version == 6 else f"{ip}:{int(port)}"


class WireGuardUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    enabled: bool
    profile: SecretStr | None = None
    confirm_direct: bool = False
    remove: bool = False


class ExitAddress(BaseModel):
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address


async def _update_body(request: Request) -> WireGuardUpdate:
    # Parse this one secret-bearing payload explicitly. FastAPI's default
    # validation errors can otherwise reflect a private key in "input".
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > _MAX_PROFILE * 2:
            raise HTTPException(413, "invalid_profile")
        raw.extend(chunk)
    try:
        return WireGuardUpdate.model_validate_json(raw)
    except ValueError:
        raise HTTPException(422, "invalid_profile") from None


def _seal(service: Service, profile: SecretStr) -> str:
    raw = profile.get_secret_value().encode()
    if not 0 < len(raw) <= _MAX_PROFILE:
        raise HTTPException(422, "invalid_profile")
    secret = settings.downloader_webhook_secret
    if not secret.strip():
        raise HTTPException(503, "unavailable")
    cipher = credential_cipher(
        f"streamarr-wireguard-v1/{service}".encode(), secret=secret
    )
    nonce = secrets.token_bytes(12)
    return base64.b64encode(nonce + cipher.encrypt(nonce, raw, None)).decode("ascii")


async def _request(
    service: Service,
    method: Literal["GET", "PUT", "POST"],
    body: dict | None = None,
) -> dict:
    suffix = "/check-ip" if method == "POST" else ""
    target = f"{BUNDLED_ENDPOINTS[service]}/api/wireguard{suffix}"
    deadline = 65 if suffix else 10 if method == "PUT" else 4
    try:
        async with (
            asyncio.timeout(deadline),
            make_async_client(
                timeout=deadline,
                auth=DownloaderAuth(service),
                trust_env=False,
                follow_redirects=False,
            ) as client,
        ):
            response = await client.request(method, target, json=body)
        if response.status_code in (409, 422) and response.text in _PUBLIC_ERRORS:
            raise HTTPException(response.status_code, response.text)
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict):
            return data
    except (TimeoutError, httpx.HTTPError, ValueError):
        pass
    raise HTTPException(503, "unavailable")


def _status(data: dict) -> WireGuardStatus:
    try:
        return WireGuardStatus.model_validate(data)
    except ValueError:
        raise HTTPException(503, "unavailable") from None


@router.get("", response_model=WireGuardStatus)
async def wireguard_status(
    service: Service, current_user: CurrentSuperuser
) -> WireGuardStatus:
    return _status(await _request(service, "GET"))


@router.put("", response_model=WireGuardStatus)
async def configure_wireguard(
    service: Service,
    current_user: CurrentSuperuser,
    request: Request,
    db: DatabaseSession,
) -> WireGuardStatus:
    update = await _update_body(request)
    body = update.model_dump(exclude={"profile"})
    if update.profile is not None:
        body["sealed"] = _seal(service, update.profile)
    # Serialize only administrative writes, including across API workers.
    # Neither a transfer nor a status request depends on the other container.
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('streamarr.wireguard'))")
        )
    if update.enabled:
        other: Service = "torrent" if service == "usenet" else "usenet"
        try:
            sibling = _status(await _request(other, "GET"))
        except HTTPException:
            # One service can be installed alone. Its own kill switch is
            # independent of the optional cross-service collision check.
            sibling = None
        if sibling and sibling.enabled and sibling.device_id:
            body["other_device_id"] = sibling.device_id
    return _status(await _request(service, "PUT", body))


@router.post("/check-ip", response_model=ExitAddress)
async def check_wireguard_ip(
    service: Service, current_user: CurrentSuperuser
) -> ExitAddress:
    data = await _request(service, "POST")
    try:
        address = ExitAddress.model_validate(data)
        if address.ip.is_global and "%" not in str(address.ip):
            return address
    except ValueError:
        pass
    raise HTTPException(503, "unavailable")
