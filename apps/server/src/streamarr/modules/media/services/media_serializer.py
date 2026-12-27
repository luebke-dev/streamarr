"""Serialization helpers for media API responses."""

from __future__ import annotations

import re
from urllib.parse import quote

from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.schemas.media import MediaExternalLinkRead
from streamarr.shared.extra_data import load_extra_data

_PROVIDERS = {
    "imdb": ("IMDb", "https://www.imdb.com/title/{id}/"),
    "tvdb": ("TheTVDB", "https://thetvdb.com/dereferrer/series/{id}"),
    "tmdb_movie": ("TMDB", "https://www.themoviedb.org/movie/{id}"),
    "tmdb_tv": ("TMDB", "https://www.themoviedb.org/tv/{id}"),
    "igdb": ("IGDB", "https://www.igdb.com/games/{id}"),
    "musicbrainz_recording": ("MusicBrainz", "https://musicbrainz.org/recording/{id}"),
    "musicbrainz_artist": ("MusicBrainz", "https://musicbrainz.org/artist/{id}"),
    "musicbrainz_album": ("MusicBrainz", "https://musicbrainz.org/release-group/{id}"),
    "openlibrary": ("Open Library", "https://openlibrary.org/works/{id}"),
    "isbn": ("ISBN", "https://openlibrary.org/isbn/{id}"),
    "isrc": ("ISRC", "https://isrcsearch.ifpi.org/#!/search?isrcCode={id}"),
}
_ALIASES = {
    "imdb_id": "imdb",
    "tmdb_id": "tmdb",
    "tvdb_id": "tvdb",
    "openlibrary_id": "openlibrary",
    "musicbrainz": "musicbrainz_recording",
}


def _provider_key(provider: str) -> str:
    return provider.strip().lower().replace("-", "_")


def _external_link(provider: str, provider_id: str, media_type: MediaType, *, slug: str | None = None) -> MediaExternalLinkRead | None:
    key = _ALIASES.get(provider, provider)
    if key == "tmdb":
        key = "tmdb_tv" if media_type == MediaType.SHOWS else "tmdb_movie"
    if key not in _PROVIDERS:
        return None
    display_name, template = _PROVIDERS[key]
    if key == "openlibrary" and provider_id.startswith("/"):
        url = f"https://openlibrary.org{provider_id}"
    elif key == "igdb" and slug and re.fullmatch(r"[a-z0-9-]+", slug):
        url = template.format(id=slug)
    else:
        url = template.format(id=quote(provider_id, safe=""))
    return MediaExternalLinkRead(
        provider=provider, provider_id=provider_id, display_name=display_name, url=url
    )


def _external_id_entries(media_item: MediaItem) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = [
        (external_id.provider, external_id.external_id)
        for external_id in media_item.external_ids
    ]

    raw_external_ids = load_extra_data(media_item).get("external_ids")
    if isinstance(raw_external_ids, dict):
        for provider, provider_id in raw_external_ids.items():
            if provider_id is not None:
                entries.append((str(provider), str(provider_id)))

    seen = set()
    unique_entries = []
    for provider, provider_id in entries:
        key = (_provider_key(provider), str(provider_id).strip())
        if not key[0] or not key[1] or key in seen:
            continue
        seen.add(key)
        unique_entries.append(key)
    return unique_entries


def external_links_for_media(media_item: MediaItem) -> list[MediaExternalLinkRead]:
    links = []
    data = load_extra_data(media_item)
    slug = data.get("igdb_slug") or data.get("slug")
    for provider, provider_id in _external_id_entries(media_item):
        link = _external_link(provider, provider_id, media_item.media_type, slug=slug if isinstance(slug, str) else None)
        if link:
            links.append(link)
    return links


def _media_file_payload(file) -> dict:
    return {
        "guid": file.guid,
        "media_item_guid": file.media_item_guid,
        "file_path": file.file_path,
        "file_name": file.file_name,
        "file_size": file.file_size,
        "duration": file.duration,
        "width": file.width,
        "height": file.height,
        "codec": file.codec,
        "bitrate": file.bitrate,
        "quality": file.quality,
        "format": file.format,
        "probe_data": file.probe_data,
        "created_at": file.created_at,
        "updated_at": file.updated_at,
        "imported_at": file.imported_at,
    }


def _release_payload(release) -> dict:
    return {
        "guid": release.guid,
        "media_item_guid": release.media_item_guid,
        "indexer_guid": release.indexer_guid,
        "title": release.title,
        "size": release.size,
        "quality": release.quality,
        "score": release.score,
        "release_metadata": release.release_metadata,
        "publish_date": release.publish_date,
        "created_at": release.created_at,
        "links": [
            {
                "guid": link.guid,
                "link": link.link,
                "link_type": link.link_type,
                "created_at": link.created_at,
            }
            for link in release.links
        ],
    }


def _external_id_payload(external_id) -> dict:
    return {
        "guid": external_id.guid,
        "provider": external_id.provider,
        "external_id": external_id.external_id,
        "created_at": external_id.created_at,
    }


def _cast_payload(cast_entry) -> dict:
    return {
        "guid": cast_entry.guid,
        "media_item_guid": cast_entry.media_item_guid,
        "person_guid": cast_entry.person_guid,
        "character": cast_entry.character,
        "department": cast_entry.department,
        "job": cast_entry.job,
        "cast_order": cast_entry.cast_order,
        "created_at": cast_entry.created_at,
        "person": {
            "guid": cast_entry.person.guid,
            "name": cast_entry.person.name,
            "tmdb_id": cast_entry.person.tmdb_id,
            "profile_path": cast_entry.person.profile_path,
            "known_for_department": cast_entry.person.known_for_department,
            "created_at": cast_entry.person.created_at,
            "updated_at": cast_entry.person.updated_at,
        },
    }


def minimal_media_item_detail(media_item: MediaItem) -> dict:
    return media_item_detail_payload(
        media_item,
        load_files=False,
        load_releases=False,
        load_external_ids=True,
    )


def media_item_detail_payload(
    media_item: MediaItem,
    *,
    load_files: bool,
    load_releases: bool,
    load_external_ids: bool,
    show_title: str | None = None,
    show_guid=None,
    season_number: int | None = None,
    episode_number: int | None = None,
    cast_entries=None,
) -> dict:
    """Build the dict consumed by ``MediaItemDetail``."""
    return {
        "guid": media_item.guid,
        "media_type": media_item.media_type,
        "parent_guid": media_item.parent_guid,
        "title": media_item.title,
        "original_title": media_item.original_title,
        "description": media_item.description,
        "tagline": media_item.tagline,
        "release_date": media_item.release_date,
        "poster_path": media_item.poster_path,
        "backdrop_path": media_item.backdrop_path,
        "content_rating": media_item.content_rating,
        "min_age": media_item.min_age,
        "extra_data": media_item.extra_data,
        "sequence_number": media_item.sequence_number,
        "availability_status": media_item.availability_status,
        "created_at": media_item.created_at,
        "updated_at": media_item.updated_at,
        "last_searched_at": media_item.last_searched_at,
        "last_metadata_updated_at": media_item.last_metadata_updated_at,
        "show_title": show_title,
        "show_guid": show_guid,
        "season_number": season_number,
        "episode_number": episode_number,
        "files": [
            _media_file_payload(file)
            for file in (media_item.files if load_files else [])
        ],
        "releases": [
            _release_payload(release)
            for release in (media_item.releases if load_releases else [])
        ],
        "external_ids": [
            _external_id_payload(external_id)
            for external_id in (
                media_item.external_ids if load_external_ids else []
            )
        ],
        "external_links": (
            external_links_for_media(media_item) if load_external_ids else []
        ),
        "cast": [_cast_payload(entry) for entry in (cast_entries or [])],
    }
