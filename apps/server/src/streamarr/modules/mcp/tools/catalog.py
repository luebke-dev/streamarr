from typing import Annotated, Any, Literal
from uuid import UUID

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import StringConstraints

from streamarr.core.config import get_app_url
from streamarr.modules.mcp.access import Limit, Page, account
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.media.services.catalog_queries import get_media_item, media_page
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.playback.routes.chapters import get_media_chapters
from streamarr.modules.playback.services.media_marker import MediaMarkerService

Query = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


def _summary(row) -> dict[str, Any]:
    return {
        "guid": str(row.guid),
        "title": row.title,
        "media_type": row.media_type.value,
        "release_date": row.release_date.isoformat() if row.release_date else None,
        "availability": row.availability_status.value,
        "url": f"{get_app_url()}/media/{row.guid}",
    }


async def _listing(ctx: Context, media_type, page, limit, **filters):
    access = account(ctx)
    try:
        result = await media_page(
            access.db,
            access.user,
            access.permissions,
            {"media_type": media_type, **filters},
            page=page,
            per_page=limit,
        )
        return {
            "page": result.page,
            "total": result.total,
            "total_pages": result.total_pages,
            "items": [_summary(row) for row in result.items],
        }
    except Exception:
        # Never pass SQL, internal paths or connection details to the client.
        raise ToolError("Unable to read this library.") from None


async def search_library(
    ctx: Context,
    query: Query,
    media_type: MediaType | None = None,
    page: Page = 1,
    limit: Limit = 10,
    availability: Literal["local", "releases", "none"] | None = None,
    year: int | None = None,
) -> dict[str, Any]:
    """Search accessible media, including tracks. Filter by type, year or local availability."""
    return await _listing(
        ctx,
        media_type,
        page,
        limit,
        search_term=query,
        availability=availability,
        year=year,
        include_music_children=True,
    )


async def local_titles(
    ctx: Context, media_type: MediaType | None = None, page: Page = 1, limit: Limit = 10
) -> dict[str, Any]:
    """List titles with files on this server, including episodes and tracks, newest first."""
    return await _listing(ctx, media_type, page, limit, availability="local")


async def media_details(ctx: Context, guid: UUID) -> dict[str, Any]:
    """Look up one title using its GUID from search_library or local_titles."""
    access = account(ctx)
    try:
        row = await get_media_item(
            access.db,
            access.user,
            access.permissions,
            guid,
            load_files=False,
            load_releases=False,
            load_external_ids=False,
        )
        return {
            **_summary(row),
            "description": (row.description or "")[:2000],
            "content_rating": row.content_rating,
            "genres": [genre.name for genre in row.genres or []],
            "show_title": row.show_title,
            "season_number": row.season_number,
            "episode_number": row.episode_number,
        }
    except Exception:
        raise ToolError("Title unavailable.") from None


async def browse_children(
    ctx: Context, guid: UUID, page: Page = 1, limit: Limit = 20
) -> dict[str, Any]:
    """Browse seasons, episodes, albums, songs, books or audiobook chapters in order."""
    access = account(ctx)
    await access.visible(guid)
    result = await media_page(
        access.db,
        access.user,
        access.permissions,
        {"parent_guid": guid, "include_music_children": True, "top_level_only": False},
        page=page,
        per_page=limit,
        order_by="sequence_number",
        order_desc=False,
    )
    return {
        "items": [_summary(row) for row in result.items],
        "page": page,
        "total": result.total,
    }


async def media_navigation(ctx: Context, guid: UUID) -> dict[str, Any]:
    """Get previous and next episodes, chapters and intro or credits times in seconds."""
    access = account(ctx)
    item = await access.visible(guid)
    chapters = await get_media_chapters(
        access.db, access.user, access.permissions, guid
    )
    markers = await MediaMarkerService(access.db).get_effective_markers(guid)
    result = {
        "chapters": [c.model_dump(exclude={"image_path"}) for c in chapters],
        "markers": [m.model_dump() for m in markers],
    }
    if item.media_type in {
        MediaType.EPISODES,
        MediaType.SONGS,
        MediaType.AUDIOBOOK_CHAPTERS,
    }:
        nav = await MediaService(access.db).episode_navigation(
            item, visible=access.can_read
        )
        for key, entry in nav.items():
            result[key] = (
                {k: v for k, v in entry.items() if k != "poster_path"}
                if entry
                else None
            )
    return result
