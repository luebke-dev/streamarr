import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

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
        return await LibraryImportService(db).import_trending_items(library_guid)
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
        result = await LibraryImportService(db).import_by_external_id(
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
