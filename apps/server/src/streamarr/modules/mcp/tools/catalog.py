from typing import Any, Literal
from uuid import UUID

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError

from streamarr.modules.integrations.services import catalog
from streamarr.modules.integrations.services.catalog import Query, summary
from streamarr.modules.mcp.access import Limit, Page, account
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.media.services.catalog_queries import get_media_item
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.playback.services.chapters import read_chapters
from streamarr.modules.playback.services.media_marker import MediaMarkerService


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
    return await catalog.search_library(
        account(ctx), query, media_type, page, limit, availability, year
    )


async def local_titles(
    ctx: Context, media_type: MediaType | None = None, page: Page = 1, limit: Limit = 10
) -> dict[str, Any]:
    """List titles with files on this server, including episodes and tracks, newest first."""
    return await catalog.local_titles(account(ctx), media_type, page, limit)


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
            **summary(row),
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
    return await catalog.browse_children(account(ctx), guid, page, limit)


async def media_navigation(ctx: Context, guid: UUID) -> dict[str, Any]:
    """Get previous and next episodes, chapters and intro or credits times in seconds."""
    access = account(ctx)
    item = await access.visible(guid)
    chapters = read_chapters(item)
    markers = await MediaMarkerService(access.db).get_effective_markers(guid)
    result: dict[str, Any] = {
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
