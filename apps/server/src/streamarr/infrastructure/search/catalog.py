"""Searchable fields shared by single writes, scans and complete index builds."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import joinedload, load_only, selectinload

from streamarr.modules.libraries.types.categories import (
    MEDIA_TYPE_TO_LIBRARY,
    category_for,
)
from streamarr.modules.media.models.media import (
    INDEXED_MEDIA_TYPES,
    MediaItem,
    MediaType,
)
from streamarr.modules.search.schemas.search import SearchRequest, SearchType
from streamarr.shared.extra_data import load_extra_data

INDEX_BATCH_SIZE = 500

# Index only the fields needed to find a candidate. The API reads its current
# card and permissions from SQL. In particular, never copy file paths, game
# profiles, arbitrary provider payloads or account data into the search index.
CATALOG_MAPPING = {
    "settings": {"index.auto_expand_replicas": "0-1"},
    "mappings": {
        "dynamic": "strict",
        "properties": {
            "id": {"type": "keyword"},
            "type": {"type": "keyword"},
            "media_type": {"type": "keyword"},
            "group_id": {"type": "keyword"},
            "title": {
                "type": "text",
                "fields": {"keyword": {"type": "keyword", "ignore_above": 1024}},
            },
            "original_title": {"type": "text"},
            "description": {"type": "text"},
            "tagline": {"type": "text"},
            "context": {"type": "text"},
            "genres": {"type": "keyword"},
            "release_date": {"type": "date"},
            "created_at": {"type": "date"},
            "updated_at": {"type": "date"},
        },
    },
}

# Fetch ancestry with the page, without loading every sibling or the large
# metadata blobs. A series episode or an album track needs at most two hops.
_PARENT_COLUMNS = (
    MediaItem.guid,
    MediaItem.title,
    MediaItem.media_type,
    MediaItem.parent_guid,
    MediaItem.sequence_number,
)
INDEX_LOAD_OPTIONS = (
    load_only(
        MediaItem.guid,
        MediaItem.media_type,
        MediaItem.title,
        MediaItem.original_title,
        MediaItem.description,
        MediaItem.tagline,
        MediaItem.release_date,
        MediaItem.created_at,
        MediaItem.updated_at,
        MediaItem.parent_guid,
        MediaItem.sequence_number,
    ),
    selectinload(MediaItem.genres),
    joinedload(MediaItem.parent)
    .load_only(*_PARENT_COLUMNS)
    .joinedload(MediaItem.parent)
    .load_only(*_PARENT_COLUMNS),
)


def _group(item: MediaItem, parent: MediaItem | None) -> str:
    if parent is not None:
        if item.media_type in {MediaType.EPISODES, MediaType.SEASONS, MediaType.SHOWS}:
            # Some old seasons and episodes were stored with the series type.
            return str(parent.parent_guid or parent.guid)
        if item.media_type in {
            MediaType.AUDIOBOOK_CHAPTERS,
            MediaType.SONGS,
            MediaType.GAMES,
        }:
            return str(parent.guid)
    return str(item.guid)


def catalog_document(item: MediaItem) -> dict[str, Any]:
    """Build the same document for creation, incremental updates and bulk reindex."""
    if item.media_type not in INDEXED_MEDIA_TYPES:
        raise ValueError(f"Unsupported catalog type: {item.media_type}")
    kind = MediaType(item.media_type)
    parent = item.parent if item.parent_guid else None
    ancestors = [parent, parent.parent if parent and parent.parent_guid else None]
    context = [ancestor.title for ancestor in ancestors if ancestor]
    if kind == MediaType.GAMES:
        names = load_extra_data(item).get("igdb_search_names")
        if isinstance(names, str):
            context.extend(names.splitlines())
    if (
        kind == MediaType.EPISODES
        and parent
        and parent.sequence_number is not None
        and item.sequence_number is not None
    ):
        context.append(f"S{parent.sequence_number:02}E{item.sequence_number:02}")
    return {
        "id": str(item.guid),
        "group_id": _group(item, parent),
        "type": (category_for(kind) or kind.value).lower(),
        "media_type": kind.value,
        "title": item.title,
        "original_title": item.original_title,
        "description": item.description,
        "tagline": item.tagline,
        "context": context,
        "genres": [genre.name for genre in item.genres],
        "release_date": item.release_date.isoformat() if item.release_date else None,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


def category_kinds(scope: SearchType) -> tuple[MediaType, ...]:
    """The search tabs and partial rebuilds use exactly the same catalog scopes."""
    if scope == SearchType.ALL:
        return INDEXED_MEDIA_TYPES
    return tuple(
        kind
        for kind in INDEXED_MEDIA_TYPES
        if category_for(kind) == scope.value.upper()
    )


def catalog_kinds(
    request: SearchRequest, allowed_libraries: list[str] | None = None
) -> tuple[MediaType, ...]:
    """Intersect tab, subtype and library access before paging and again in SQL."""
    media = (request.media_type or "").strip().upper()
    return tuple(
        kind
        for kind in category_kinds(request.search_type)
        if (not media or media in {kind.value, category_for(kind)})
        and (
            allowed_libraries is None
            or MEDIA_TYPE_TO_LIBRARY[kind.value] in allowed_libraries
        )
    )
