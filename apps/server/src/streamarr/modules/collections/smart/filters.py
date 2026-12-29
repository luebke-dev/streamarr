"""Filter smart collection candidates after matching them to local media.

An item must satisfy every configured filter. The rule's ``item_limit``
bounds the set evaluated in memory.

Supported keys (all optional):

  * ``min_rating`` / ``max_rating`` — float; read from
    ``ExternalRef.extra['vote_average']`` (TMDb's field). Items without
    a numeric rating are dropped when ``min_rating`` is set.
  * ``min_year`` / ``max_year`` — int; from ``MediaItem.release_date``,
    falling back to ``ExternalRef.year``.
  * ``min_age`` / ``max_age`` — int; from ``MediaItem.min_age``.
  * ``availability`` — list[str] of allowed
    ``AvailabilityStatus`` values.
  * ``genre_in`` / ``genre_not_in`` — list[str] (case-insensitive);
    matches ``MediaItem.genres[*].name``. Requires the genres
    relationship to be eager-loaded.
  * ``language`` — list[str] of allowed
    ``ExternalRef.extra['original_language']`` codes.
  * ``require_files`` — bool; when true, items without files are
    dropped (requires ``files`` to be eager-loaded).
"""

from __future__ import annotations

from typing import Any

from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.metadata.providers.list_sources import ExternalRef


def filter_resolved(
    pairs: list[tuple[ExternalRef, MediaItem]],
    rules: dict[str, Any] | None,
) -> list[tuple[ExternalRef, MediaItem]]:
    """Return only the (ref, item) pairs that pass ``rules``."""
    if not rules:
        return pairs

    min_rating = _as_float(rules.get("min_rating"))
    max_rating = _as_float(rules.get("max_rating"))
    min_year = _as_int(rules.get("min_year"))
    max_year = _as_int(rules.get("max_year"))
    min_age = _as_int(rules.get("min_age"))
    max_age = _as_int(rules.get("max_age"))
    availability = _as_str_set(rules.get("availability"))
    languages = _as_str_set(rules.get("language"))
    genre_in = _as_lower_set(rules.get("genre_in"))
    genre_not_in = _as_lower_set(rules.get("genre_not_in"))
    require_files = bool(rules.get("require_files"))

    kept: list[tuple[ExternalRef, MediaItem]] = []
    for ref, item in pairs:
        if not _passes_rating(ref, min_rating, max_rating):
            continue
        if not _passes_year(ref, item, min_year, max_year):
            continue
        if min_age is not None and (item.min_age or 0) < min_age:
            continue
        if max_age is not None and (item.min_age or 999) > max_age:
            continue
        if (
            availability
            and getattr(item.availability_status, "value", item.availability_status)
            not in availability
        ):
            continue
        if languages:
            lang = ref.extra.get("original_language")
            if not lang or lang not in languages:
                continue
        if genre_in or genre_not_in:
            item_genres = {g.name.lower() for g in (item.genres or [])}
            if genre_in and not (item_genres & genre_in):
                continue
            if genre_not_in and (item_genres & genre_not_in):
                continue
        if require_files and not (item.files or []):
            continue
        kept.append((ref, item))
    return kept


# --- helpers ----------------------------------------------------------------


def _passes_rating(
    ref: ExternalRef, lo: float | None, hi: float | None
) -> bool:
    if lo is None and hi is None:
        return True
    rating = ref.extra.get("vote_average")
    if rating is None:
        return lo is None  # no rating → only ok when no minimum demanded
    if lo is not None and rating < lo:
        return False
    if hi is not None and rating > hi:
        return False
    return True


def _passes_year(
    ref: ExternalRef,
    item: MediaItem,
    lo: int | None,
    hi: int | None,
) -> bool:
    if lo is None and hi is None:
        return True
    year: int | None = None
    if item.release_date is not None:
        year = item.release_date.year
    elif ref.year is not None:
        year = ref.year
    if year is None:
        return False
    if lo is not None and year < lo:
        return False
    if hi is not None and year > hi:
        return False
    return True


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_str_set(value: Any) -> set[str]:
    if not value:
        return set()
    if isinstance(value, (str, bytes)):
        return {str(value)}
    if isinstance(value, (list, tuple, set)):
        return {str(v) for v in value if v is not None}
    return set()


def _as_lower_set(value: Any) -> set[str]:
    return {v.lower() for v in _as_str_set(value)}
