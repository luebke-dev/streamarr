import asyncio
import json
import os
import tempfile
import uuid
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, SecretStr, field_validator
from sqlalchemy.exc import IntegrityError

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.routes.wireguard import router as wireguard_router
from streamarr.modules.downloads.schemas.downloader import (
    DownloaderConfig,
    DownloaderProfile,
    DownloaderRead,
    DownloaderStatus,
    DownloaderType,
)
from streamarr.modules.downloads.services.download_control import DownloadControlService
from streamarr.modules.downloads.services.downloader import (
    BUNDLED_ENDPOINTS,
    WEBHOOK_DOWNLOADERS,
    DownloaderService,
)

router = APIRouter()
router.include_router(wireguard_router)


class DownloaderTypeInfo(BaseModel):
    """Information about a supported Streamarr downloader."""

    domain: DownloaderType
    name: str
    description: str
    fixed_host: str | None = None


KNOWN_DOWNLOADER_TYPES = [
    DownloaderTypeInfo(
        domain=WEBHOOK_DOWNLOADERS["usenet"],
        name="Streamarr Usenet",
        description="Usenet (NZB)",
    ),
    DownloaderTypeInfo(
        domain=WEBHOOK_DOWNLOADERS["torrent"],
        name="Streamarr Torrent",
        description="BitTorrent (torrent, magnet)",
    ),
    DownloaderTypeInfo(
        domain=WEBHOOK_DOWNLOADERS["ytdlp"],
        name="Streamarr YouTube",
        description="yt-dlp (music and trailers)",
        fixed_host=BUNDLED_ENDPOINTS["ytdlp"],
    ),
]


@router.get("/types", response_model=list[DownloaderTypeInfo])
async def list_downloader_types(current_user: CurrentSuperuser):
    return KNOWN_DOWNLOADER_TYPES


@router.get("", response_model=list[DownloaderRead])
async def list_downloaders(db: DatabaseSession, current_user: CurrentSuperuser):
    return await DownloaderService(db).get_all()


# Only probe the bundled Compose services, never user-supplied addresses.
_INTERNAL = {
    kind: (service, BUNDLED_ENDPOINTS[service])
    for service, kind in WEBHOOK_DOWNLOADERS.items()
}


class InternalDownloader(BaseModel):
    type: str
    label: str
    host: str
    profile: str
    detected: bool
    ready: bool


async def _probe(client: httpx.AsyncClient, plugin: DownloaderTypeInfo) -> InternalDownloader:
    profile, host = _INTERNAL[plugin.domain]
    result = InternalDownloader(
        type=plugin.domain, label=plugin.name, host=host, profile=profile,
        detected=False, ready=False,
    )
    try:
        async with asyncio.timeout(2):
            response = await client.get(f"{host}/api/health")
            data = response.json()
            if not isinstance(data, dict) or data.get("status") != "ok":
                return result
            result.detected = response.status_code == 200
            result.ready = result.detected and data.get("configured", True) is True
    except (TimeoutError, httpx.HTTPError, ValueError):
        pass
    return result


@router.get("/internal", response_model=list[InternalDownloader])
async def discover_internal_downloaders(current_user: CurrentSuperuser):
    """Discover running services without registering them or starting jobs."""
    async with httpx.AsyncClient(timeout=1.5, trust_env=False, follow_redirects=False) as client:
        return await asyncio.gather(*(
            _probe(client, plugin) for plugin in KNOWN_DOWNLOADER_TYPES
        ))


_PROVIDER_FILE = Path("/run/streamarr-nntp/provider.json")


class UsenetTuning(BaseModel):
    # A missing field keeps the installed downloader's default. Older clients
    # may edit the credentials without knowing about these options.
    pipeline_requests: int | None = Field(default=None, ge=1, le=16, strict=True)
    max_concurrent_jobs: int | None = Field(default=None, ge=1, le=16, strict=True)
    direct_unpack: bool | None = Field(default=None, strict=True)


class ProviderSettings(UsenetTuning):
    host: str = Field(min_length=1, max_length=253, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.-]*$")
    port: int = Field(ge=1, le=65535)
    tls: bool = True
    username: str = Field(min_length=1, max_length=256)
    connections: int = Field(ge=1, le=200)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        if not value.strip() or any(char in value for char in "\r\n\0"):
            raise ValueError("Invalid username")
        return value


class ProviderUpdate(ProviderSettings):
    password: SecretStr | None = None


def _read_provider() -> ProviderUpdate | None:
    try:
        return ProviderUpdate.model_validate_json(_PROVIDER_FILE.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise HTTPException(503, "Cannot read NNTP configuration") from None


@router.get(
    "/internal/usenet",
    response_model=ProviderSettings | None,
    response_model_exclude_none=True,
)
def read_provider(current_user: CurrentSuperuser):
    if not os.access(_PROVIDER_FILE.parent, os.W_OK):
        raise HTTPException(503, "NNTP configuration directory unavailable")
    return _read_provider()


@router.put(
    "/internal/usenet",
    response_model=ProviderSettings,
    response_model_exclude_none=True,
)
def save_provider(update: ProviderUpdate, current_user: CurrentSuperuser):
    previous = _read_provider()
    if not update.password or not update.password.get_secret_value():
        # Never forward a stored password to a new endpoint or downgrade TLS.
        if not previous or not previous.password or (
            previous.host, previous.port, previous.tls, previous.username
        ) != (update.host, update.port, update.tls, update.username):
            raise HTTPException(422, "Password required for a new connection")
        update.password = previous.password
    password = update.password.get_secret_value()
    if len(password) > 1024 or any(char in password for char in "\r\n\0"):
        raise HTTPException(422, "Invalid password")
    data = update.model_dump(exclude={"password"}, exclude_none=True)
    if previous:
        for field in UsenetTuning.model_fields:
            if field not in data and (value := getattr(previous, field)) is not None:
                data[field] = value
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=_PROVIDER_FILE.parent, delete=False, mode="w") as file:
            tmp = Path(file.name)
            json.dump({**data, "password": password}, file)
            file.flush()
            os.fsync(file.fileno())
        tmp.replace(_PROVIDER_FILE)
    except OSError:
        raise HTTPException(503, "Cannot save NNTP configuration") from None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return data


@router.get("/{downloader_id}/status", response_model=DownloaderStatus)
async def downloader_status(
    downloader_id: uuid.UUID | DownloaderProfile,
    current_user: CurrentSuperuser,
    db: DatabaseSession,
    response: Response,
) -> DownloaderStatus:
    """Read one configured downloader or a fixed service during setup."""
    if isinstance(downloader_id, uuid.UUID):
        downloader = await DownloaderService(db).get_model_by_id(downloader_id)
        if downloader is None:
            raise HTTPException(404, "Downloader not found")
    else:
        # Discovery works before registration. No URL from the request is used.
        downloader = Downloader(
            type=WEBHOOK_DOWNLOADERS[downloader_id],
            host=BUNDLED_ENDPOINTS[downloader_id],
            verify_ssl=True,
        )
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return await DownloadControlService.status(downloader)
    except (TimeoutError, httpx.HTTPError, ValueError):
        raise HTTPException(503, "Downloader status unavailable") from None


class DownloaderSpeedLimit(BaseModel):
    # KiB/s, with an explicit zero for unlimited. Reject missing or coerced
    # values rather than accidentally removing the configured safety limit.
    kbps: int = Field(strict=True, ge=0, le=976562)


@router.put("/{downloader_id}/speed-limit")
async def update_downloader_limit(
    downloader_id: uuid.UUID,
    payload: DownloaderSpeedLimit,
    current_user: CurrentSuperuser,
    db: DatabaseSession,
):
    """Update just this service. A paused queue stays paused."""
    downloader = await DownloaderService(db).get_model_by_id(downloader_id)
    if downloader is None:
        raise HTTPException(404, "Downloader not found")
    if downloader.type == WEBHOOK_DOWNLOADERS["torrent"] and 0 < payload.kbps < 16:
        raise HTTPException(422, "Torrent limits start at 16 KiB/s")
    try:
        await DownloadControlService.set_speed_limit(downloader, payload.kbps)
    except (TimeoutError, httpx.HTTPError, ValueError):
        raise HTTPException(503, "Downloader did not confirm the speed limit") from None
    return {"speed_limit_kbps": payload.kbps}


@router.get("/{downloader_id}", response_model=DownloaderRead)
async def get_downloader(
    downloader_id: uuid.UUID, db: DatabaseSession, current_user: CurrentSuperuser
):
    result = await DownloaderService(db).get_by_id(downloader_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Downloader not found")
    return result


@router.put("/{downloader_id}", response_model=DownloaderRead)
async def update_downloader(
    downloader_id: uuid.UUID,
    downloader_in: DownloaderConfig,
    db: DatabaseSession,
    current_user: CurrentSuperuser,
):
    service = DownloaderService(db)
    db_downloader = await service.get_model_by_id(downloader_id)
    if db_downloader is None:
        raise HTTPException(status_code=404, detail="Downloader not found")
    if downloader_in.type != db_downloader.type and WEBHOOK_DOWNLOADERS["ytdlp"] in (
        downloader_in.type,
        db_downloader.type,
    ):
        raise HTTPException(422, "Create a separate entry for a different downloader")
    return await service.update(db_downloader, downloader_in)


@router.post("", response_model=DownloaderRead)
async def create_downloader(
    downloader_in: DownloaderConfig, db: DatabaseSession, current_user: CurrentSuperuser
):
    try:
        return await DownloaderService(db).create(downloader_in)
    except IntegrityError:
        await db.rollback()
        if downloader_in.type != WEBHOOK_DOWNLOADERS["ytdlp"]:
            raise
        raise HTTPException(409, "YouTube downloader already configured") from None


@router.delete("/{downloader_id}", status_code=204)
async def delete_downloader(
    downloader_id: uuid.UUID, db: DatabaseSession, current_user: CurrentSuperuser
):
    service = DownloaderService(db)
    db_downloader = await service.get_model_by_id(downloader_id)
    if db_downloader is None:
        raise HTTPException(status_code=404, detail="Downloader not found")
    await service.delete(db_downloader)
