"""Extract numeric film, series and game provider IDs for search results."""

import logging

logger = logging.getLogger(__name__)


def extract_external_ids(external_ids) -> tuple[int | None, int | None]:
    """Extract ``(tmdb_id, igdb_id)`` from external ID objects."""
    tmdb_id: int | None = None
    igdb_id: int | None = None
    for ext in external_ids or []:
        if ext.provider == "tmdb":
            try:
                tmdb_id = int(ext.external_id)
            except (ValueError, TypeError):
                logger.debug("Non-integer TMDB external ID: %s", ext.external_id)
        elif ext.provider == "igdb":
            try:
                igdb_id = int(ext.external_id)
            except (ValueError, TypeError):
                logger.debug("Non-integer IGDB external ID: %s", ext.external_id)
    return tmdb_id, igdb_id
