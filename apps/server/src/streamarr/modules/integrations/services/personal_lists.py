"""Account-scoped personal lists shared by REST and MCP."""

from typing import Any
from uuid import UUID

from streamarr.modules.collections.models.list import ListType
from streamarr.modules.collections.services import playlists as lists
from streamarr.modules.collections.services.list import (
    ListService,
)
from streamarr.modules.integrations.services.access import (
    Account,
    IntegrationError,
    Limit,
    Page,
)


async def owned_list(a: Account, guid: UUID, *, editable: bool = False):
    row = await ListService(a.db, viewer=a.user).get_by_id(str(guid))
    if (
        not row
        or row.owner_guid != a.user.guid
        or (editable and row.list_type != ListType.USER)
    ):
        raise IntegrationError("Personal list unavailable.")
    return row


async def my_lists(a: Account, page: Page = 1, limit: Limit = 20) -> dict[str, Any]:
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
    a: Account, list_guid: UUID, page: Page = 1, limit: Limit = 20
) -> dict[str, Any]:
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
