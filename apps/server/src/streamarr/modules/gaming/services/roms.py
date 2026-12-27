"""Per-user ROM choice. The browser only sees file IDs and display names."""

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.gaming.services.game_platforms import (
    PC_PACKAGE,
    emulator_file,
    platform_from_path,
)
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.media.services.media_access import visible_items
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions
from streamarr.modules.users.services.user import UserService


@dataclass(frozen=True, slots=True)
class Rom:
    guid: UUID
    owner: UUID
    path: str
    platform: str

    @property
    def name(self) -> str:
        return Path(self.path).name


def preferred_id(user: User, game: UUID) -> str | None:
    preferences = getattr(user, "gaming_preferences", None) or {}
    return (preferences.get("rom_selections") or {}).get(str(game))


async def choices(
    db: AsyncSession, user: User, permissions: EffectivePermissions, game: UUID
) -> list[Rom]:
    """Only direct files and accessible regional variants, never arbitrary file IDs."""
    query = (
        select(MediaFile.guid, MediaFile.media_item_guid, MediaFile.file_path)
        .join(MediaItem, MediaFile.media_item_guid == MediaItem.guid)
        .where(
            MediaItem.media_type == MediaType.GAMES,
            MediaFile.format.is_distinct_from(PC_PACKAGE),
            (MediaItem.guid == game) | (MediaItem.parent_guid == game),
        )
        .order_by(MediaFile.file_name, MediaFile.guid)
    )
    result = []
    for guid, owner, path in await db.execute(visible_items(query, user, permissions)):
        if not path or not emulator_file(path):
            continue
        platform = platform_from_path(path)
        if platform:
            result.append(Rom(guid, owner, path, platform))
    return result


async def save(db: AsyncSession, user: User, game: UUID, file_id: UUID) -> None:
    service = UserService(db)
    account = await service.get_by_guid(user.guid, for_update=True)
    if not account:
        raise ValueError("Account not found")
    selected = dict((account.gaming_preferences or {}).get("rom_selections") or {})
    selected[str(game)] = str(file_id)
    await service.update_gaming_preferences(account, {"rom_selections": selected})
