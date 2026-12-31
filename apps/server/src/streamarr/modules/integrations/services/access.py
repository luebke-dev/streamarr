"""A scoped view of the existing Streamarr services for one external client."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import and_, true
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.collections.services.list import ListService
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import (
    allowed_media_types_for_permissions,
    can_read_media,
    get_visible_media_item,
    require_library_time,
)
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions

PLAYABLE_TYPES = frozenset(
    {
        MediaType.MOVIES,
        MediaType.EPISODES,
        MediaType.SONGS,
        MediaType.BOOKS,
        MediaType.AUDIOBOOK_CHAPTERS,
    }
)

Limit = Annotated[int, Field(ge=1, le=25)]
Page = Annotated[int, Field(ge=1, le=10000)]


class IntegrationError(Exception):
    """An expected, safe message for the user of a connected app."""


@dataclass(frozen=True)
class Account:
    db: AsyncSession
    user: User
    permissions: EffectivePermissions
    grants: frozenset[str]
    command_channel: Literal["integration", "mcp"] = "integration"

    def require(self, grant: str) -> None:
        if grant not in self.grants:
            raise IntegrationError("This connection does not allow that action.")

    async def visible(self, guid: UUID) -> MediaItem:
        return await get_visible_media_item(self.db, guid, self.user, self.permissions)

    async def playable(self, guid: UUID) -> MediaItem:
        """Connected apps must have regular read access, even during a stream exception."""
        item = await self.visible(guid)
        require_library_time(self.permissions, item.media_type)
        return item

    async def visible_many(self, ids: Iterable[UUID]) -> dict[UUID, MediaItem]:
        items = await ListService(self.db, viewer=self.user).get_media_items_by_guids(
            list(dict.fromkeys(ids))
        )
        return {guid: item for guid, item in items.items() if self.can_read(item)}

    def catalog_filter(self, existing=None):
        """Constrain list and favorite counts before pagination."""
        condition = existing if existing is not None else true()
        types = allowed_media_types_for_permissions(self.user, self.permissions)
        return (
            condition
            if types is None
            else and_(condition, MediaItem.media_type.in_(types))
        )

    def can_read(self, item: MediaItem) -> bool:
        return can_read_media(self.user, self.permissions, item)
