"""Treat RSS as a search signal. Only monitored favorites can trigger transfers."""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import redis.asyncio as redis_async
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from streamarr.core.config import settings
from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.infrastructure.observability.monitoring import MonitoringService
from streamarr.modules.acquisition.models.media_watch import MediaRequest
from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.indexers.models.indexer import Indexer
from streamarr.modules.indexers.services.indexer import IndexerService
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)


@dataclass
class RssSyncResult:
    indexers_polled: int = 0
    feed_items: int = 0
    unseen: int = 0
    matched_roots: int = 0
    triggered: int = 0
    watch_searches: int = 0
    skipped_disabled: bool = False
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "indexers_polled": self.indexers_polled,
            "feed_items": self.feed_items,
            "unseen": self.unseen,
            "matched_roots": self.matched_roots,
            "triggered": self.triggered,
            "watch_searches": self.watch_searches,
            "skipped_disabled": self.skipped_disabled,
            "errors": self.errors,
        }


class RssSyncService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _redis(self) -> redis_async.Redis | None:
        try:
            return redis_async.from_url(
                settings.redis_url, encoding="utf-8", decode_responses=True
            )
        except Exception as exc:  # pragma: no cover
            logger.warning("rss-sync redis unavailable: %s", exc)
            return None

    @staticmethod
    def _seen_key(indexer_id: str, guid: str) -> str:
        h = hashlib.sha1(f"{indexer_id}|{guid}".encode()).hexdigest()
        return f"rss:seen:{h}"

    async def run_once(self) -> RssSyncResult:
        res = RssSyncResult()
        sset = SettingsService(self.db)

        if not await sset.get("automation.rss_sync_enabled", False):
            res.skipped_disabled = True
            return res

        min_interval = int(
            await sset.get("automation.rss_min_interval_minutes", 15) or 15
        )
        seen_ttl = int(
            await sset.get("automation.rss_seen_ttl_seconds", 1209600) or 1209600
        )
        feed_limit = int(await sset.get("automation.rss_feed_limit", 100) or 100)
        max_grabs = int(await sset.get("automation.rss_max_grabs_per_tick", 3) or 3)
        favorites_enabled = bool(
            await sset.get("automation.favorites_autodownload_enabled", False)
            or await sset.get("automation.upgrades_enabled", False)
        )

        indexer_service = IndexerService(self.db)
        all_rss = await indexer_service.get_rss_indexers()
        now = datetime.now(UTC)

        def _due(ix: Indexer) -> bool:
            last = ix.last_rss_sync_at
            if last is None:
                return True
            if last.tzinfo is None:
                last = last.replace(tzinfo=UTC)
            return now - last >= timedelta(minutes=min_interval)

        due = [ix for ix in all_rss if _due(ix)]
        if not due:
            return res
        res.indexers_polled = len(due)

        try:
            feed = await indexer_service.fetch_recent_releases(
                due, per_indexer_limit=feed_limit
            )
        except Exception as exc:
            res.errors.append(str(exc))
            feed = []
        res.feed_items = len(feed)

        # Stamp last_rss_sync_at for the polled indexers regardless of outcome.
        await self.db.execute(
            update(Indexer)
            .where(Indexer.guid.in_([ix.guid for ix in due]))
            .values(last_rss_sync_at=now)
        )
        await self.db.commit()

        if not feed:
            return res

        await self._process_feed(
            feed, seen_ttl, res, max_grabs if favorites_enabled else 0
        )
        return res

    async def _process_feed(self, feed, seen_ttl, res, favorite_limit):
        # Resolve all owners of a normalized title. Different editions of a
        # film can share a name and a wish can overlap a monitored favorite.
        titles: dict[str, set[str]] = {}
        favorites: set[str] = set()
        if favorite_limit:
            async for root in MonitoringService(self.db).iter_monitored_roots():
                norm = ReleaseParser.normalize_title(root.title or "")
                if len(norm) >= 2:
                    titles.setdefault(norm, set()).add(str(root.guid))
                    favorites.add(str(root.guid))
        watches = await self._watch_targets(titles)
        if not titles:
            return
        matched = await self._match_feed(feed, titles, seen_ttl, res)
        res.matched_roots = len(matched)
        if matched:
            await self._enqueue_matches(
                matched, favorites, watches, favorite_limit, res
            )

    async def _watch_targets(self, titles):
        # Resolve episode → season → show in one query. For music an artist
        # or album announcement is a hint to search only the requested track.
        parent = aliased(MediaItem)
        root = aliased(MediaItem)
        rows = await self.db.execute(
            select(
                MediaItem.guid,
                MediaItem.media_type,
                MediaItem.title,
                parent.guid,
                parent.title,
                root.guid,
                root.title,
            )
            .join(MediaRequest, MediaRequest.media_item_guid == MediaItem.guid)
            .outerjoin(parent, parent.guid == MediaItem.parent_guid)
            .outerjoin(root, root.guid == parent.parent_guid)
            .where(MediaRequest.status == "watching")
            .distinct()
        )
        watched = set()
        for guid, kind, title, pid, ptitle, rid, rtitle in rows:
            watched.add(guid)
            series = kind in (MediaType.EPISODES, MediaType.SEASONS, MediaType.SHOWS)
            target = (rid or pid or guid) if series else guid
            names = (rtitle or ptitle or title,) if series else (title, ptitle, rtitle)
            for name in names:
                if name and len(norm := ReleaseParser.normalize_title(name)) >= 2:
                    titles.setdefault(norm, set()).add(str(target))
        return watched

    async def _claim(self, rds, item, seen_ttl):
        guid = str(item.get("guid") or item.get("title") or "").strip()
        if not guid:
            return False
        if rds is None:
            return True
        key = self._seen_key(str(item.get("indexer_id") or ""), guid)
        try:
            return await rds.set(key, "1", ex=seen_ttl, nx=True)
        except Exception as exc:
            logger.warning("RSS deduplication unavailable: %s", exc)
            return True

    @staticmethod
    def _match_title[T](title: str, roots: dict[str, T]) -> T | None:
        # Prefer the most specific monitored title on a whole-word boundary.
        normalized = ReleaseParser.normalize_title(title)
        while normalized:
            if normalized in roots:
                return roots[normalized]
            normalized = normalized.rpartition(" ")[0]
        return None

    async def _match_feed(self, feed, roots, seen_ttl, res):
        rds = await self._redis()
        matched: dict[str, list[str]] = {}
        try:
            for item in feed:
                if not await self._claim(rds, item, seen_ttl):
                    continue
                res.unseen += 1
                title = str(item.get("title") or "")
                for guid in self._match_title(title, roots) or ():
                    matched.setdefault(guid, []).append(title)
        finally:
            if rds is not None:
                try:
                    await rds.aclose()
                except Exception as exc:
                    logger.debug("RSS Redis close failed: %s", exc)
        return matched

    async def _enqueue_matches(self, matched, favorites, watches, limit, res):

        jobs: dict[uuid.UUID, str | None] = {}
        for guid, titles in matched.items():
            favorite = guid in favorites and res.triggered < limit
            leaves = await self._resolve_announced_leaves(
                {guid: titles}, include_existing=favorite
            )
            for leaf in leaves:
                if favorite and res.triggered < limit:
                    if jobs.get(leaf) is None:
                        jobs[leaf] = guid
                        res.triggered += 1
                elif watches:
                    if (
                        leaf in watches
                        or uuid.UUID(guid) in watches
                        or await self.db.scalar(
                            select(MediaItem.parent_guid).filter_by(guid=leaf)
                        )
                        in watches
                    ):
                        jobs.setdefault(leaf, None)
        for leaf, source in jobs.items():
            try:
                await worker_task("process_rss_release").kiq(str(leaf), source)
                if not source:
                    res.watch_searches += 1
            except Exception:
                res.errors.append(f"Could not enqueue release search for {leaf}")

    async def _resolve_announced_leaves(
        self, matched: dict[str, list[str]], *, include_existing: bool = False
    ) -> list[Any]:
        """Map matched feed titles to the concrete item they announce.

        A series release carries SxxEyy, so the announced episode can be looked
        up under the matched show. Movies are their own leaf. Anything that
        cannot be resolved is skipped on purpose: fanning out to the whole show
        because of a single feed item would queue every missing episode at once.
        """
        leaves: list[Any] = []
        seen: set[str] = set()

        async def _has_file(guid: Any) -> bool:
            return bool(
                await self.db.scalar(
                    select(MediaFile.guid)
                    .where(MediaFile.media_item_guid == guid)
                    .limit(1)
                )
            )

        for root_guid, titles in matched.items():
            try:
                root_uuid = uuid.UUID(str(root_guid))
            except (ValueError, TypeError):
                logger.warning("RSS: ignoring malformed root guid %r", root_guid)
                continue
            root = await self.db.get(MediaItem, root_uuid)
            if root is None:
                continue

            if root.media_type not in (MediaType.SHOWS, MediaType.SEASONS):
                if include_existing or not await _has_file(root.guid):
                    leaves.append(root.guid)
                continue

            root_norm = ReleaseParser.normalize_title(root.title or "")
            for title in titles:
                parsed = ReleaseParser.parse_show_release(title)
                season_number, episode_number = parsed.season, parsed.episode
                if season_number is None or episode_number is None:
                    logger.debug(
                        "RSS: '%s' announces no episode for %s, skipping",
                        title,
                        root.title,
                    )
                    continue
                season = await self.db.scalar(
                    select(MediaItem)
                    .where(MediaItem.parent_guid == root.guid)
                    .where(MediaItem.sequence_number == season_number)
                )
                if season is None:
                    logger.debug("RSS: %s has no season %s", root.title, season_number)
                    continue
                episode = await self.db.scalar(
                    select(MediaItem)
                    .where(MediaItem.parent_guid == season.guid)
                    .where(MediaItem.sequence_number == episode_number)
                )
                if episode is None:
                    logger.debug(
                        "RSS: %s S%s has no episode %s",
                        root.title,
                        season_number,
                        episode_number,
                    )
                    continue
                if not include_existing and await _has_file(episode.guid):
                    logger.debug(
                        "RSS: %s S%02dE%02d already has a file (%s)",
                        root_norm,
                        season_number,
                        episode_number,
                        title,
                    )
                    continue
                if str(episode.guid) in seen:
                    continue
                seen.add(str(episode.guid))
                leaves.append(episode.guid)

        return leaves


async def _may_acquire(db: AsyncSession, item: MediaItem, source: uuid.UUID) -> bool:
    """A search's existence never grants permission to transfer any data."""
    from streamarr.modules.acquisition.services.review_alerts import owner_can_read
    from streamarr.modules.collections.services.list import ListService

    root = await db.scalar(
        MonitoringService.favorite_roots_query().where(MediaItem.guid == source)
    )
    if not root or item.monitored_source in ("manual", "managed"):
        return False
    if item.guid != source and item.parent_guid != source:
        parent = await db.get(MediaItem, item.parent_guid) if item.parent_guid else None
        if not parent or parent.parent_guid != source:
            return False
    for owner in await db.scalars(ListService.favorite_owners(source)):
        if await owner_can_read(db, owner, item, permanent_favorite=True):
            return True
    return False


async def process_announcement(
    db: AsyncSession, item_id: uuid.UUID, favorite_id: uuid.UUID | None
) -> None:
    """One forced search per announced leaf, then a separate opt-in transfer decision."""
    from streamarr.modules.acquisition.services import upgrade_interfaces
    from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
    from streamarr.modules.acquisition.services.availability_requests import (
        relevant_requests,
    )
    from streamarr.modules.acquisition.services.release_search import (
        ReleaseSearchService,
    )
    from streamarr.modules.acquisition.services.upgrade_scan import upgrade_cached
    from streamarr.modules.downloads.queries import has_active_download

    settings = SettingsService(db)
    if not await settings.get("automation.rss_sync_enabled", False):
        return
    item = await db.get(MediaItem, item_id)
    if item is None:
        return
    if not favorite_id and not await relevant_requests(
        db, item, released=True, lock=False
    ):
        return
    await ReleaseSearchService(db).search_and_store_releases(
        str(item.guid), None, force=True
    )
    if not favorite_id or await has_active_download(db, item_id):
        return
    item = await db.get(MediaItem, item_id, populate_existing=True)
    if not item or not await _may_acquire(db, item, favorite_id):
        return
    if await db.scalar(
        select(MediaFile.guid).filter_by(media_item_guid=item_id).limit(1)
    ):
        if await settings.get(
            "automation.upgrades_enabled", False
        ) and not await upgrade_interfaces.cutoff_met(db, item):
            await upgrade_cached(db, str(item_id))
    elif await settings.get("automation.favorites_autodownload_enabled", False):
        await AutoDownloadService(db).auto_download(
            str(item_id), backfill=True, search_missing=False
        )
