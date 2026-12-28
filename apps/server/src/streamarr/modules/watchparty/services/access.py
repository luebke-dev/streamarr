"""Watch party audience and playback access, shared by HTTP and WebSocket."""

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import and_, false, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import (
    get_visible_media_item,
    visible_items,
)
from streamarr.modules.users.models.friendship import Friendship, FriendshipStatus
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService
from streamarr.modules.watchparty.models.party import WatchParty, WatchPartyMember

_VIDEO = {MediaType.MOVIES: "movie", MediaType.EPISODES: "episode"}
_MEDIA_TYPES = {**_VIDEO, MediaType.GAMES: "game"}


def _allowed_types(permissions):
    from streamarr.modules.media.services.media_access import time_denial

    eligible = (
        _MEDIA_TYPES if permissions and permissions.max_game_streams > 0 else _VIDEO
    )
    return {
        kind: name
        for kind, name in eligible.items()
        if not time_denial(permissions, kind)
    }


def active_party():
    return and_(
        WatchParty.is_active,
        WatchParty.expires_at > datetime.now(UTC),
        WatchParty.owner.has(User.is_active),
    )


def connected_member(user_id: uuid.UUID):
    return and_(WatchPartyMember.user_id == user_id, WatchPartyMember.is_connected)


def participating(user_id: uuid.UUID, *, control: bool = False):
    """A past membership grants neither read access nor control."""
    member = WatchParty.members.any(connected_member(user_id))
    if control:
        member = and_(member, WatchParty.allow_control)
    eligible = or_(WatchParty.owner_id == user_id, member)
    return (
        and_(eligible, WatchParty.media_type.is_distinct_from("game"))
        if control
        else eligible
    )


def discoverable(user_id: uuid.UUID, friends_only: bool):
    """Use the same predicate when listing a party and when joining by its ID."""
    if not friends_only:
        return True
    friend = (
        select(Friendship.guid)
        .where(
            Friendship.between(user_id, WatchParty.owner_id),
            Friendship.status == FriendshipStatus.accepted,
        )
        .exists()
    )
    # A guest already admitted by code may return on another device.
    return or_(participating(user_id), friend)


async def party_viewer(db: AsyncSession, user_id: uuid.UUID):
    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise ValueError("Not authorized")
    return user, await PermissionService(db).resolve_user_permissions(user_id)


def require_party(permissions, *, create=False, control=False) -> None:
    if (
        permissions is None
        or not permissions.party_join
        or (create and not permissions.party_create)
        or (control and not permissions.party_control)
    ):
        raise HTTPException(403, "Party permission required")


async def playable_party(
    db: AsyncSession, user_id: uuid.UUID, *, take_controller=False
):
    """A party code can replace a friendship, never a library or age grant."""
    user, permissions = await party_viewer(db, user_id)
    if not permissions.party_join or (
        take_controller and not permissions.party_control
    ):
        return false()
    title = visible_items(
        select(MediaItem.guid)
        .where(
            MediaItem.guid == WatchParty.media_id,
            MediaItem.media_type.in_(_allowed_types(permissions)),
        )
        .correlate(WatchParty),
        user,
        permissions,
        metadata=False,
    )
    platforms = permissions.game_platforms
    return and_(
        true()
        if platforms is None
        else or_(
            WatchParty.game_session_id.is_(None),
            WatchParty.game_platform.in_(platforms.keys()),
        ),
        true() if permissions.party_create else WatchParty.owner_id != user_id,
        true()
        if permissions.party_control
        else WatchParty.game_host_id.is_distinct_from(user_id),
        or_(WatchParty.media_id.is_(None), title.exists()),
    )


async def set_party_media(
    db: AsyncSession, party: WatchParty, user_id: uuid.UUID, media_id: uuid.UUID
) -> None:
    """Only share the type and title resolved from the host's available media."""
    user, permissions = await party_viewer(db, user_id)
    item = await get_visible_media_item(db, media_id, user, permissions)
    if item.media_type not in _allowed_types(permissions):
        raise ValueError("Unsupported or unavailable party media")
    require_party(permissions, control=item.media_type == MediaType.GAMES)
    if item.media_type == MediaType.GAMES:
        party.allow_control = False
    party.media_id = item.guid
    party.media_type = _MEDIA_TYPES[item.media_type]
    party.media_title = item.title


async def may_participate(
    db: AsyncSession,
    user_id: uuid.UUID,
    party_id: uuid.UUID,
    *,
    control: bool = False,
    media_id: uuid.UUID | None = None,
) -> bool:
    stmt = select(WatchParty.guid).where(
        WatchParty.guid == party_id,
        active_party(),
        participating(user_id, control=control),
        await playable_party(db, user_id),
    )
    if media_id is not None:
        # A queued media change must still describe the currently authorized title.
        stmt = stmt.where(WatchParty.media_id == media_id)
    return bool(await db.scalar(stmt))
