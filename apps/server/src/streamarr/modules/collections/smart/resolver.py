"""Resolve external refs to local MediaItem rows.

Lookup order for each ``ExternalRef``:

1. ``provider == "local"`` — ``external_id`` is already a ``MediaItem.guid``.
2. Direct ``MediaExternalId`` match on ``(provider, external_id)``.
3. Optional title+year fallback (when both are present on the ref).

Refs are looked up in batches grouped by provider to keep round-trips low.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import batched

from sqlalchemy import extract, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.modules.media.models.media import MediaExternalId, MediaItem
from streamarr.modules.metadata.providers.list_sources import (
    ExternalRef,
    ListSourceMediaType,
)

_BATCH_SIZE = 400  # Two bind parameters per key, including on SQLite.
_ITEM_OPTIONS = (selectinload(MediaItem.genres), selectinload(MediaItem.files))

_MEDIA_TYPE_TOKENS = {
    ListSourceMediaType.MOVIE: "MOVIES",
    ListSourceMediaType.SHOW: "SHOWS",
}


@dataclass(slots=True)
class ResolveResult:
    """Output of one resolve pass."""

    resolved: list[tuple[ExternalRef, MediaItem]] = field(default_factory=list)
    unresolved: list[ExternalRef] = field(default_factory=list)
    _seen: set[uuid.UUID] = field(
        default_factory=set, init=False, repr=False, compare=False
    )

    def add_match(self, ref: ExternalRef, item: MediaItem | None) -> bool:
        if item is None or item.guid in self._seen:
            return False
        self._seen.add(item.guid)
        self.resolved.append((ref, item))
        return True


class RefResolver:
    """Look up MediaItem rows for external refs."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        enable_title_year_fallback: bool = True,
    ) -> None:
        self.db = db
        self.enable_title_year_fallback = enable_title_year_fallback

    async def resolve(
        self,
        refs: list[ExternalRef],
        *,
        media_type: ListSourceMediaType,
    ) -> ResolveResult:
        if not refs:
            return ResolveResult()

        token = _MEDIA_TYPE_TOKENS[media_type]
        result = ResolveResult()

        local: dict[uuid.UUID, ExternalRef] = {}
        by_provider: dict[str, list[ExternalRef]] = defaultdict(list)
        for ref in refs:
            if ref.provider != "local":
                by_provider[ref.provider].append(ref)
                continue
            try:
                local[uuid.UUID(ref.external_id)] = ref
            except (ValueError, AttributeError):
                result.unresolved.append(ref)

        await self._resolve_local(local, token, result)
        pending = []
        for provider, group in by_provider.items():
            items = await self._provider_items(provider, group, token)
            for ref in group:
                if not result.add_match(ref, items.get(ref.external_id)):
                    pending.append(ref)

        if self.enable_title_year_fallback:
            await self._resolve_titles(pending, token, result)
        else:
            result.unresolved.extend(pending)
        return result

    async def _resolve_local(
        self, local: dict[uuid.UUID, ExternalRef], token: str, result: ResolveResult
    ) -> None:
        for guids in batched(local, _BATCH_SIZE, strict=False):
            stmt = (
                select(MediaItem)
                .options(*_ITEM_OPTIONS)
                .where(MediaItem.guid.in_(guids), MediaItem.media_type == token)
            )
            found = {
                item.guid: item for item in (await self.db.execute(stmt)).scalars()
            }
            for guid in guids:
                if not result.add_match(local[guid], found.get(guid)):
                    result.unresolved.append(local[guid])

    async def _provider_items(
        self, provider: str, refs: list[ExternalRef], token: str
    ) -> dict[str, MediaItem]:
        items = {}
        ids = dict.fromkeys(ref.external_id for ref in refs)
        for batch in batched(ids, _BATCH_SIZE, strict=False):
            stmt = (
                select(MediaExternalId.external_id, MediaItem)
                .join(MediaItem, MediaItem.guid == MediaExternalId.media_item_guid)
                .options(*_ITEM_OPTIONS)
                .where(
                    MediaExternalId.provider == provider,
                    MediaExternalId.external_id.in_(batch),
                    MediaItem.media_type == token,
                )
            )
            for external_id, item in await self.db.execute(stmt):
                items.setdefault(external_id, item)
        return items

    async def _resolve_titles(
        self, refs: list[ExternalRef], token: str, result: ResolveResult
    ) -> None:
        keys = [
            (ref.title.lower(), int(ref.year))
            if ref.title and ref.year is not None
            else None
            for ref in refs
        ]
        matches = {}
        title = func.lower(MediaItem.title)
        year = extract("year", MediaItem.release_date)
        unique = dict.fromkeys(key for key in keys if key is not None)
        for batch in batched(unique, _BATCH_SIZE, strict=False):
            stmt = (
                select(title, year, MediaItem)
                .options(*_ITEM_OPTIONS)
                .where(MediaItem.media_type == token, tuple_(title, year).in_(batch))
            )
            for name, released, item in await self.db.execute(stmt):
                key = (name, released)
                # Multiple matches remain ambiguous even if one item is already in the list.
                matches[key] = None if key in matches else item

        for ref, key in zip(refs, keys, strict=True):
            if not result.add_match(ref, matches.get(key)):
                result.unresolved.append(ref)
