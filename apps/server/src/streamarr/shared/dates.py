"""Shared date-parsing utilities."""

import logging
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime

logger = logging.getLogger(__name__)


def parse_partial_date(date_str: str | None) -> date | None:
    """Parse a partial release date string (YYYY, YYYY-MM, or YYYY-MM-DD) to a date or None."""
    if not date_str:
        return None
    try:
        if len(date_str) == 4:
            return datetime.strptime(date_str, "%Y").date()
        if len(date_str) == 7:
            return datetime.strptime(date_str, "%Y-%m").date()
        return datetime.strptime(date_str, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        logger.debug("Invalid release date: %s", date_str)
        return None


# Compatibility for existing integrations.
parse_spotify_date = parse_partial_date


def release_timestamp(value: object) -> datetime | None:
    """Normalize indexer ISO/RFC dates and database timestamps to UTC."""
    try:
        if isinstance(value, datetime):
            stamp = value
        elif isinstance(value, date):
            stamp = datetime.combine(value, datetime.min.time())
        elif isinstance(value, str) and value.strip():
            raw = value.strip()
            try:
                stamp = datetime.fromisoformat(raw)
            except ValueError:
                stamp = parsedate_to_datetime(raw)
        else:
            return None
        if stamp.tzinfo is None:
            return stamp.replace(tzinfo=UTC)
        return stamp.astimezone(UTC)
    except (ValueError, TypeError, OverflowError):
        return None


def publication_time(release: dict) -> datetime | None:
    return release_timestamp(release.get("publish_date")) or release_timestamp(
        release.get("pubDate")
    )
