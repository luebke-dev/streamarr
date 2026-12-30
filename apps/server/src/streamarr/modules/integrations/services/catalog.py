"""Account-scoped catalog shared by REST and MCP."""

from typing import Annotated, Any, Literal, Unpack
from uuid import UUID

from pydantic import StringConstraints

from streamarr.core.config import get_app_url
from streamarr.modules.integrations.services.access import (
    Account,
    IntegrationError,
    Limit,
    Page,
)
from streamarr.modules.libraries.services.library_filters import MediaFilters
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.media.services.catalog_queries import media_page

Query = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


def summary(row) -> dict[str, Any]:
    return {
        "guid": str(row.guid),
        "title": row.title,
        "media_type": row.media_type.value,
        "release_date": row.release_date.isoformat() if row.release_date else None,
        "availability": row.availability_status.value,
        "url": f"{get_app_url()}/media/{row.guid}",
    }


async def _listing(
    a: Account, page: Page, limit: Limit, **filters: Unpack[MediaFilters]
):
    try:
        result = await media_page(
            a.db,
            a.user,
            a.permissions,
            filters,
            page=page,
            per_page=limit,
        )
        return {
            "page": result.page,
            "total": result.total,
            "total_pages": result.total_pages,
            "items": [summary(row) for row in result.items],
        }
    except Exception:
        # Never pass SQL, internal paths or connection details to the client.
        raise IntegrationError("Unable to read this library.") from None


async def search_library(
    a: Account,
    query: Query,
    media_type: MediaType | None = None,
    page: Page = 1,
    limit: Limit = 10,
    availability: Literal["local", "releases", "none"] | None = None,
    year: int | None = None,
) -> dict[str, Any]:
    return await _listing(
        a,
        page,
        limit,
        media_type=media_type,
        search_term=query,
        availability=availability,
        year=year,
        include_music_children=True,
    )


async def local_titles(
    a: Account, media_type: MediaType | None = None, page: Page = 1, limit: Limit = 10
) -> dict[str, Any]:
    return await _listing(a, page, limit, media_type=media_type, availability="local")


async def browse_children(
    a: Account, guid: UUID, page: Page = 1, limit: Limit = 20
) -> dict[str, Any]:
    await a.visible(guid)
    result = await media_page(
        a.db,
        a.user,
        a.permissions,
        {"parent_guid": guid, "include_music_children": True, "top_level_only": False},
        page=page,
        per_page=limit,
        order_by="sequence_number",
        order_desc=False,
    )
    return {
        "items": [summary(row) for row in result.items],
        "page": page,
        "total": result.total,
    }
