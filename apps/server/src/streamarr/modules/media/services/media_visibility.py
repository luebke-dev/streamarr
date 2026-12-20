"""Shared media-visibility query helpers (library + parental-age gate).

These build the ``MediaItem`` filter conditions that enforce the same
library-access and ``parental_max_age`` rules the search and suggestion
endpoints apply. They live in a service module so the suggestions router and
the page-layout renderer share one implementation instead of the renderer
reaching into the router's private helpers — the layering gap that let the
list/trending/favorite rows skip the gate.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import or_

from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import (
    allowed_media_types_for_permissions,
    max_age_for_user,
    require_library_access_for_media_type,
)


def media_types_for_library(library: str) -> list[MediaType]:
    """Resolve a parent library to concrete values stored on media items."""
    category = library.upper()
    if category in MediaType.__members__ and category_for(category) != category:
        return [MediaType[category]]
    return [kind for kind in MediaType if category_for(kind) == category]


def allowed_media_types(
    current_user,
    permissions,
    requested_type: MediaType | Literal["MUSIC"] | None = None,
) -> list[MediaType]:
    """Media types the user may see; raises 403 for an explicit denied type."""
    if requested_type:
        require_library_access_for_media_type(current_user, permissions, requested_type)
        if requested_type == "MUSIC":
            return media_types_for_library(requested_type)
        return [requested_type]

    allowed = allowed_media_types_for_permissions(current_user, permissions)
    return list(MediaType) if allowed is None else allowed


def visibility_conditions(
    current_user, permissions, media_type: MediaType | Literal["MUSIC"] | None
):
    """SQLAlchemy conditions gating ``MediaItem`` by library + parental age."""
    conditions = [
        MediaItem.media_type.in_(
            allowed_media_types(current_user, permissions, media_type)
        )
    ]
    max_age = max_age_for_user(current_user)
    if max_age is not None:
        conditions.append(
            or_(
                MediaItem.min_age.is_(None),
                MediaItem.min_age <= max_age,
            )
        )
    return conditions
