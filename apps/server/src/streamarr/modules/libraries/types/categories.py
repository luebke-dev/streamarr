"""Canonical media-type -> parent-library-category mapping.

Single source of truth for how the fine-grained ``MediaType`` values
(SEASONS/EPISODES, ARTISTS/ALBUMS/SONGS, AUDIOBOOK_CHAPTERS, ...) roll up into
their top-level library category. This also covers historical values for
permission checks. The per-subsystem variants (quality-profile plugin keys, permission
library names, ...) are derived from this map so adding a new subtype only
requires editing one place.
"""

from __future__ import annotations

from typing import Any

# media_type value -> parent library category (uppercase, plugin-key style).
MEDIA_TYPE_TO_CATEGORY: dict[str, str] = {
    "MOVIES": "MOVIES",
    "SHOWS": "SHOWS",
    "SEASONS": "SHOWS",
    "EPISODES": "SHOWS",
    "MUSIC": "MUSIC",
    "ARTISTS": "MUSIC",
    "ALBUMS": "MUSIC",
    "SONGS": "MUSIC",
    "AUTHORS": "BOOKS",
    "BOOKS": "BOOKS",
    "AUDIOBOOKS": "BOOKS",
    "AUDIOBOOK_CHAPTERS": "BOOKS",
    "GAMES": "GAMES",
    "PHOTOS": "PHOTOS",
    "HOME_VIDEOS": "PHOTOS",
}

# Parent library category -> library permission name (SHOWS is exposed as
# "series" for historical reasons).
_CATEGORY_TO_LIBRARY = {
    "MOVIES": "movies",
    "SHOWS": "series",
    "MUSIC": "music",
    "BOOKS": "books",
    "GAMES": "games",
    "PHOTOS": "photos",
}

# Mapping from MediaType enum values to library permission names, derived from
# the canonical category map so subtypes stay in sync automatically.
MEDIA_TYPE_TO_LIBRARY = {
    mt: _CATEGORY_TO_LIBRARY[cat] for mt, cat in MEDIA_TYPE_TO_CATEGORY.items()
}

# Downloadable categories that have a library plugin + quality profile.
DOWNLOADABLE_CATEGORIES: tuple[str, ...] = (
    "MOVIES",
    "SHOWS",
    "MUSIC",
    "BOOKS",
    "GAMES",
)


def default_library_path(category: str) -> str:
    return f"/library/{category.lower()}"


def library_defaults(category: str) -> dict[str, Any]:
    """Fresh values for the settings store, library plugins and admin forms."""
    kind = category.upper()
    defaults: dict[str, Any] = {
        "enabled": True,
        "library_path": default_library_path(kind),
    }
    if kind in DOWNLOADABLE_CATEGORIES:
        defaults["enable_on_demand_downloads"] = True
    if kind in {"MOVIES", "SHOWS", "MUSIC"}:
        defaults.update(
            enable_prefetch_downloads=False, download_rules=[], on_demand_rules=[]
        )
    if kind == "SHOWS":
        defaults["hide_season_zero"] = False
    return defaults


def media_type_name(media_type: Any) -> str:
    """Normalize a MediaType enum or string to its uppercase value name."""
    return str(getattr(media_type, "value", media_type) or "").upper()


def category_for(media_type: Any) -> str | None:
    """Parent library category for a media type, or None if unknown."""
    return MEDIA_TYPE_TO_CATEGORY.get(media_type_name(media_type))


def plugin_key_for(media_type: Any) -> str:
    """Only downloadable library categories have a quality profile."""
    category = category_for(media_type)
    return category if category in DOWNLOADABLE_CATEGORIES else ""
