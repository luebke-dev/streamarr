"""TMDB film series are ordered metadata, independent of playable recommendations."""

import asyncio
import re
import uuid
from datetime import UTC, date, datetime, time

from sqlalchemy import String, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.integrations.tmdb.provider import TMDB
from streamarr.modules.libraries.services.catalog_availability import (
    browse_sources,
    visible_catalog,
)
from streamarr.modules.media.models.media import MediaExternalId, MediaItem, MediaType
from streamarr.modules.media.schemas.media import (
    MediaItemSummary,
    MovieCollection,
    UnimportedMovie,
)
from streamarr.modules.media.services.media_access import (
    can_discover_media,
    catalog_limit,
    get_visible_media_item,
)
from streamarr.modules.media.services.summaries import media_card_query
from streamarr.modules.metadata.services.metadata_refresh import MetadataService
from streamarr.modules.metadata.services.translation import TranslationService
from streamarr.modules.settings.services.store import get_locale, get_tmdb_api_key
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions
from streamarr.shared.extra_data import load_extra_data


def _id(data) -> int | None:
    key = data.get("id") if isinstance(data, dict) else None
    return key if type(key) is int and key > 0 else None


def _text(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _parts(rows: list) -> dict[int, UnimportedMovie]:
    parts = {}
    for row in rows:
        key = _id(row)
        if not key or row.get("adult") or row.get("media_type", "movie") != "movie":
            continue
        title = _text(row.get("title")) or _text(row.get("original_title"))
        if not title:
            continue
        poster = _text(row.get("poster_path"))
        released = MetadataService.parse_date(row.get("release_date"))
        parts[key] = UnimportedMovie(
            tmdb_id=key,
            title=title,
            poster_path=poster
            if poster and re.fullmatch(r"/[\w-]+\.\w+", poster)
            else None,
            release_date=datetime.combine(released, time.min, tzinfo=UTC)
            if released
            else None,
        )
    return parts


async def _catalog(db: AsyncSession, item: MediaItem, language: str | None):
    """Require the selected movie to be in the provider's list before trusting peers."""
    data = load_extra_data(item)
    membership = data.get("belongs_to_collection")
    if "belongs_to_collection" in data and not _id(membership):
        return {}, {}
    movie_id = await db.scalar(
        select(MediaExternalId.external_id).where(
            MediaExternalId.provider == "tmdb",
            MediaExternalId.media_item_guid == item.guid,
        )
    )
    if not movie_id or not re.fullmatch(r"[1-9][0-9]{0,9}", movie_id):
        return membership or {}, {}
    key = await get_tmdb_api_key(db)
    if not key:
        return membership or {}, {}
    client = TMDB(api_key=key, language=language or await get_locale(db))
    try:
        async with asyncio.timeout(4):
            if not membership:
                membership = await client.get_movie_membership(int(movie_id))
            if collection_id := _id(membership):
                result = await client.get_collection(collection_id)
                parts = _parts(result.get("parts", []))
                if int(movie_id) in parts:
                    return result, parts
    except TimeoutError:
        pass
    finally:
        await client.close()
    return membership or {}, {}


async def get_movie_collection(
    db: AsyncSession, item: MediaItem, user: User, permissions: EffectivePermissions
) -> MovieCollection:
    if item.media_type != MediaType.MOVIES:
        return MovieCollection()
    info, parts = await _catalog(db, item, user.ui_language)
    if not (key := _id(info)):
        return MovieCollection()

    # Resolve before filtering: a hidden local movie must never reappear as
    # an unimported TMDB result. Film and TV identifiers have separate namespaces.
    known = {}
    if parts:
        known = dict(
            (
                await db.execute(
                    select(
                        MediaExternalId.external_id, MediaExternalId.media_item_guid
                    ).where(
                        MediaExternalId.media_type == MediaType.MOVIES,
                        MediaExternalId.provider == "tmdb",
                        MediaExternalId.external_id.in_([str(i) for i in parts]),
                    )
                )
            )
            .tuples()
            .all()
        )
    membership = MediaItem.extra_data["belongs_to_collection"]["id"].as_string()
    query = media_card_query().where(
        MediaItem.media_type == MediaType.MOVIES,
        MediaItem.parent_guid.is_(None),
        await visible_catalog(db, user, permissions),
        or_(cast(membership, String) == str(key), MediaItem.guid.in_(known.values())),
    )
    cards = [dict(row) for row in (await db.execute(query)).mappings()]
    sources = await browse_sources(db, catalog_limit(user, permissions), "MOVIES")
    await sources.label_cards(db, cards, include_unavailable=True)
    local = [MediaItemSummary.model_validate(card) for card in cards]
    await TranslationService(db).apply_translations(local, user.ui_language)
    by_guid = {part.guid: part for part in local}
    for external_id, guid in known.items():
        remote = parts.pop(int(external_id))
        if match := by_guid.get(guid):
            match.release_date = match.release_date or remote.release_date
            match.poster_path = match.poster_path or remote.poster_path
    result = MovieCollection(name=_text(info.get("name")), parts=[*local])
    if parts and can_discover_media(
        user, permissions, MediaItem(media_type=MediaType.MOVIES)
    ):
        result.parts.extend(parts.values())
    result.parts.sort(
        key=lambda part: (
            part.release_date.date() if part.release_date else date.max,
            part.title.casefold(),
        )
    )
    return result


async def resolve_movie_part(
    db: AsyncSession,
    item: MediaItem,
    user: User,
    permissions: EffectivePermissions,
    tmdb_id: int,
) -> uuid.UUID | None:
    """Only explicit clicks on verified parts can trigger the existing catalog import."""
    from streamarr.modules.search.services.search import SearchService

    if item.media_type != MediaType.MOVIES or not can_discover_media(
        user, permissions, MediaItem(media_type=MediaType.MOVIES)
    ):
        return None
    _, parts = await _catalog(db, item, user.ui_language)
    if tmdb_id not in parts:
        return None
    search = SearchService(db)
    try:
        entry = await search.get_or_import_item(
            tmdb_id=tmdb_id, media_type_str="MOVIES"
        )
    finally:
        await search.close()
    if not entry:
        return None
    movie = await get_visible_media_item(
        db, uuid.UUID(entry["guid"]), user, permissions, metadata=True
    )
    return movie.guid
