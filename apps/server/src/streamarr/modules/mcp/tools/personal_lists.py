"""Use Streamarr's personal lists and playlist ordering."""

from typing import Annotated, Any
from uuid import UUID

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field, StrictBool

from streamarr.modules.collections.models.list import ListItemType, ListType
from streamarr.modules.collections.schemas.list import AddItemToListRequest
from streamarr.modules.collections.services import playlists as lists
from streamarr.modules.collections.services.list import (
    MEDIA_TYPE_TO_ITEM_TYPE,
    ListService,
)
from streamarr.modules.mcp.access import Account, Limit, Page, account


async def owned_list(a: Account, guid: UUID, *, editable: bool = False):
    row = await ListService(a.db, viewer=a.user).get_by_id(str(guid))
    if (
        not row
        or row.owner_guid != a.user.guid
        or (editable and row.list_type != ListType.USER)
    ):
        raise ToolError("Personal list unavailable.")
    return row


async def my_lists(ctx: Context, page: Page = 1, limit: Limit = 20) -> dict[str, Any]:
    """List my personal lists, favorites and playlists."""
    a = account(ctx)
    owner = str(a.user.guid)
    rows, total = await ListService(a.db, viewer=a.user).get_user_lists(
        owner,
        skip=(page - 1) * limit,
        limit=limit,
        requester_guid=owner,
    )
    return {
        "items": [
            {
                "guid": str(row.guid),
                "name": row.name,
                "type": "playlist"
                if lists.PLAYLIST_TAG in (row.tags or "")
                else row.list_type.value,
            }
            for row in rows
            if row.owner_guid == a.user.guid
        ],
        "page": page,
        "total": total,
    }


async def list_entries(
    ctx: Context, list_guid: UUID, page: Page = 1, limit: Limit = 20
) -> dict[str, Any]:
    """Read items in one of my own lists. Use entry_guid to remove a playlist entry."""
    a = account(ctx)
    await owned_list(a, list_guid)
    service = ListService(a.db, viewer=a.user)
    rows, total = await service.get_items(
        str(list_guid), skip=(page - 1) * limit, limit=limit
    )
    media = await service.get_media_items_by_guids([row.item_guid for row in rows])
    return {
        "items": [
            {
                "entry_guid": str(row.guid),
                "guid": str(item.guid),
                "title": item.title,
                "media_type": item.media_type.value,
            }
            for row in rows
            if (item := media.get(row.item_guid)) and a.can_read(item)
        ],
        "page": page,
        "more": total > page * limit,
    }


async def create_playlist(
    ctx: Context, name: Annotated[str, Field(min_length=1, max_length=100)]
) -> dict[str, Any]:
    """Create a private playlist belonging to the current user."""
    a = account(ctx)
    result = await lists.create_playlist(a.db, lists.PlaylistCreate(name=name), a.user)
    return {"guid": str(result.guid), "name": result.name}


async def add_to_playlist(
    ctx: Context, playlist_guid: UUID, guid: UUID
) -> dict[str, Any]:
    """Add a permitted library title to an owned playlist."""
    a = account(ctx)
    await owned_list(a, playlist_guid, editable=True)
    item = await a.visible(guid)
    data = AddItemToListRequest(
        item_guid=guid,
        item_type=ListItemType(MEDIA_TYPE_TO_ITEM_TYPE[item.media_type.value]),
    )
    entry = await lists.add_item_to_playlist(a.db, playlist_guid, data, a.user)
    return {"entry_guid": str(entry.guid), "guid": str(guid)}


async def remove_from_playlist(
    ctx: Context, playlist_guid: UUID, entry_guid: UUID, confirmed: StrictBool = False
) -> dict[str, Any]:
    """Remove a single entry from my playlist. The media itself is retained."""
    if not confirmed:
        raise ToolError("Confirm removing this entry first.")
    a = account(ctx)
    await owned_list(a, playlist_guid, editable=True)
    await lists.remove_item_from_playlist(a.db, playlist_guid, entry_guid, a.user)
    return {"removed": True}
