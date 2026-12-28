import asyncio
import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.api.dependencies import (
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.api.utils import resolve_media_path
from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.modules.auth.security.dependencies import get_current_superuser
from streamarr.modules.computing.services.delivery import media_response
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.libraries.types import get_library_type_for_media_item_type
from streamarr.modules.media.models.media import (
    MediaItem,
)
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.media.services.media_access import (
    require_media_mutation_access,
    require_media_offline_access,
)

logger = logging.getLogger(__name__)

router = APIRouter()


_FALLBACK_DOWNLOAD_ROOTS = (
    Path("/library"),
    Path("/downloads"),
    Path("/usenet-downloads"),
    Path("/torrent-downloads"),
    Path("/ytdlp-downloads"),
    Path("/cache"),
)


def _safe_file_name(name: str | None, file_path: str) -> str:
    """Return a browser-safe file name without trusting stored path separators."""
    candidate = name or Path(file_path).name
    return Path(candidate).name or "download"


def _resolve_download_path(file_path: str, allowed_roots: list[Path]) -> Path:
    return resolve_media_path(file_path, allowed_roots, require_file=True)


async def _allowed_download_roots(
    db: AsyncSession, media_item: MediaItem
) -> list[Path]:
    roots = list(_FALLBACK_DOWNLOAD_ROOTS)
    library_type = get_library_type_for_media_item_type(media_item.media_type.value)
    if not library_type:
        return roots

    for path in await MediaService(db).get_library_paths_for_type(library_type):
        roots.insert(0, Path(path))
    return roots


@router.get("/{item_guid}/files/{file_guid}/download")
async def download_media_file(
    request: Request,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    item_guid: uuid.UUID,
    file_guid: uuid.UUID,
):
    """Download a media file that belongs to the requested media item."""
    service = LibraryService(db)

    media_item = await service.get_media_item(item_guid, load_files=True)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_offline_access(
        current_user,
        permissions,
        media_item,
        hide_age_denials=True,
    )

    media_file = next((f for f in media_item.files if f.guid == file_guid), None)
    if not media_file:
        raise HTTPException(status_code=404, detail="File not found")

    allowed_roots = await _allowed_download_roots(db, media_item)
    resolved_path = _resolve_download_path(media_file.file_path, allowed_roots)
    filename = _safe_file_name(media_file.file_name, media_file.file_path)

    return await media_response(
        request,
        resolved_path,
        filename=filename,
        media_type="application/octet-stream",
    )


@router.delete("/{item_guid}/files/{file_guid}", status_code=204)
async def delete_media_file(
    db: DatabaseSession,
    item_guid: uuid.UUID,
    file_guid: uuid.UUID,
    current_user=Depends(get_current_superuser),
    delete_from_disk: bool = Query(False, description="Also delete the file from disk"),
):
    """Delete a media file record (admin only).

    Removes the file entry from the database. Optionally also deletes
    the actual file from disk.
    """
    import os

    service = LibraryService(db)

    media_item = await service.get_media_item(item_guid, load_files=True)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    file = next((f for f in media_item.files if f.guid == file_guid), None)
    if not file:
        raise HTTPException(status_code=404, detail="File not found")

    file_path = file.file_path

    await db.delete(file)
    await db.commit()

    if (
        delete_from_disk
        and file_path
        and not await MediaService(db).path_is_referenced(file_path)
    ):
        try:
            await asyncio.to_thread(os.remove, file_path)
        except FileNotFoundError:
            return
        except OSError as e:
            logger.warning("Could not delete file from disk %s: %s", file_path, e)


@router.post("/{item_guid}/files/{file_guid}/reprobe")
async def reprobe_media_file(
    db: DatabaseSession,
    current_user: CurrentUser,
    item_guid: uuid.UUID,
    file_guid: uuid.UUID,
):
    """Re-probe a media file with FFprobe to update metadata.

    This will re-analyze the file and update resolution, codec, duration,
    bitrate and other technical metadata.
    """
    service = LibraryService(db)

    # Verify media item exists
    media_item = await service.get_media_item(item_guid, load_files=True)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_mutation_access(current_user, media_item)

    # Find the file
    file = next((f for f in media_item.files if f.guid == file_guid), None)
    if not file:
        raise HTTPException(status_code=404, detail="File not found")

    # Queue the probe task
    await worker_task("probe_media_file").kiq(str(file_guid))

    return {
        "message": "File probe queued",
        "file_guid": str(file_guid),
        "file_path": file.file_path,
    }


@router.post("/{item_guid}/files/reprobe-all")
async def reprobe_all_media_files(
    db: DatabaseSession,
    current_user: CurrentUser,
    item_guid: uuid.UUID,
):
    """Re-probe all files for a media item with FFprobe.

    This will re-analyze all files and update their metadata.
    """
    service = LibraryService(db)

    # Verify media item exists
    media_item = await service.get_media_item(item_guid, load_files=True)
    if not media_item:
        raise HTTPException(status_code=404, detail="Media item not found")

    require_media_mutation_access(current_user, media_item)

    if not media_item.files:
        raise HTTPException(
            status_code=404, detail="No files found for this media item"
        )

    # Queue probe tasks for all files
    queued = []
    for file in media_item.files:
        await worker_task("probe_media_file").kiq(str(file.guid))
        queued.append(str(file.guid))

    return {
        "message": f"Queued {len(queued)} files for probing",
        "file_guids": queued,
    }
