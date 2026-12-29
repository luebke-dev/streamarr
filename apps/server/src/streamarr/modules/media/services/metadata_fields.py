"""Catalog fields and locks shared by editors, scanners and metadata providers."""

from collections.abc import Collection, Mapping

from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.shared.extra_data import load_extra_data, load_json_object

TRANSLATABLE = ("title", "tagline", "description")
BASE_FIELDS = (
    "title",
    "original_title",
    "tagline",
    "description",
    "release_date",
    "genres",
    "poster_path",
    "backdrop_path",
)
# These are display values, never IDs, playback settings or relationships.
_VIDEO = ("status", "original_language", "production_companies", "production_countries")
EXTRA_FIELDS = {
    MediaType.MOVIES: (*_VIDEO, "runtime", "budget", "revenue"),
    MediaType.SHOWS: (*_VIDEO, "networks", "type"),
    MediaType.SEASONS: ("networks",),
    MediaType.EPISODES: ("runtime", "episode_type", "production_code"),
    MediaType.GAMES: ("game_modes", "player_perspectives", "themes", "summary"),
    MediaType.ARTISTS: ("country", "artist_type", "disambiguation"),
    MediaType.ALBUMS: ("release_type", "secondary_types", "label"),
    MediaType.SONGS: ("artist", "album_artist", "album"),
    MediaType.AUTHORS: ("birth_date", "death_date", "alternate_names"),
    MediaType.BOOKS: (
        "author_names",
        "publishers",
        "language",
        "narrator",
        "number_of_pages",
    ),
    MediaType.AUDIOBOOK_CHAPTERS: ("narrator", "language"),
}
NAMED_LISTS = frozenset(
    {
        "game_modes",
        "player_perspectives",
        "themes",
        "production_companies",
        "production_countries",
        "networks",
    }
)
LISTS = NAMED_LISTS | {
    "genres",
    "secondary_types",
    "alternate_names",
    "author_names",
    "publishers",
}
NUMBERS = {
    "runtime": 100_000,
    "number_of_pages": 10_000_000,
    "budget": 10**13,
    "revenue": 10**13,
}
RESERVED_KEYS = frozenset({"locked_fields", "metadata_provenance", "manual_metadata"})


def translation_key(language: str, field: str) -> str:
    return f"translation.{language}.{field}"


def metadata_locks(item: MediaItem) -> set[str]:
    """Include explicit locks, curated values and locally stored artwork."""
    data = load_extra_data(item)
    provenance = load_json_object(data.get("metadata_provenance"))
    manual = load_json_object(data.get("manual_metadata"))
    result = set(data.get("locked_fields") or ())
    # A configured game may use a launcher-specific or regional display name.
    # The editor can explicitly opt it back into IGDB title updates.
    if (
        item.media_type == MediaType.GAMES
        and data.get("coordinator")
        and "title" not in provenance
    ):
        result.add("title")
    for field in BASE_FIELDS + EXTRA_FIELDS.get(item.media_type, ()):
        if field in manual or provenance.get(field) in ("manual", "local"):
            result.add(field)
    for field in ("poster_path", "backdrop_path"):
        path = getattr(item, field, None)
        if field in provenance or not path:
            continue
        # TMDB provider image paths are relative, too.
        if path.startswith("/api/media/") or (
            item.media_type == MediaType.GAMES
            and not path.startswith(("https://", "http://"))
        ):
            result.add(field)
    return result


def edit_age_limit(item: MediaItem, min_age: int | None) -> None:
    """Keep local age limits and rating labels together on provider refreshes."""
    data = dict(load_extra_data(item))
    protected = set(data.get("locked_fields") or ())
    provenance = dict(load_json_object(data.get("metadata_provenance")))
    for field in ("min_age", "content_rating"):
        if min_age is not None:
            protected.add(field)
            provenance[field] = "manual"
        elif provenance.get(field) == "manual":
            protected.discard(field)
            provenance.pop(field)
    item.extra_data = {
        **data,
        "locked_fields": sorted(protected),
        "metadata_provenance": provenance,
    }


def edit_metadata_locks(
    item: MediaItem,
    changed: Collection[str],
    locks: Mapping[str, bool] | None = None,
    *,
    language: str | None = None,
) -> None:
    """Protect edits by default. Unlocking alone never clears a displayed value."""
    allowed = (
        TRANSLATABLE
        if language
        else BASE_FIELDS + EXTRA_FIELDS.get(item.media_type, ())
    )
    edits = set(allowed).intersection(changed)
    if not edits and not locks:
        return
    extra = dict(load_extra_data(item))
    protected = set(extra.get("locked_fields") or ())
    provenance = dict(load_json_object(extra.get("metadata_provenance")))
    manual = dict(load_json_object(extra.get("manual_metadata")))
    for name in edits.union(locks or ()):
        field = translation_key(language, name) if language else name
        if locks is None or locks.get(name, True):
            protected.add(field)
            if name in edits:
                provenance[field] = "manual"
        else:
            protected.discard(field)
            manual.pop(field, None)
            if provenance.get(field) != "remote":
                provenance[field] = "unlocked"
    if "manual_metadata" in extra:
        extra["manual_metadata"] = manual
    item.extra_data = {
        **extra,
        "locked_fields": sorted(protected),
        "metadata_provenance": provenance,
    }
