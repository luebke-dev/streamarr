"""Shared SQL filters for library browsing, search, facets and counts."""

import uuid
from typing import TypedDict

from sqlalchemy import (
    ColumnElement,
    String,
    Text,
    and_,
    cast,
    extract,
    false,
    func,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import ARRAY

from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaType,
    media_genre_table,
    media_platform_table,
)
from streamarr.modules.media.services.normalizers import TRAILER_KEYS
from streamarr.modules.music.services.tracks import music_query_words


class MediaFilters(TypedDict, total=False):
    library_guid: uuid.UUID | None
    media_type: MediaType | tuple[MediaType, ...] | None
    parent_guid: uuid.UUID | None
    genre_id: int | None
    genre_ids: list[int] | None
    genre_names: list[str] | None
    exclude_genre_ids: list[int] | None
    exclude_genre_names: list[str] | None
    top_level_only: bool
    include_music_children: bool
    availability: str | None
    catalog_filter: ColumnElement[bool] | None
    has_poster: bool | None
    has_description: bool | None
    platform_id: int | None
    platform_ids: list[int] | None
    exclude_platform_ids: list[int] | None
    year: int | None
    years: list[int] | None
    exclude_years: list[int] | None
    start_year: int | None
    end_year: int | None
    content_rating: str | None
    exclude_content_ratings: list[str] | None
    studio_name: str | None
    container: str | None
    exclude_containers: list[str] | None
    has_backdrop: bool | None
    is_favorite: bool | None
    is_played: bool | None
    list_guid: uuid.UUID | None
    for_you: bool
    user_guid: uuid.UUID | None
    person_guid: uuid.UUID | None
    person_name: str | None
    exclude_person_guid: uuid.UUID | None
    exclude_person_name: str | None
    search_term: str | None
    game_matches: set[uuid.UUID]
    title_only: bool
    allowed_media_types: list[MediaType] | None
    include_disabled_libraries: bool
    max_age: int | None


def trailer_metadata_clause(dialect: str) -> ColumnElement[bool]:
    """Narrow the candidate set without serializing every JSONB document as text."""
    data = MediaItem.extra_data
    if dialect == "postgresql":
        # Older serialized objects need the same Python normalization as native JSON.
        keys = cast(list(TRAILER_KEYS), ARRAY(Text))
        return or_(data.bool_op("?|")(keys), func.jsonb_typeof(data) == "string")
    metadata = cast(data, String)
    return or_(*(metadata.contains(key, autoescape=True) for key in TRAILER_KEYS))


def _combined_int_filters(
    single_value: int | None,
    values: list[int] | None,
) -> list[int]:
    combined: list[int] = []
    if single_value is not None:
        combined.append(single_value)
    if values:
        combined.extend(value for value in values if value is not None)
    return sorted(set(combined))


def _clean_int_values(values: list[int] | None) -> list[int]:
    if not values:
        return []
    return sorted({value for value in values if value is not None})


def _clean_lower_values(values: list[str] | None) -> list[str]:
    if not values:
        return []
    return sorted({value.strip().lower() for value in values if value.strip()})


def _genres(query, ids, names, *, exclude=False):
    if not ids and not names:
        return query
    items = select(media_genre_table.c.media_item_guid)
    conditions = []
    if ids:
        conditions.append(media_genre_table.c.genre_id.in_(ids))
    if names:
        from streamarr.modules.media.models.genre import Genre

        items = items.join(Genre, Genre.id == media_genre_table.c.genre_id)
        conditions.append(func.lower(Genre.name).in_(names))
    match = MediaItem.guid.in_(items.where(or_(*conditions)))
    return query.where(~match if exclude else match)


def _platforms(query, ids, *, exclude=False):
    if not ids:
        return query
    items = select(media_platform_table.c.media_item_guid).where(
        media_platform_table.c.platform_id.in_(ids)
    )
    match = MediaItem.guid.in_(items)
    return query.where(~match if exclude else match)


def _cast(query, guid, name, *, exclude=False):
    if guid is None and not name:
        return query
    from streamarr.modules.media.models.person import MediaCast, Person

    items = select(MediaCast.media_item_guid)
    if guid is not None:
        items = items.where(MediaCast.person_guid == guid)
    if name:
        items = items.join(Person, Person.guid == MediaCast.person_guid).where(
            Person.name.ilike(f"%{name.strip()}%")
        )
    match = MediaItem.guid.in_(items)
    return query.where(~match if exclude else match)


def _release_metadata(query, filters: MediaFilters):
    year = filters.get("year")
    years = filters.get("years")
    exclude_years = filters.get("exclude_years")
    start_year = filters.get("start_year")
    end_year = filters.get("end_year")
    content_rating = filters.get("content_rating")
    exclude_content_ratings = filters.get("exclude_content_ratings")
    studio_name = filters.get("studio_name")
    if year is not None:
        query = query.where(extract("year", MediaItem.release_date) == year)
    year_values = _clean_int_values(years)
    if year_values:
        query = query.where(extract("year", MediaItem.release_date).in_(year_values))
    exclude_year_values = _clean_int_values(exclude_years)
    if exclude_year_values:
        query = query.where(
            extract("year", MediaItem.release_date).notin_(exclude_year_values)
        )
    if start_year is not None:
        query = query.where(extract("year", MediaItem.release_date) >= start_year)
    if end_year is not None:
        query = query.where(extract("year", MediaItem.release_date) <= end_year)
    if content_rating:
        query = query.where(MediaItem.content_rating == content_rating)
    exclude_rating_values = _clean_lower_values(exclude_content_ratings)
    if exclude_rating_values:
        query = query.where(
            func.lower(MediaItem.content_rating).notin_(exclude_rating_values)
        )
    if studio_name:
        # Structured lookup scoped to the studio-related keys of the JSONB
        # payload (``extra_data -> key`` on Postgres, JSON path on SQLite)
        # instead of a substring ILIKE over the *whole* serialized blob,
        # which matched unrelated fields (false positives) and forced a
        # full scan. Casting each sub-document to text keeps it tolerant of
        # both scalar values (``studio``) and nested company lists
        # (``production_companies: [{"name": ...}]``). Mirrors the key set
        # used by ``_extract_studio_names`` in the filters endpoint.
        needle = f"%{studio_name.strip().lower()}%"
        studio_keys = (
            "studio",
            "studios",
            "production_company",
            "production_companies",
        )
        query = query.where(
            or_(
                *(
                    func.lower(cast(MediaItem.extra_data[key], String)).like(needle)
                    for key in studio_keys
                )
            )
        )
    return query


def _containers(query, filters: MediaFilters):
    container = filters.get("container")
    exclude_containers = filters.get("exclude_containers")
    if container:
        query = query.where(
            MediaItem.guid.in_(
                select(MediaFile.media_item_guid)
                .where(func.lower(MediaFile.format) == container.strip().lower())
                .distinct()
            )
        )
    exclude_container_values = _clean_lower_values(exclude_containers)
    if exclude_container_values:
        query = query.where(
            MediaItem.guid.notin_(
                select(MediaFile.media_item_guid)
                .where(func.lower(MediaFile.format).in_(exclude_container_values))
                .distinct()
            )
        )
    return query


def _artwork_and_description(query, filters: MediaFilters):
    has_poster = filters.get("has_poster")
    has_description = filters.get("has_description")
    has_backdrop = filters.get("has_backdrop")
    if has_poster is True:
        query = query.where(MediaItem.poster_path.isnot(None))
    elif has_poster is False:
        query = query.where(MediaItem.poster_path.is_(None))

    if has_backdrop is True:
        query = query.where(MediaItem.backdrop_path.isnot(None))
    elif has_backdrop is False:
        query = query.where(MediaItem.backdrop_path.is_(None))

    if has_description is True:
        query = query.where(
            MediaItem.description.isnot(None), MediaItem.description != ""
        )
    elif has_description is False:
        query = query.where(
            (MediaItem.description.is_(None)) | (MediaItem.description == "")
        )

    return query


def _list_items(query, filters: MediaFilters, *, ranked: bool):
    """Keep list membership, access and ordering upstream of counts and paging."""
    list_guid = filters.get("list_guid")
    for_you = filters.get("for_you")
    if list_guid is None and not for_you:
        return query

    from streamarr.modules.collections.models.list import List as ListModel
    from streamarr.modules.collections.models.list import ListItem, ListType

    viewer = filters.get("user_guid")
    if viewer is None:
        return query.where(false())
    conditions = [
        ListModel.is_active.is_(True),
        ListModel.deleted_at.is_(None),
        ListModel.visible_to(viewer),
    ]
    if list_guid is not None:
        conditions.append(ListModel.guid == list_guid)
    if for_you:
        conditions.extend(
            (
                ListModel.owner_guid == viewer,
                ListModel.list_type == ListType.SYSTEM,
                ListModel.update_source.startswith("rec:for_you:", autoescape=True),
            )
        )
    entries = (
        select(ListItem.item_guid)
        .join(ListModel, ListModel.guid == ListItem.list_guid)
        .where(*conditions)
    )
    if not ranked:
        return query.where(MediaItem.guid.in_(entries))

    # Interleave the ranked recommendation lists, with a single row per title.
    ranks = (
        entries.add_columns(
            func.min(ListItem.order_index).label("position"),
            func.max(ListModel.updated_at).label("source_updated"),
            func.max(ListItem.created_at).label("added"),
        )
        .group_by(ListItem.item_guid)
        .subquery()
    )
    return query.join(ranks, ranks.c.item_guid == MediaItem.guid).order_by(
        ranks.c.position.asc().nulls_last(),
        ranks.c.source_updated.desc(),
        ranks.c.added.desc(),
    )


def _user_history(query, filters: MediaFilters):
    is_favorite = filters.get("is_favorite")
    is_played = filters.get("is_played")
    user_guid = filters.get("user_guid")
    if user_guid is not None and is_favorite is not None:
        from streamarr.modules.collections.models.list import List as ListModel
        from streamarr.modules.collections.models.list import ListItem, ListType

        favorite_items = select(ListItem.item_guid).where(
            ListItem.list_guid.in_(
                select(ListModel.guid).where(
                    ListModel.owner_guid == user_guid,
                    ListModel.list_type == ListType.FAVORITES,
                )
            )
        )
        query = query.where(
            MediaItem.guid.in_(favorite_items)
            if is_favorite
            else MediaItem.guid.notin_(favorite_items)
        )

    if user_guid is not None and is_played is not None:
        from streamarr.modules.playback.models.viewing_history import ViewingHistory

        played_items = select(ViewingHistory.media_item_guid).where(
            ViewingHistory.is_current.is_(True),
            ViewingHistory.user_guid == user_guid,
            ViewingHistory.is_completed.is_(True),
        )
        query = query.where(
            MediaItem.guid.in_(played_items)
            if is_played
            else MediaItem.guid.notin_(played_items)
        )

    return query


def _availability(query, availability):
    if not availability:
        return query
    files: ColumnElement[bool] = MediaItem.guid.in_(select(MediaFile.media_item_guid))
    # A local artist or album is playable through its tracks.
    files = or_(
        files,
        MediaItem.media_type.in_((MediaType.ARTISTS, MediaType.ALBUMS))
        & (MediaItem.availability_status == AvailabilityStatus.AVAILABLE),
    )
    releases = MediaItem.guid.in_(select(MediaRelease.media_item_guid))
    if availability == "local":
        return query.where(files)
    if availability == "releases":
        return query.where(~files, releases)
    if availability == "none":
        return query.where(~files, ~releases)
    return query


def media_text_match(
    term: str, *, title_only: bool = False, include_music_children: bool = False
) -> ColumnElement[bool]:
    """The local catalog and provider results must find the same matching titles."""
    text = term if title_only else term.strip()
    matches: list[ColumnElement[bool]] = [
        MediaItem.title.icontains(text, autoescape=True),
        MediaItem.original_title.icontains(text, autoescape=True),
        and_(
            MediaItem.media_type == MediaType.GAMES,
            MediaItem.extra_data["igdb_search_names"]
            .as_string()
            .icontains(text, autoescape=True),
        ),
    ]
    if title_only:
        return or_(*matches)
    matches.append(MediaItem.description.icontains(text, autoescape=True))
    if include_music_children:
        # Track and album credits are stored separately from the title. Keep this
        # predicate in SQL so pagination, access restrictions and facet counts agree.
        words = music_query_words(term)
        if 1 < len(words) <= 12:
            credit = MediaItem.title + " " + func.coalesce(MediaItem.description, "")
            matches.append(
                and_(
                    MediaItem.media_type.in_((MediaType.ALBUMS, MediaType.SONGS)),
                    *(credit.icontains(word, autoescape=True) for word in words),
                )
            )
    return or_(*matches)


def apply_media_filters(query, filters: MediaFilters, *, rank_lists: bool = False):
    """Apply identical predicates regardless of projection or pagination."""
    if unknown := filters.keys() - MediaFilters.__annotations__.keys():
        raise TypeError(f"Unknown media filters: {sorted(unknown)}")
    if (catalog_filter := filters.get("catalog_filter")) is not None:
        query = query.where(catalog_filter)
    term = filters.get("search_term")
    if term is not None and (term or filters.get("title_only")):
        text_match = media_text_match(
            term,
            title_only=filters.get("title_only", False),
            include_music_children=filters.get("include_music_children", False),
        )
        if versions := filters.get("game_matches"):
            text_match = or_(text_match, MediaItem.guid.in_(versions))
        query = query.where(text_match)
    if (parent := filters.get("parent_guid")) is not None:
        query = query.where(MediaItem.parent_guid == parent)
    elif filters.get("top_level_only"):
        root: ColumnElement[bool] = MediaItem.parent_guid.is_(None)
        if filters.get("include_music_children"):
            root = or_(
                root, MediaItem.media_type.in_((MediaType.ALBUMS, MediaType.SONGS))
            )
        query = query.where(root)

    query = _genres(
        query,
        _combined_int_filters(filters.get("genre_id"), filters.get("genre_ids")),
        _clean_lower_values(filters.get("genre_names")),
    )
    query = _genres(
        query,
        _clean_int_values(filters.get("exclude_genre_ids")),
        _clean_lower_values(filters.get("exclude_genre_names")),
        exclude=True,
    )
    query = _platforms(
        query,
        _combined_int_filters(filters.get("platform_id"), filters.get("platform_ids")),
    )
    query = _platforms(
        query, _clean_int_values(filters.get("exclude_platform_ids")), exclude=True
    )
    query = _cast(query, filters.get("person_guid"), filters.get("person_name"))
    query = _cast(
        query,
        filters.get("exclude_person_guid"),
        filters.get("exclude_person_name"),
        exclude=True,
    )
    query = _release_metadata(query, filters)
    query = _containers(query, filters)
    query = _artwork_and_description(query, filters)
    query = _list_items(query, filters, ranked=rank_lists)
    query = _user_history(query, filters)

    return _availability(query, filters.get("availability"))
