"""Use Streamarr's personal lists and playlist ordering."""

from typing import Annotated, Any
from uuid import UUID

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field, StrictBool

from streamarr.modules.collections.models.list import ListItemType
from streamarr.modules.collections.schemas.list import AddItemToListRequest
from streamarr.modules.collections.services import playlists as lists
from streamarr.modules.collections.services.list import (
    MEDIA_TYPE_TO_ITEM_TYPE,
)
from streamarr.modules.integrations.services import personal_lists
from streamarr.modules.integrations.services.personal_lists import owned_list
from streamarr.modules.mcp.access import Limit, Page, account


async def my_lists(ctx: Context, page: Page = 1, limit: Limit = 20) -> dict[str, Any]:
    """List my personal lists, favorites and playlists."""
    return await personal_lists.my_lists(account(ctx), page, limit)


async def list_entries(
    ctx: Context, list_guid: UUID, page: Page = 1, limit: Limit = 20
) -> dict[str, Any]:
    """Read items in one of my own lists. Use entry_guid to remove a playlist entry."""
    return await personal_lists.list_entries(account(ctx), list_guid, page, limit)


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
