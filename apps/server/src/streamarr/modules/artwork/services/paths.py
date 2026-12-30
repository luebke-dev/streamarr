"""Provider artwork paths shared by metadata imports and catalog cards."""

import re

from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.shared.extra_data import load_extra_data


def tmdb_image_path(value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"/[\w-]+\.(?:png|jpg|webp)", value):
        return value
    return None


def card_logo_fields(item: MediaItem) -> dict[str, dict[str, str]]:
    """Keep the detail page's logo shape without exposing unrelated extra data."""
    if item.media_type in (MediaType.MOVIES, MediaType.SHOWS):
        if path := tmdb_image_path(load_extra_data(item).get("logo_path")):
            return {"extra_data": {"logo_path": path}}
    return {}
