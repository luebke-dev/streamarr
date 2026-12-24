"""Monitoring reads (Subsystem 2).

A media item is *monitored* when it (or a favorited ancestor) should be
auto-acquired and kept. The flag lives on ``MediaItem.monitored`` /
``monitored_source`` (written by the favorites backfill / reconcile worker).
The read paths are shared by monitoring, acquisition and upgrade scans.
Only the explicit reconciliation job enqueues work.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.queries import ACTIVE_DOWNLOAD
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
)
from streamarr.modules.settings.services.store import SettingsService


@dataclass(frozen=True)
class MonitoredStatus:
    guid: uuid.UUID
    monitored: bool
    source: str | None
    reconciled_at: datetime | None


class MonitoringService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def is_item_favorite_monitored(
        self, item: MediaItem | uuid.UUID | str
    ) -> MonitoredStatus | None:
        """Return the monitored status, or ``None`` if not monitored.

        Accepts a loaded ``MediaItem`` (no extra query) or a guid.
        """
        if isinstance(item, MediaItem):
            mi = item
        else:
            guid = item if isinstance(item, uuid.UUID) else uuid.UUID(str(item))
            mi = await self.db.get(MediaItem, guid)
        if mi is None or not getattr(mi, "monitored", False):
            return None
        return MonitoredStatus(
            guid=mi.guid,
            monitored=True,
            source=getattr(mi, "monitored_source", None),
            reconciled_at=getattr(mi, "monitored_reconciled_at", None),
        )

    @staticmethod
    def _is_leaf_clause():
        """A leaf = no MediaItem has this row as its parent."""
        child = aliased(MediaItem)
        return ~exists().where(child.parent_guid == MediaItem.guid)

    # Hierarchy containers that can never be acquired on their own. A season
    # whose episodes were never imported has no children, so the "no children"
    # leaf test alone would hand it to the search - which then finds nothing and
    # burns a backfill slot.
    _CONTAINER_TYPES = ("SHOWS", "SEASONS")

    async def iter_monitored_leaves(
        self,
        media_type: Any = None,
        *,
        batch_size: int = 500,
        order_by_oldest_searched: bool = False,
        limit: int | None = None,
    ) -> AsyncIterator[MediaItem]:
        """Yield monitored *leaf* items (episodes/movies/songs/...).

        Keyset-paginated by guid (or a bounded single page when
        ``order_by_oldest_searched`` is set, used by the upgrade scan for
        fairness)."""
        base = select(MediaItem).where(
            MediaItem.monitored.is_(True), self._is_leaf_clause()
        )
        if media_type is not None:
            base = base.where(MediaItem.media_type == media_type)

        if order_by_oldest_searched:
            q = base.order_by(
                MediaItem.last_searched_at.is_(None).desc(),
                MediaItem.last_searched_at.asc(),
                MediaItem.guid,
            )
            if limit is not None:
                q = q.limit(limit)
            res = await self.db.execute(q)
            for mi in res.scalars().all():
                yield mi
            return

        async for item in self._leaf_pages(base, batch_size, limit):
            yield item

    async def _leaf_pages(self, base, batch_size: int, remaining: int | None):
        if batch_size <= 0:
            return
        last = None
        while remaining is None or remaining > 0:
            size = batch_size if remaining is None else min(batch_size, remaining)
            q = base.order_by(MediaItem.guid).limit(size)
            if last is not None:
                q = q.where(MediaItem.guid > last)
            rows = (await self.db.scalars(q)).all()
            for item in rows:
                yield item
            if len(rows) < size:
                return
            last = rows[-1].guid
            if remaining is not None:
                remaining -= len(rows)

    @staticmethod
    def favorite_roots_query():
        return select(MediaItem).where(
            MediaItem.monitored.is_(True),
            MediaItem.monitored_source == "favorite",
            MediaItem.parent_guid.is_(None),
        )

    async def iter_monitored_roots(self) -> AsyncIterator[MediaItem]:
        """Favorite-monitored top-level items."""
        q = (
            self.favorite_roots_query()
            .order_by(
                MediaItem.monitored_reconciled_at.is_(None).desc(),
                MediaItem.monitored_reconciled_at.asc(),
            )
        )
        res = await self.db.execute(q)
        for mi in res.scalars().all():
            yield mi

    async def monitored_page(self, offset: int, *, missing: bool) -> list[MediaItem]:
        if missing:
            query = self._missing_query()
        else:
            # Load upgrade inputs in batches for this page only.
            query = (
                select(MediaItem)
                .where(
                    MediaItem.monitored.is_(True),
                    self._is_leaf_clause(),
                    exists().where(MediaFile.media_item_guid == MediaItem.guid),
                    exists().where(MediaRelease.media_item_guid == MediaItem.guid),
                )
                .options(
                    selectinload(MediaItem.files),
                    selectinload(MediaItem.releases).selectinload(MediaRelease.links),
                )
                .order_by(MediaItem.guid)
            )
        return list(await self.db.scalars(query.offset(offset).limit(100)))

    def missing_leaf_query(self):
        active_dl = (
            select(MediaRelease.media_item_guid)
            .join(
                MediaReleaseLink,
                MediaReleaseLink.media_release_guid == MediaRelease.guid,
            )
            .join(
                Download,
                Download.media_release_link_guid == MediaReleaseLink.guid,
            )
            .where(MediaRelease.media_item_guid == MediaItem.guid)
            .where(ACTIVE_DOWNLOAD)
        )
        return (
            select(MediaItem)
            .where(
                self._is_leaf_clause(),
                MediaItem.media_type.notin_(self._CONTAINER_TYPES),
                ~exists().where(
                    MediaFile.media_item_guid == MediaItem.guid
                ),
                ~active_dl.exists(),
            )
        )

    def _missing_query(self):
        return (
            self.missing_leaf_query()
            .where(MediaItem.monitored.is_(True))
            .order_by(
                MediaItem.last_searched_at.is_(None).desc(),
                MediaItem.last_searched_at.asc(),
                MediaItem.guid,
            )
        )

    async def missing_guids(self, *, limit: int, source: str) -> list[str]:
        query = (
            self._missing_query()
            .with_only_columns(MediaItem.guid)
            .where(MediaItem.monitored_source == source)
            .limit(limit)
        )
        return [str(guid) for guid in await self.db.scalars(query)]

    async def iter_missing_monitored_leaves(
        self, *, limit: int | None = None, monitored_source: str | None = None
    ) -> AsyncIterator[MediaItem]:
        """Monitored leaves with NO file AND no active download — the
        re-acquisition queue (lost / never-downloaded items).

        ``monitored_source`` scopes the queue to one source. The favourites
        sweep passes ``"favorite"``: without it a library imported from
        Sonarr/Radarr (monitored, but never grabbed by Streamarr) is re-acquired
        wholesale, which turns one sweep into a multi-terabyte download queue.
        """
        q = self._missing_query()
        if monitored_source is not None:
            q = q.where(MediaItem.monitored_source == monitored_source)
        if limit is not None:
            q = q.limit(limit)
        res = await self.db.execute(q)
        for mi in res.scalars().all():
            yield mi


_BATCH = 25
_BATCH_SLEEP = 2.0


async def favorite_missing_leaves(db: AsyncSession, leaf_guids: list) -> list:
    """Leaves with no MediaFile AND no active download (bulk)."""
    if not leaf_guids:
        return []
    query = MonitoringService(db).missing_leaf_query().with_only_columns(MediaItem.guid)
    eligible = set(await db.scalars(query.where(MediaItem.guid.in_(leaf_guids), *favorite_writable())))
    return [guid for guid in leaf_guids if guid in eligible]


def favorite_writable():
    return (
        MediaItem.monitored_source.is_distinct_from("manual"),
        MediaItem.monitored_source.is_distinct_from("managed"),
    )


async def enqueue_backfill(leaf_guids: list, user_guid: str | None) -> int:
    """Enqueue force-search + backfill-download for each missing leaf,
    rate-limited so a 10-season show doesn't flood the indexers."""
    from streamarr.modules.acquisition.tasks import (
        auto_download_media_item,
        search_media_item_releases,
    )

    n = 0
    for i in range(0, len(leaf_guids), _BATCH):
        batch = leaf_guids[i : i + _BATCH]
        for guid in batch:
            await search_media_item_releases.kiq(
                str(guid), user_guid, force=True
            )
            await auto_download_media_item.kiq(
                str(guid), None, user_guid, backfill=True
            )
            n += 1
        if i + _BATCH < len(leaf_guids):
            await asyncio.sleep(_BATCH_SLEEP)
    return n


async def favorite_autodownload_enabled(db: AsyncSession) -> bool:
    """Master switch. Monitoring/retention always applies, but the actual
    search + download fan-out only runs once an operator opts in (safe
    rollout: default OFF)."""
    try:
        return bool(
            await SettingsService(db).get(
                "automation.favorites_autodownload_enabled", False
            )
        )
    except Exception:
        return False


def selected(mode, number, episode, seasons, existing, released, today, specials):
    if number == 0 and not specials:
        return False
    if mode == "all":
        return True
    if mode == "future":
        return bool(released and released >= today)
    if mode == "missing":
        return not existing
    if mode == "existing":
        return existing
    if mode == "first":
        return bool(seasons and number == min(seasons))
    if mode == "last":
        return bool(seasons and number == max(seasons))
    if mode == "pilot":
        return number == 1 and episode == 1
    return False


async def configure_monitor(db, root, options):
    mode = options["mode"]
    root.extra_data = {**(root.extra_data or {}), "monitoring": options}
    root.monitored = mode != "none"
    if not root.monitored:
        root.deferred_until = None
    root.monitored_source = "managed"
    if root.media_type.value != "SHOWS":
        return int(root.monitored)
    seasons = (
        await db.scalars(select(MediaItem).filter_by(parent_guid=root.guid))
    ).all()
    by_id = {s.guid: s.sequence_number for s in seasons}
    numbers = {n for n in by_id.values() if n}
    episodes = (
        await db.scalars(
            select(MediaItem).where(MediaItem.parent_guid.in_(by_id.keys()))
        )
    ).all()
    files = set(
        await db.scalars(
            select(MediaFile.media_item_guid).where(
                MediaFile.media_item_guid.in_([e.guid for e in episodes])
            )
        )
    )
    enabled = set()
    count = 0
    for e in episodes:
        e.monitored = selected(
            mode,
            by_id[e.parent_guid],
            e.sequence_number,
            numbers,
            e.guid in files,
            e.release_date.date() if e.release_date else None,
            datetime.fromisoformat(options["since"]).date(),
            options["specials"],
        )
        e.monitored_source = "managed"
        if not e.monitored:
            e.deferred_until = None
        if e.monitored:
            enabled.add(e.parent_guid)
            count += 1
    for s in seasons:
        s.monitored = s.guid in enabled
        s.monitored_source = "managed"
    return count


async def refresh_manual(db):
    from datetime import UTC

    roots = (
        await db.scalars(
            select(MediaItem).where(
                MediaItem.parent_guid.is_(None),
                MediaItem.monitored_source == "managed",
                MediaItem.monitored.is_(True),
                MediaItem.media_type == "SHOWS",
            )
        )
    ).all()
    for root in roots:
        options = (root.extra_data or {}).get("monitoring")
        if options:
            await configure_monitor(db, root, options)
    await db.commit()
    missing = []
    async for item in MonitoringService(db).iter_missing_monitored_leaves(
        monitored_source="managed"
    ):
        if item.deferred_until or (
            item.release_date and item.release_date.date() > datetime.now(UTC).date()
        ):
            continue
        missing.append(item.guid)
        if len(missing) >= 25:
            break
    return await enqueue_backfill(missing, None)
