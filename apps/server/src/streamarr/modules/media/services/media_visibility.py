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
from sqlalchemy.sql.elements import ColumnElement

from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import (
    allowed_media_types_for_permissions,
    catalog_limit,
    require_library_access_for_media_type,
)
from streamarr.shared.age_rating import age_filter_clause


def catalog_root() -> ColumnElement[bool]:
    """Books remain independent titles even when grouped under an author."""
    return or_(MediaItem.parent_guid.is_(None), MediaItem.media_type == MediaType.BOOKS)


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
    conditions.append(age_filter_clause(catalog_limit(current_user, permissions)))
    return conditions
