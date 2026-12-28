"""Central media access policy helpers.

Routers should call these helpers instead of open-coding library and
parental-control checks. They intentionally stay small and dependency-free so
they can be reused from API handlers, services, and tests.
"""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions
from streamarr.modules.users.services.permission import MEDIA_TYPE_TO_LIBRARY
from streamarr.shared.age_rating import (
    CatalogLimit,
    TitleFilter,
    age_filter_clause,
    is_allowed,
)


def _media_type_value(media_type: MediaType | str | None) -> str | None:
    if media_type is None:
        return None
    return media_type.value if hasattr(media_type, "value") else str(media_type)


def library_for_media_type(media_type: MediaType | str | None) -> str | None:
    """Return the permission library key for a media type."""
    media_type_value = _media_type_value(media_type)
    if media_type_value is None:
        return None
    return MEDIA_TYPE_TO_LIBRARY.get(media_type_value.upper())


def max_age_for_user(
    user: User, permissions: EffectivePermissions | None = None
) -> int | None:
    """Administrators have no parental gate. Preserve zero as an explicit age."""
    if user.is_superuser:
        return None
    effective = permissions or getattr(user, "_request_permissions", None)
    age = getattr(effective, "parental_max_age", None)
    return age if isinstance(age, int) else getattr(user, "parental_max_age", None)


def catalog_limit(
    user: User,
    permissions: EffectivePermissions | None = None,
    *,
    metadata: bool = True,
) -> CatalogLimit:
    if user.is_superuser:
        return None
    effective = permissions or getattr(user, "_request_permissions", None)
    age = max_age_for_user(user, effective)
    rules = getattr(effective, "title_rules", None)
    if (
        effective is None
        or not isinstance(rules, dict)
        or not rules
        and (age is None or not metadata)
    ):
        return age
    visible = frozenset(
        kind
        for kind, library in MEDIA_TYPE_TO_LIBRARY.items()
        if metadata
        and effective.library_controls.get(library, {}).get("show_restricted")
    )
    if not rules and not visible:
        return age
    return TitleFilter(
        age,
        rules.get("block", frozenset()),
        rules.get("allow", frozenset()),
        frozenset(
            kind
            for kind, library in MEDIA_TYPE_TO_LIBRARY.items()
            if library in effective.restricted_libraries
        ),
        rules.get("listed", frozenset()),
        visible,
    )


def allowed_media_types_for_permissions(
    user: User,
    permissions: EffectivePermissions,
) -> list[MediaType] | None:
    """Return media types visible to the user.

    ``None`` means unrestricted. Superusers bypass per-user library filtering;
    disabled-library filtering still belongs to the data service.
    """
    if user.is_superuser:
        return None
    allowed_libraries = set(permissions.allowed_libraries)
    return [
        media_type
        for media_type in MediaType
        if library_for_media_type(media_type) in allowed_libraries
    ]


def visible_items(
    query,
    user: User,
    permissions: EffectivePermissions,
    *,
    model=MediaItem,
    metadata=True,
):
    """Apply the same library and parental filters to an item or its SQL alias."""
    types = allowed_media_types_for_permissions(user, permissions)
    if types is not None:
        query = query.where(model.media_type.in_(types))
    return query.where(
        age_filter_clause(
            catalog_limit(user, permissions, metadata=metadata), model=model
        )
    )


def can_access_library(
    user: User,
    permissions: EffectivePermissions,
    media_type: MediaType | str | None,
) -> bool:
    """Return whether the user can access the library for a media type."""
    if user.is_superuser:
        return True
    library_name = library_for_media_type(media_type)
    return library_name is None or library_name in permissions.allowed_libraries


def title_denial(
    user: User, permissions: EffectivePermissions, media_item: MediaItem
) -> str | None:
    limit = catalog_limit(user, permissions, metadata=False)
    if isinstance(limit, TitleFilter):
        if reason := limit.denial(media_item.guid, media_item.media_type):
            return reason
        if media_item.guid in limit.approved:
            return None
        limit = limit.age
    return _age_denial(media_item, limit)


def server_allows_exception(permissions: EffectivePermissions, item: MediaItem) -> bool:
    """An individual playback grant cannot relax a server age or list ceiling."""
    if item.guid in permissions.title_rules.get("server_allow", ()):
        return True
    if library_for_media_type(item.media_type) in permissions.server_lists:
        return False
    return _age_denial(item, permissions.server_age) is None


def _age_denial(media_item: MediaItem, limit: int | None) -> str | None:
    if limit is None:
        return None
    rating = media_item.min_age
    if rating is None:
        # Never trigger implicit async I/O for a partially loaded row.
        if isinstance(media_item, MediaItem):
            rating = vars(media_item).get("inherited_min_age")
        else:
            rating = getattr(media_item, "inherited_min_age", None)
    return (
        None if is_allowed(rating, limit, media_type=media_item.media_type) else "age"
    )


def can_read_media(
    user: User,
    permissions: EffectivePermissions,
    media_item: MediaItem,
) -> bool:
    """Return whether a user may see a media item."""
    return (
        can_access_library(user, permissions, media_item.media_type)
        and title_denial(user, permissions, media_item) is None
    )


def can_discover_media(
    user: User, permissions: EffectivePermissions, media_item: MediaItem
) -> bool:
    """A locked poster is allowed to expose metadata, never streams or files."""
    if not can_access_library(user, permissions, media_item.media_type):
        return False
    reason = title_denial(user, permissions, media_item)
    if not reason:
        return True
    controls = getattr(permissions, "library_controls", None)
    library = library_for_media_type(media_item.media_type)
    return bool(
        reason != "blocked"
        and isinstance(controls, dict)
        and controls.get(library, {}).get("show_restricted")
    )


def can_mutate_media(user: User, _media_item: MediaItem | None = None) -> bool:
    """Return whether a user may mutate global media/library data."""
    return user.is_superuser


def require_media_mutation_access(
    user: User,
    media_item: MediaItem | None = None,
) -> None:
    """Raise 403 when a user may not mutate global media/library data."""
    if can_mutate_media(user, media_item):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Media mutation requires administrator privileges",
    )


def require_library_access_for_media_type(
    user: User,
    permissions: EffectivePermissions,
    media_type: MediaType | str | None,
) -> None:
    """Raise 403 when a user cannot access the library for a media type."""
    if can_access_library(user, permissions, media_type):
        return
    library_name = library_for_media_type(media_type) or "media"
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"Access denied to {library_name} library",
    )


def require_library_access(
    user: User,
    permissions: EffectivePermissions,
    library_name: str | None,
) -> None:
    """Raise 403 when a user cannot access a library by its permission key.

    Use this when the caller already resolved a library key (e.g. from a search
    type) rather than from a media type. Superusers bypass the check.
    """
    if (
        user.is_superuser
        or library_name is None
        or library_name in permissions.allowed_libraries
    ):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"Access denied to {library_name} library",
    )


def require_media_read_access(
    user: User,
    permissions: EffectivePermissions,
    media_item: MediaItem,
    *,
    hide_age_denials: bool = False,
    metadata: bool = False,
) -> None:
    """Raise when a user may not read a media item."""
    require_library_access_for_media_type(user, permissions, media_item.media_type)
    allowed = can_discover_media if metadata else can_read_media
    if allowed(user, permissions, media_item):
        return
    if hide_age_denials:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media item not found",
        )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Blocked by parental control",
    )


def require_game_stream_access(permissions: EffectivePermissions | None) -> int:
    """Check eligibility for a game transfer or launch before reserving resources."""
    limit = permissions.max_game_streams if permissions else 0
    if limit <= 0:
        raise HTTPException(403, "Game streaming is not allowed for your account.")
    return limit


def require_media_play_access(
    user: User,
    permissions: EffectivePermissions,
    media_item: MediaItem,
) -> None:
    """Raise when a user may not play a media item."""
    if (
        getattr(permissions, "stream_exception", None)
        and permissions.stream_exception == media_item.guid
        and server_allows_exception(permissions, media_item)
    ):
        require_library_access_for_media_type(user, permissions, media_item.media_type)
        if title_denial(user, permissions, media_item) != "blocked":
            require_library_time(permissions, media_item.media_type)
            return
    require_media_read_access(user, permissions, media_item)
    require_library_time(permissions, media_item.media_type)


def playback_denial(
    user: User, permissions: EffectivePermissions, media_item: MediaItem
) -> str | None:
    return title_denial(user, permissions, media_item) or time_denial(
        permissions, media_item.media_type
    )


def lock_fields(user: User, permissions: EffectivePermissions, item: MediaItem) -> dict:
    """Expose the reason and action, without any admin configuration."""
    if not (reason := playback_denial(user, permissions, item)):
        return {}
    right = {
        "outside_hours": "request_outside_hours",
        "budget_exhausted": "request_time",
    }.get(reason, "request_access")
    clock = permissions.library_time.get(library_for_media_type(item.media_type) or "")
    return {
        "playback_denial": reason,
        "may_request_access": reason != "blocked"
        and getattr(permissions, right, False) is True
        and server_allows_exception(permissions, item)
        and (clock is None or reason not in clock.server_limits),
    }


def time_denial(permissions: EffectivePermissions, media_type) -> str | None:
    times = getattr(permissions, "library_time", None)
    if isinstance(times, dict) and (library := library_for_media_type(media_type)):
        state = times.get(library)
        if state and not state.allowed:
            return state.reason or "outside_hours"
    return None


def require_library_time(permissions: EffectivePermissions, media_type) -> None:
    if reason := time_denial(permissions, media_type):
        raise HTTPException(403, detail=reason)


def require_media_offline_access(
    user: User,
    permissions: EffectivePermissions,
    media_item: MediaItem,
    *,
    hide_age_denials: bool = False,
) -> None:
    """Raise when a user may not request an offline copy of a media item."""
    require_media_read_access(
        user, permissions, media_item, hide_age_denials=hide_age_denials
    )
    require_library_time(permissions, media_item.media_type)
    if permissions.offline_download_limit == 0:
        raise HTTPException(status_code=403, detail="Offline downloads disabled")


async def get_playable_media_item(
    db: AsyncSession,
    item_guid: uuid.UUID,
    user: User,
    permissions: EffectivePermissions,
) -> MediaItem:
    """Playback needs the item and its access policy, not genres or platforms."""
    item = await db.get(MediaItem, item_guid)
    if item is None:
        raise HTTPException(status_code=404, detail="Media not found")
    require_media_play_access(user, permissions, item)
    return item


async def get_visible_media_item(
    db: AsyncSession,
    item_guid: uuid.UUID,
    user: User,
    permissions: EffectivePermissions,
    *,
    hide_age_denials: bool = True,
    metadata: bool = False,
) -> MediaItem:
    """Fetch a media item and enforce read access, or raise 404/403.

    Single source of truth for the ``fetch + require_media_read_access`` gate
    that every per-item media sub-router needs. Routers should call this instead
    of re-deriving the check so a change to visibility rules applies everywhere.
    """
    media_item = await db.get(MediaItem, item_guid)
    if media_item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media item not found",
        )
    require_media_read_access(
        user,
        permissions,
        media_item,
        hide_age_denials=hide_age_denials,
        metadata=metadata,
    )
    return media_item
