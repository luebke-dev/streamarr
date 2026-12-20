import asyncio
import json
import os
import tempfile
import uuid
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr, field_validator

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.modules.downloads.schemas.downloader import (
    DownloaderCreate,
    DownloaderRead,
    DownloaderUpdate,
)
from streamarr.modules.downloads.services.downloader import DownloaderService

router = APIRouter()

class DownloaderTypeInfo(BaseModel):
    """Information about an available downloader plugin type."""

    domain: str
    name: str
    description: str
    config_schema: dict


KNOWN_DOWNLOADER_TYPES = [
    DownloaderTypeInfo(
        domain="sabnzbd",
        name="SABnzbd",
        description="SABnzbd Usenet downloader",
        config_schema={},
    ),
    DownloaderTypeInfo(
        domain="deluge",
        name="Deluge",
        description="Deluge BitTorrent client",
        config_schema={},
    ),
    DownloaderTypeInfo(
        domain="spotdl",
        name="SpotDL",
        description="Spotify music downloader",
        config_schema={},
    ),
    # The two downloaders that ship with Streamarr itself (downloaders/usenet,
    # downloaders/torrent). DownloaderService.get_client() has always been able
    # to build them, but they were missing from this list, so the admin UI could
    # not create them - only an API call could, which is how this instance was
    # set up.
    DownloaderTypeInfo(
        domain="usenet_downloader",
        name="Streamarr Usenet",
        description="Built-in NNTP downloader (downloaders/usenet)",
        config_schema={},
    ),
    DownloaderTypeInfo(
        domain="torrent_downloader",
        name="Streamarr Torrent",
        description="Built-in torrent downloader (downloaders/torrent)",
        config_schema={},
    ),
]


@router.get("/types", response_model=list[DownloaderTypeInfo])
async def list_downloader_types(
    request: Request,
    current_user: CurrentSuperuser,
):
    """
    List available downloader types.

    Returns:
        List of available downloader types with their configuration schemas
    """
    return KNOWN_DOWNLOADER_TYPES


@router.get("", response_model=list[DownloaderRead])
async def list_downloaders(db: DatabaseSession, current_user: CurrentSuperuser):
    return await DownloaderService(db).get_all()


# Only probe the bundled Compose services, never user-supplied addresses.
_INTERNAL = {
    "usenet_downloader": ("usenet", "http://usenet-downloader:3000"),
    "torrent_downloader": ("torrent", "http://torrent-downloader:3000"),
    "spotdl": ("spotify", "http://spotdl:3000"),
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
            if plugin.domain == "spotdl":
                result.detected = response.status_code in (200, 503) and data.get("spotify") in (
                    "connected", "absent", "invalid"
                )
                result.ready = response.status_code == 200 and data.get("spotify") == "connected"
            else:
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
            if plugin.domain in _INTERNAL
        ))


_PROVIDER_FILE = Path("/run/streamarr-nntp/provider.json")


class ProviderSettings(BaseModel):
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


@router.get("/internal/usenet", response_model=ProviderSettings | None)
def read_provider(current_user: CurrentSuperuser):
    if not os.access(_PROVIDER_FILE.parent, os.W_OK):
        raise HTTPException(503, "NNTP configuration directory unavailable")
    return _read_provider()


@router.put("/internal/usenet", response_model=ProviderSettings)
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
    data = update.model_dump(exclude={"password"})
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
    downloader_in: DownloaderUpdate,
    db: DatabaseSession,
    current_user: CurrentSuperuser,
):
    service = DownloaderService(db)
    db_downloader = await service.get_model_by_id(downloader_id)
    if db_downloader is None:
        raise HTTPException(status_code=404, detail="Downloader not found")
    return await service.update(db_downloader, downloader_in)


@router.post("", response_model=DownloaderRead)
async def create_downloader(
    downloader_in: DownloaderCreate, db: DatabaseSession, current_user: CurrentSuperuser
):
    return await DownloaderService(db).create(downloader_in)


@router.delete("/{downloader_id}", status_code=204)
async def delete_downloader(
    downloader_id: uuid.UUID, db: DatabaseSession, current_user: CurrentSuperuser
):
    service = DownloaderService(db)
    db_downloader = await service.get_model_by_id(downloader_id)
    if db_downloader is None:
        raise HTTPException(status_code=404, detail="Downloader not found")
    await service.delete(db_downloader)
