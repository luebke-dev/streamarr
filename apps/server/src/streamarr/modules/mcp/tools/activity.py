"""Personal history and saved playback state."""

from typing import Any, Literal
from uuid import UUID

from fastapi import BackgroundTasks
from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import StrictBool

from streamarr.modules.collections.services.favorite import FavoriteService
from streamarr.modules.mcp.access import Limit, Page, account
from streamarr.modules.playback.schemas.viewing_history import ViewingHistoryWithContent
from streamarr.modules.playback.services import history_views as viewing_history
from streamarr.modules.recommendations.services.recommendation import (
    RecommendationService,
)
from streamarr.modules.users.services.media_state import (
    MediaUserDataUpdate,
    apply_media_user_data_update,
    get_media_user_data,
)


def _progress(item) -> dict[str, Any]:
    data = item.model_dump(
        mode="json",
        include={
            "content_type",
            "progress_seconds",
            "duration_seconds",
            "progress_percentage",
            "is_completed",
            "last_watched_at",
            "show_title",
            "season_number",
            "episode_number",
        },
    )
    if isinstance(item, ViewingHistoryWithContent):
        data["history_guid"] = str(item.guid)
        if item.reading_cfi:
            data["reading_position"] = item.reading_cfi[:1000]
    if item.media_item:
        data.update(guid=str(item.media_item.guid), title=item.media_item.title)
    context = getattr(item, "music_context", None)
    if context:
        data.update(context_guid=str(context.guid), context_title=context.title)
    return data


async def continue_watching(ctx: Context, limit: Limit = 10) -> dict[str, Any]:
    """List the user's Continue items with the playback position and next episode."""
    a = account(ctx)
    rows = await viewing_history.get_continue_watching(
        a.db, a.user, a.permissions, None, limit
    )
    return {"items": [_progress(row) for row in rows]}


async def viewing_history_page(
    ctx: Context,
    guid: UUID | None = None,
    page: Page = 1,
    limit: Limit = 10,
    status: Literal["completed", "in_progress"] | None = None,
) -> dict[str, Any]:
    """Read personal playback history, including reading progress. Optionally filter by item."""
    a = account(ctx)
    rows = await viewing_history.list_viewing_history(
        a.db, a.user, a.permissions, None, status, guid, page, limit
    )
    return {
        "items": [_progress(row) for row in rows.items],
        "total": rows.total,
        "page": page,
    }


async def next_up(
    ctx: Context, show_guid: UUID | None = None, limit: Limit = 10
) -> dict[str, Any]:
    """Find a show's next playable episode or the next episodes of active shows."""
    a = account(ctx)
    rows = await viewing_history.get_next_up(
        a.db, a.user, a.permissions, show_guid, limit, show_guid is not None
    )
    return {
        "items": [
            {
                "guid": str(row.episode.guid),
                "title": row.episode.title,
                "show_guid": str(row.show_guid),
                "show_title": row.show_title,
                "season": row.season_number,
                "episode": row.episode_number,
                "action": row.action,
                "position_seconds": row.progress_seconds,
            }
            for row in rows
        ]
    }


async def set_media_state(
    ctx: Context,
    guid: UUID,
    favorite: bool | None = None,
    played: bool | None = None,
    recommendation_hidden: bool | None = None,
) -> dict[str, Any]:
    """Change my favorite or played state, or opt out of recommendations for this item.
    Set recommendation_hidden to false to undo an exclusion. Omit unchanged fields.
    """
    if favorite is None and played is None and recommendation_hidden is None:
        raise ToolError("Choose a favorite, recommendation or played state.")
    a = account(ctx)
    item = await a.visible(guid)
    if recommendation_hidden is not None:
        await RecommendationService(a.db).set_excluded(
            a.user.guid, item, recommendation_hidden
        )
    tasks = BackgroundTasks()
    state = await apply_media_user_data_update(
        a.db,
        a.user,
        item,
        MediaUserDataUpdate(is_favorite=favorite, is_played=played),
        tasks,
    )
    await tasks()
    return state.model_dump(
        mode="json",
        include={
            "media_item_guid",
            "is_favorite",
            "is_played",
            "is_recommendation_hidden",
        },
    )


async def media_state(ctx: Context, guid: UUID) -> dict[str, Any]:
    """Get my saved position, favorite, recommendation exclusion and selected tracks without starting a stream."""
    a = account(ctx)
    state = await get_media_user_data(a.db, a.user, a.permissions, guid)
    return state.model_dump(
        mode="json",
        include={
            "media_item_guid",
            "is_favorite",
            "is_played",
            "is_recommendation_hidden",
            "last_played_at",
            "playback_position_seconds",
            "duration_seconds",
            "progress_percentage",
            "selected_audio_track_index",
            "selected_subtitle_track_index",
        },
    )


async def my_favorites(
    ctx: Context, page: Page = 1, limit: Limit = 20
) -> dict[str, Any]:
    """List my favorites within the libraries and age ratings I can access."""
    a = account(ctx)
    rows = await FavoriteService(a.db, viewer=a.user).list_favorites(
        a.user.guid, ui_language=a.user.ui_language
    )
    visible = await a.visible_many([row.media_item_guid for row in rows.items])
    items = [row for row in rows.items if row.media_item_guid in visible]
    offset = (page - 1) * limit
    return {
        "items": [
            {
                "guid": str(row.media_item_guid),
                "title": row.title,
                "media_type": row.media_type,
            }
            for row in items[offset : offset + limit]
        ],
        "page": page,
        "total": len(items),
    }


async def remove_history_entry(
    ctx: Context, history_guid: UUID, confirmed: StrictBool = False
) -> dict[str, Any]:
    """Remove one entry from my own viewing history after explicit confirmation."""
    if confirmed is not True:
        raise ToolError("Explicit confirmation required to remove history.")
    a = account(ctx)
    await viewing_history.delete_viewing_history(a.db, a.user, history_guid)
    return {"removed": True}
