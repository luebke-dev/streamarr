import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.api.dependencies import DatabaseSession
from streamarr.modules.auth.security.dependencies import get_current_superuser
from streamarr.modules.libraries.services.library_imports import (
    LibraryImportError,
    LibraryImportService,
)
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter()


# ============================================================================
# TRENDING IMPORT ENDPOINT
# ============================================================================


@router.post("/{library_guid}/import-trending", status_code=status.HTTP_202_ACCEPTED)
async def import_trending_items(
    library_guid: uuid.UUID,
    db: DatabaseSession,
    current_user: User = Depends(get_current_superuser),
) -> dict:
    """Import trending items from the library's metadata provider."""
    try:
        return await LibraryImportService(
            db,
            genre_importer=import_genres_for_media,
        ).import_trending_items(library_guid)
    except LibraryImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


# ============================================================================
# IMPORT BY EXTERNAL ID
# ============================================================================


class ImportByExternalIdRequest(BaseModel):
    """Request model for importing media by external ID (TMDB only)."""

    tmdb_id: str


class ImportByExternalIdResponse(BaseModel):
    """Response model for import by external ID."""

    status: str
    message: str
    media_item_guid: uuid.UUID | None = None
    already_existed: bool = False


@router.post(
    "/{library_guid}/import-by-external-id", status_code=status.HTTP_201_CREATED
)
async def import_by_external_id(
    library_guid: uuid.UUID,
    request: ImportByExternalIdRequest,
    db: DatabaseSession,
    current_user: User = Depends(get_current_superuser),
) -> ImportByExternalIdResponse:
    """Import a media item into the library by TMDB ID."""
    try:
        result = await LibraryImportService(
            db,
            genre_importer=import_genres_for_media,
        ).import_by_external_id(
            library_guid=library_guid,
            tmdb_id=request.tmdb_id,
        )
    except LibraryImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return ImportByExternalIdResponse(
        status=result.status,
        message=result.message,
        media_item_guid=result.media_item_guid,
        already_existed=result.already_existed,
    )


async def import_genres_for_media(
    db: AsyncSession,
    media_item_guid: uuid.UUID,
    genre_data: list,
) -> None:
    """Compatibility wrapper for older tests and imports."""
    await LibraryImportService(db).import_genres_for_media(media_item_guid, genre_data)


async def import_show_seasons_and_episodes(
    db: AsyncSession,
    media_service,
    metadata_plugin,
    show_item,
    show_external_id: str,
    library_guid: uuid.UUID,
) -> None:
    """Compatibility wrapper for older tests and imports."""
    await LibraryImportService(db).import_show_seasons_and_episodes(
        media_service=media_service,
        metadata_plugin=metadata_plugin,
        show_item=show_item,
        show_external_id=show_external_id,
        library_guid=library_guid,
    )
