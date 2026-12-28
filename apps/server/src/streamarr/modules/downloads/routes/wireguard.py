"""Admin-only WireGuard controls for the bundled downloader services."""

import asyncio
import base64
import secrets
from typing import Literal, get_args

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy import text

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.core.config import settings
from streamarr.core.credentials import credential_cipher
from streamarr.infrastructure.http.http import make_async_client
from streamarr.modules.downloads.schemas.downloader import DownloaderProfile as Service
from streamarr.modules.downloads.schemas.downloader import WireGuardStatus
from streamarr.modules.downloads.service_auth import DownloaderAuth
from streamarr.modules.downloads.services.downloader import BUNDLED_ENDPOINTS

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


class WireGuardUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    enabled: bool
    profile: SecretStr | None = None
    confirm_direct: bool = False
    remove: bool = False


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


async def _active_device(service: Service) -> str | None:
    try:
        status = _status(await _request(service, "GET"))
    except HTTPException:
        # Discovery is optional. Every service enforces its own kill switch.
        return None
    return status.device_id if status.enabled else None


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
    method: Literal["GET", "PUT"],
    body: dict | None = None,
) -> dict:
    target = f"{BUNDLED_ENDPOINTS[service]}/api/wireguard"
    deadline = 10 if method == "PUT" else 4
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
        siblings = await asyncio.gather(
            *(_active_device(other) for other in get_args(Service) if other != service)
        )
        devices = sorted({device for device in siblings if device})
        if devices:
            body["other_device_id"] = devices[0]
            if len(devices) > 1:
                body["other_device_ids"] = devices[1:]
    return _status(await _request(service, "PUT", body))
