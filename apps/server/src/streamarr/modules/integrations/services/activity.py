"""Account-scoped activity shared by REST and MCP."""

from typing import Any

from streamarr.modules.collections.services.favorite import FavoriteService
from streamarr.modules.integrations.services.access import Account, Limit, Page
from streamarr.modules.playback.schemas.viewing_history import ViewingHistoryWithContent
from streamarr.modules.playback.services import history_views as viewing_history


def progress_item(item) -> dict[str, Any]:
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


async def continue_watching(a: Account, limit: Limit = 10) -> dict[str, Any]:
    rows = await viewing_history.get_continue_watching(
        a.db, a.user, a.permissions, None, limit
    )
    return {"items": [progress_item(row) for row in rows]}


async def my_favorites(a: Account, page: Page = 1, limit: Limit = 20) -> dict[str, Any]:
    rows = await FavoriteService(a.db, viewer=a.user).list_favorites(
        a.user.guid,
        ui_language=a.user.ui_language,
        limit=limit,
        offset=(page - 1) * limit,
        catalog_filter=a.catalog_filter(),
    )
    return {
        "items": [
            {
                "guid": str(row.media_item_guid),
                "title": row.title,
                "media_type": row.media_type,
            }
            for row in rows.items
        ],
        "page": page,
        "total": rows.total,
    }
