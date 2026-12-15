"""Monitoring reads (Subsystem 2).

A media item is *monitored* when it (or a favorited ancestor) should be
auto-acquired and kept. The flag lives on ``MediaItem.monitored`` /
``monitored_source`` (written by the favorites backfill / reconcile worker).
The read paths are shared by monitoring, acquisition and upgrade scans.
Only the explicit reconciliation job enqueues work.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from streamarr.models.downloads import Download, DownloadStatus
from streamarr.models.media import MediaFile, MediaItem, MediaRelease, MediaReleaseLink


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

        last: uuid.UUID | None = None
        yielded = 0
        while True:
            q = base.order_by(MediaItem.guid).limit(batch_size)
            if last is not None:
                q = q.where(MediaItem.guid > last)
            rows = (await self.db.execute(q)).scalars().all()
            if not rows:
                return
            for mi in rows:
                yield mi
                yielded += 1
                if limit is not None and yielded >= limit:
                    return
            last = rows[-1].guid
            if len(rows) < batch_size:
                return

    async def iter_monitored_roots(self) -> AsyncIterator[MediaItem]:
        """Favorite-monitored top-level items (for the reconcile sweep)."""
        q = (
            select(MediaItem)
            .where(
                MediaItem.monitored.is_(True),
                MediaItem.monitored_source == "favorite",
                MediaItem.parent_guid.is_(None),
            )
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

    def _missing_query(self):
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
            .where(Download.status.notin_(DownloadStatus.ACTIVE_EXCLUSIONS))
        )
        return (
            select(MediaItem)
            .where(
                MediaItem.monitored.is_(True),
                self._is_leaf_clause(),
                MediaItem.media_type.notin_(self._CONTAINER_TYPES),
                ~exists().where(
                    MediaFile.media_item_guid == MediaItem.guid
                ),
                MediaItem.guid.notin_(active_dl),
            )
            .order_by(
                MediaItem.last_searched_at.is_(None).desc(),
                MediaItem.last_searched_at.asc(),
                MediaItem.guid,
            )
        )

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

    from streamarr.workers.favorites_monitor_worker import _fan_out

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
    return await _fan_out(missing, None)
