"""Fill missing artwork, certifications and cast during the existing artwork warmup."""

import asyncio
import logging
import re

from redis.asyncio import Redis
from sqlalchemy import or_, select

from streamarr.core.config import settings
from streamarr.core.database import sessionmanager
from streamarr.integrations.tmdb.provider import TMDB
from streamarr.modules.collections.models.list import List, ListItem, ListType
from streamarr.modules.media.models.media import MediaExternalId, MediaItem, MediaType
from streamarr.modules.media.models.person import MediaCast
from streamarr.modules.media.services.person import PersonService
from streamarr.modules.settings.services.store import get_locale, get_tmdb_api_key
from streamarr.shared.age_rating import parse_min_age

logger = logging.getLogger(__name__)


def fill_missing(item, values):
    extra = dict(item.extra_data or {})
    locked = set(extra.get("locked_fields") or ())
    provenance = dict(extra.get("metadata_provenance") or {})
    changed = []
    for field in ("poster_path", "backdrop_path", "logo_path"):
        path = values.get(field)
        if not isinstance(path, str) or not re.fullmatch(
            r"/[\w-]+\.(?:png|jpg|webp)", path
        ):
            continue
        if field in locked:
            continue
        if field == "logo_path":
            if extra.get(field):
                continue
            extra[field] = path
        elif not getattr(item, field):
            setattr(item, field, path)
        else:
            continue
        changed.append(field)
    if (
        values.get("tmdb_trailers")
        and "trailers" not in locked
        and not extra.get("tmdb_trailers")
    ):
        extra["tmdb_trailers"] = values["tmdb_trailers"]
        changed.append("tmdb_trailers")
    if not locked.intersection({"content_rating", "min_age"}):
        cert = values.get("content_rating")
        if cert and not item.content_rating and item.min_age is None:
            item.content_rating = cert
            changed.append("content_rating")
        if item.content_rating and item.min_age is None:
            age = parse_min_age(item.content_rating)
            if age is not None:
                item.min_age = age
                changed.append("min_age")
    if changed:
        provenance.update(dict.fromkeys(changed, "remote"))
        extra["metadata_provenance"] = provenance
        item.extra_data = extra
    return changed


def candidates(*, cast_only=False):
    needs_cast = (
        ~select(MediaCast.guid)
        .where(MediaCast.media_item_guid == MediaItem.guid)
        .exists()
    )
    needs_artwork = or_(
        MediaItem.poster_path.is_(None),
        MediaItem.backdrop_path.is_(None),
        MediaItem.min_age.is_(None),
        MediaItem.extra_data["logo_path"].as_string().is_(None),
    )
    featured = (
        select(ListItem.item_guid)
        .join(List, List.guid == ListItem.list_guid)
        .where(
            or_(
                List.list_type == ListType.FAVORITES,
                List.update_source.like("rec:for_you:%"),
            )
        )
    )
    return (
        select(
            MediaItem.guid,
            MediaItem.media_type,
            MediaExternalId.external_id,
            needs_cast.label("needs_cast"),
            needs_artwork.label("needs_artwork"),
            MediaItem.extra_data["locked_fields"].label("locked_fields"),
        )
        .join(MediaExternalId, MediaExternalId.media_item_guid == MediaItem.guid)
        .where(
            MediaExternalId.provider == "tmdb",
            MediaItem.media_type.in_((MediaType.MOVIES, MediaType.SHOWS)),
            MediaItem.parent_guid.is_(None),
            needs_cast if cast_only else or_(needs_artwork, needs_cast),
        )
        .order_by(
            MediaItem.guid.in_(featured).desc(),
            MediaItem.created_at.desc(),
            MediaItem.guid,
        )
    )


def _include_cast(row):
    return row.needs_cast and "cast" not in (row.locked_fields or ())


async def fetch_missing(provider: TMDB, row, *, cast_only=False):
    """Use at most one TMDB request per title, with no open DB transaction."""
    show = row.media_type == MediaType.SHOWS
    if row.needs_artwork and not cast_only:
        return await provider.poster_metadata(
            row.external_id, show, include_credits=_include_cast(row)
        )
    if not _include_cast(row):
        return {}
    fetch = provider.get_show_credits if show else provider.get_movie_credits
    credits = await fetch(row.external_id)
    if not credits or str(credits.get("id")) != row.external_id:
        return {}
    return {"credits": credits}


async def store_missing(row, values):
    """Recheck identity and user edits under the row lock after the HTTP call."""
    if not values:
        return False
    async with sessionmanager.session() as db:
        item = await db.scalar(
            select(MediaItem)
            .where(
                MediaItem.guid == row.guid,
                MediaItem.media_type == row.media_type,
                MediaItem.parent_guid.is_(None),
                select(MediaExternalId.guid)
                .where(
                    MediaExternalId.media_item_guid == row.guid,
                    MediaExternalId.provider == "tmdb",
                    MediaExternalId.external_id == row.external_id,
                )
                .exists(),
            )
            .with_for_update()
        )
        if item is None:
            return False
        changed = fill_missing(item, values) if values.keys() - {"credits"} else []
        roles = await PersonService(db).store_cast(item, values.get("credits"))
        if changed or roles:
            await db.commit()
            return True
        return False


async def complete_posters(limit=40):
    """Bound provider traffic. A missing provider image should not starve other titles."""
    if limit <= 0:
        return 0
    async with sessionmanager.session() as db:
        key = await get_tmdb_api_key(db)
        if not key:
            return 0
        locale = await get_locale(db)
        rows = (await db.execute(candidates())).all()
    if not rows:
        return 0
    provider = TMDB(api_key=key, language=locale)
    cache = Redis.from_url(settings.redis_url)
    updated = attempted = 0
    try:
        for start in range(0, len(rows), 256):
            chunk = rows[start : start + 256]
            keys = [
                f"poster-check:{locale}:{r.guid}:{r.external_id}"
                + (":cast" if _include_cast(r) else "")
                for r in chunk
            ]
            checked = await cache.mget(keys)
            for row, name, seen in zip(chunk, keys, checked, strict=True):
                if not row.needs_artwork and not _include_cast(row):
                    continue
                if seen or not str(row.external_id).isdigit():
                    continue
                if not await cache.set(name, "busy", nx=True, ex=3600):
                    continue
                attempted += 1
                try:
                    values = await fetch_missing(provider, row)
                    if await store_missing(row, values):
                        updated += 1
                except Exception:
                    logger.exception("Could not fill missing metadata for %s", row.guid)
                    values = {}
                await cache.set(name, "checked", ex=(30 * 86400 if values else 86400))
                if attempted >= limit:
                    return updated
                await asyncio.sleep(0.3)
    finally:
        await provider.close()
        await cache.aclose()
        if updated:
            from streamarr.infrastructure.cache.control import (
                clear_rendered_layout_cache,
            )

            await clear_rendered_layout_cache("poster_metadata")
        logger.info("Poster metadata checked=%d updated=%d", attempted, updated)
    return updated
