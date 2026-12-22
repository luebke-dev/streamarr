"""A user-scoped view of existing Streamarr services for one MCP request."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.auth.security.mcp_permissions import McpPermission
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.media_access import (
    can_read_media,
    get_visible_media_item,
)
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions

Limit = Annotated[int, Field(ge=1, le=25)]
Page = Annotated[int, Field(ge=1, le=10000)]


@dataclass(frozen=True)
class Account:
    db: AsyncSession
    user: User
    permissions: EffectivePermissions
    grants: frozenset[str]

    def require(self, grant: McpPermission) -> None:
        if grant not in self.grants:
            raise ToolError("This key does not allow that action.")

    async def visible(self, guid: UUID) -> MediaItem:
        return await get_visible_media_item(self.db, guid, self.user, self.permissions)

    async def visible_many(self, ids: Iterable[UUID]) -> dict[UUID, MediaItem]:
        items = await ListService(self.db, viewer=self.user).get_media_items_by_guids(
            list(dict.fromkeys(ids))
        )
        return {guid: item for guid, item in items.items() if self.can_read(item)}

    def can_read(self, item: MediaItem) -> bool:
        return can_read_media(self.user, self.permissions, item)


def account(ctx: Context) -> Account:
    request = ctx.request_context.request
    if request is None:
        raise ToolError("A signed-in request is required.")
    return request.state.mcp_access
