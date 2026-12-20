"""Fill missing artwork and certifications during the existing artwork warmup."""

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


def candidates():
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
        select(MediaItem.guid, MediaItem.media_type, MediaExternalId.external_id)
        .join(MediaExternalId, MediaExternalId.media_item_guid == MediaItem.guid)
        .where(
            MediaExternalId.provider == "tmdb",
            MediaItem.media_type.in_((MediaType.MOVIES, MediaType.SHOWS)),
            MediaItem.parent_guid.is_(None),
            or_(
                MediaItem.poster_path.is_(None),
                MediaItem.backdrop_path.is_(None),
                MediaItem.min_age.is_(None),
                MediaItem.extra_data["logo_path"].as_string().is_(None),
            ),
        )
        .order_by(
            MediaItem.guid.in_(featured).desc(),
            MediaItem.created_at.desc(),
            MediaItem.guid,
        )
    )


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
            keys = [f"poster-check:{locale}:{r.guid}:{r.external_id}" for r in chunk]
            checked = await cache.mget(keys)
            for row, name, seen in zip(chunk, keys, checked, strict=True):
                if seen or not str(row.external_id).isdigit():
                    continue
                if not await cache.set(name, "busy", nx=True, ex=3600):
                    continue
                attempted += 1
                values = await provider.poster_metadata(
                    row.external_id, row.media_type == MediaType.SHOWS
                )
                if values:
                    # Re-read after the network request so concurrent user edits win.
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
                        if item and fill_missing(item, values):
                            await db.commit()
                            updated += 1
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
