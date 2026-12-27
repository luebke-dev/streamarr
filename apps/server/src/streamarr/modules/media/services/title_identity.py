"""Shared identity matching for scanned titles and remote imports."""

import re
from collections.abc import Sequence

from sqlalchemy import extract, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.modules.media.models.media import MediaExternalId, MediaItem, MediaType

_TRAILING_YEAR_RE = re.compile(r"\s*\((?P<year>(19|20)\d{2})\)\s*$")


def split_title_year(title: str) -> tuple[str, int | None]:
    match = _TRAILING_YEAR_RE.search(title)
    if match and title[: match.start()].strip():
        return title[: match.start()].strip(), int(match["year"])
    return title, None


async def match_catalog_title(
    db: AsyncSession,
    kind: MediaType,
    ids: dict[str, str],
    *,
    titles: Sequence[str | None] = (),
    year: int | None = None,
    with_genres: bool = False,
) -> MediaItem | None:
    """Prefer a unique provider match. Never override conflicting identities."""
    query = (
        select(MediaItem)
        .where(MediaItem.media_type == kind, MediaItem.parent_guid.is_(None))
        .options(selectinload(MediaItem.external_ids))
        .execution_options(populate_existing=True)
    )
    if with_genres:
        query = query.options(selectinload(MediaItem.genres))

    matches: Sequence[MediaItem] = []
    if ids:
        matches = (
            await db.scalars(
                query.join(MediaExternalId)
                .where(
                    tuple_(MediaExternalId.provider, MediaExternalId.external_id).in_(
                        list(ids.items())
                    )
                )
                .distinct()
                .limit(2)
            )
        ).all()

    # Title-only matches would conflate remakes. Accept an exact release
    # year from the provider or a trailing year in the scanned folder name.
    names = {name.strip().lower() for name in titles if name and name.strip()}
    if not matches and kind == MediaType.SHOWS and year and names:
        labels = {f"{name} ({year})" for name in names}
        title = func.lower(MediaItem.title)
        original = func.lower(MediaItem.original_title)
        matches = (
            await db.scalars(
                query.where(
                    or_(
                        (extract("year", MediaItem.release_date) == year)
                        & (title.in_(names | labels) | original.in_(names)),
                        MediaItem.release_date.is_(None) & title.in_(labels),
                    )
                ).limit(2)
            )
        ).all()
    if len(matches) != 1:
        return None
    item = matches[0]
    if any(
        ext.provider in ids and ids[ext.provider] != ext.external_id
        for ext in item.external_ids
    ):
        return None
    return item
