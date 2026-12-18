"""Periodic Prometheus gauge sampler for database-backed streamarr metrics."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
import uuid
from collections import defaultdict
from pathlib import Path

import redis.asyncio as redis_async
from sqlalchemy import func, select, text

from streamarr.config import settings
from streamarr.database import sessionmanager
from streamarr.models.device import Device
from streamarr.models.downloader import Downloader
from streamarr.models.downloads import Download
from streamarr.models.indexer import Indexer
from streamarr.models.library import Library
from streamarr.models.list import List, ListItem, ListType
from streamarr.models.media import MediaFile, MediaItem, MediaRelease
from streamarr.models.notification import Notification
from streamarr.models.user import User
from streamarr.models.viewing_history import ViewingHistory
from streamarr.services.download_status import download_phase, download_status_value
from streamarr.services.downloader import DownloaderService
from streamarr.services.elasticsearch import elasticsearch_service
from streamarr.services.observability import (
    clear_downloader_client_stats,
    record_downloader_client_poll,
    record_metrics_sampler,
    set_downloader_client_health,
    set_downloader_client_jobs,
    set_inventory_stats,
    set_service_health,
    set_storage_stats,
)

logger = logging.getLogger(__name__)


def _sampler_interval() -> float:
    raw = os.getenv("STREAMARR_METRICS_SAMPLE_INTERVAL_SECONDS", "30")
    try:
        return max(5.0, float(raw))
    except ValueError:
        return 30.0


# Leader election — the sampler loop runs in every web replica's lifespan, but
# the database-backed gauges are identical across replicas, so only one replica
# should actually compute them each cycle. Mirrors the SET NX EX + token-checked
# Lua release lock used by the tick workers (see workers/*_worker.py).
_LEADER_LOCK_KEY = "metrics_sampler:leader:lock"
_LEADER_LOCK_RELEASE = (
    "if redis.call('get', KEYS[1]) == ARGV[1] "
    "then return redis.call('del', KEYS[1]) else return 0 end"
)


def _leader_lock_ttl(interval: float) -> int:
    # Hold the lock long enough to cover one sample run plus a margin so a
    # crashed leader's key expires and another replica takes over within roughly
    # one cycle.
    return max(10, int(interval) + 10)


async def _acquire_leader(
    ttl: int,
) -> tuple[redis_async.Redis, str] | tuple[None, None]:
    """Try to become the sole sampling leader for this cycle."""
    try:
        rds = redis_async.from_url(
            settings.redis_url, encoding="utf-8", decode_responses=True
        )
        token = uuid.uuid4().hex
        if not await rds.set(_LEADER_LOCK_KEY, token, ex=ttl, nx=True):
            await rds.aclose()
            return None, None
        return rds, token
    except Exception as exc:
        logger.warning("Metrics sampler leader lock unavailable: %s", exc)
        return None, None


async def _release_leader(rds: redis_async.Redis, token: str) -> None:
    try:
        await rds.eval(_LEADER_LOCK_RELEASE, 1, _LEADER_LOCK_KEY, token)
    except Exception as exc:
        logger.debug("Metrics leader lock release failed (%s)", type(exc).__name__)
    finally:
        try:
            await rds.aclose()
        except Exception as exc:
            logger.debug("Redis close failed (%s)", type(exc).__name__)


def _string(value: object | None) -> str:
    if value is None:
        return "unknown"
    return str(getattr(value, "value", value)).strip() or "unknown"


def _bool(value: object) -> str:
    return str(bool(value)).lower()


def _configured_storage_paths() -> dict[str, Path]:
    paths = {
        "cache": Path(
            os.getenv("STREAMARR_ARTWORK_CACHE_DIR", "/cache/artwork")
        ).parent,
        "downloads": Path("/downloads"),
        "usenet_downloads": Path("/usenet-downloads"),
        "torrent_downloads": Path("/torrent-downloads"),
        "spotdl_downloads": Path("/spotdl-downloads"),
        "temp": Path("/temp"),
        "library_games": Path("/library/games"),
        "library_photos": Path("/library/photos"),
        "library_audiobooks": Path("/library/audiobooks"),
        "library_movies": Path("/library/movies"),
        "library_shows": Path("/library/shows"),
        "library_music": Path("/library/music"),
        "library_books": Path("/library/books"),
    }
    return {name: path for name, path in paths.items() if path.exists()}


async def _sample_service_health(db) -> None:
    try:
        await db.execute(text("SELECT 1"))
    except Exception:
        set_service_health("database", False)
    else:
        set_service_health("database", True)

    redis_client = redis_async.from_url(settings.redis_url)
    try:
        await redis_client.ping()
    except Exception:
        set_service_health("redis", False)
    else:
        set_service_health("redis", True)
    finally:
        await redis_client.aclose()

    try:
        healthy = bool(
            elasticsearch_service.client and await elasticsearch_service.client.ping()
        )
    except Exception:
        healthy = False
    set_service_health("elasticsearch", healthy)


async def _sample_downloader_clients(db):
    clients = []
    clear_downloader_client_stats()
    result = await db.execute(select(Downloader))
    downloaders = result.scalars().all()
    service = DownloaderService(db)
    for downloader in downloaders:
        downloader_type = _string(downloader.type).lower()
        downloader_label = _string(downloader.label)
        started = time.perf_counter()
        client = None
        try:
            client = service.get_client(downloader)
            jobs = await client.get_downloads()
        except Exception:
            clients.append({"name": downloader_label, "ok": False})
            record_downloader_client_poll(
                downloader_type=downloader_type,
                downloader_label=downloader_label,
                status="error",
                duration_seconds=time.perf_counter() - started,
            )
            set_downloader_client_health(
                downloader_type=downloader_type,
                downloader_label=downloader_label,
                healthy=False,
            )
            logger.debug(
                "Failed to poll downloader client metrics for %s",
                downloader_label,
                exc_info=True,
            )
        else:
            clients.append({"name": downloader_label, "ok": True})
            status_counts: dict[str, int] = defaultdict(int)
            for job in jobs:
                status_counts[
                    download_status_value(job.get("status")) or "unknown"
                ] += 1
            set_downloader_client_health(
                downloader_type=downloader_type,
                downloader_label=downloader_label,
                healthy=True,
            )
            set_downloader_client_jobs(
                downloader_type=downloader_type,
                downloader_label=downloader_label,
                statuses=dict(status_counts),
            )
            record_downloader_client_poll(
                downloader_type=downloader_type,
                downloader_label=downloader_label,
                status="success",
                duration_seconds=time.perf_counter() - started,
            )
        finally:
            close = getattr(client, "close", None)
            if close:
                try:
                    await close()
                except Exception:
                    logger.debug("Failed to close downloader client", exc_info=True)

    return clients


def _sample_storage():
    storage = {}
    for name, path in _configured_storage_paths().items():
        try:
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        storage[name] = {"total": usage.total, "used": usage.used}
        set_storage_stats(
            name,
            total=usage.total,
            used=usage.used,
            free=usage.free,
        )

    return storage


async def _group_counts(db, identity, *columns):
    """Count by the same columns that supply the Prometheus labels."""
    rows = await db.execute(select(*columns, func.count(identity)).group_by(*columns))
    counts = {}
    for *values, count in rows:
        labels = tuple(_bool(v) if isinstance(v, bool) else _string(v) for v in values)
        key = labels[0] if len(labels) == 1 else labels
        counts[key] = int(count)
    return counts


async def _media_counts(db, model):
    rows = await db.execute(
        select(MediaItem.media_type, func.count(model.guid))
        .join(MediaItem, model.media_item_guid == MediaItem.guid)
        .group_by(MediaItem.media_type)
    )
    return {_string(kind): int(count) for kind, count in rows}


async def _missing_artwork(db):
    rows = await db.execute(
        select(
            MediaItem.media_type,
            func.count().filter(MediaItem.poster_path.is_(None)),
            func.count().filter(MediaItem.backdrop_path.is_(None)),
        ).group_by(MediaItem.media_type)
    )
    return {
        (_string(kind), artwork): int(count)
        for kind, posters, backdrops in rows
        for artwork, count in (("poster", posters), ("backdrop", backdrops))
        if count
    }


async def _download_inventory(db):
    # Aggregate before fetching. Multiple raw statuses may map to the same label,
    # so retain sums and non-null counts rather than averaging group averages.
    rows = await db.execute(
        select(
            Download.status,
            Download.type,
            Downloader.type,
            func.count(Download.guid),
            func.sum(Download.progress),
            func.count(Download.progress),
        )
        .join(Downloader, Download.downloader_id == Downloader.guid)
        .group_by(Download.status, Download.type, Downloader.type)
    )
    downloads = defaultdict(int)
    totals = defaultdict(float)
    counts = defaultdict(int)
    for status, media, client, count, total, samples in rows:
        label = download_status_value(status) or "unknown"
        phase = download_phase(status) or "unknown"
        downloads[label, phase, _string(media), _string(client)] += count
        if samples:
            totals[label] += float(total)
            counts[label] += samples
    return dict(downloads), {key: totals[key] / count for key, count in counts.items()}


async def _favorites_by_type(db):
    rows = await db.execute(
        select(MediaItem.media_type, func.count(ListItem.guid))
        .join(MediaItem, ListItem.item_guid == MediaItem.guid)
        .join(List, List.guid == ListItem.list_guid)
        .where(List.list_type == ListType.FAVORITES)
        .group_by(MediaItem.media_type)
    )
    return {_string(kind): int(count) for kind, count in rows}


async def _history_by_type(db):
    rows = await db.execute(
        select(
            MediaItem.media_type,
            ViewingHistory.is_completed,
            func.count(ViewingHistory.guid),
        )
        .join(MediaItem, ViewingHistory.media_item_guid == MediaItem.guid)
        .group_by(MediaItem.media_type, ViewingHistory.is_completed)
    )
    return {
        (_string(kind), _bool(completed)): int(count) for kind, completed, count in rows
    }


async def sample_inventory_metrics():
    """Refresh database-backed Prometheus gauges."""
    async with sessionmanager.session() as db:
        await _sample_service_health(db)
        downloads, progress = await _download_inventory(db)
        set_inventory_stats(
            media_items=await _group_counts(
                db, MediaItem.guid, MediaItem.media_type, MediaItem.availability_status
            ),
            media_files=await _media_counts(db, MediaFile),
            media_releases=await _media_counts(db, MediaRelease),
            downloads=downloads,
            download_progress=progress,
            downloaders=await _group_counts(db, Downloader.guid, Downloader.type),
            indexers=await _group_counts(db, Indexer.guid, Indexer.type),
            libraries=await _group_counts(
                db, Library.guid, Library.type, Library.enabled
            ),
            users=await _group_counts(
                db, User.guid, User.is_active, User.is_superuser, User.email_verified
            ),
            devices=await _group_counts(
                db, Device.guid, Device.is_active, Device.is_trusted, Device.is_playing
            ),
            favorites=await _favorites_by_type(db),
            viewing_history=await _history_by_type(db),
            notifications=await _group_counts(
                db,
                Notification.guid,
                Notification.notification_type,
                Notification.status,
            ),
            lists=await _group_counts(
                db, List.guid, List.list_type, List.visibility, List.is_active
            ),
            missing_artwork=await _missing_artwork(db),
        )
        clients = await _sample_downloader_clients(db)
    return await asyncio.to_thread(_sample_storage), clients


async def metrics_sampler_loop(stop_event: asyncio.Event) -> None:
    """Run inventory sampling on a single leader replica until shutdown.

    Every web replica starts this loop, but only the instance that wins the
    Redis leader lock samples on a given cycle; the others idle. This keeps the
    database-backed gauges from being recomputed redundantly on each replica.
    """
    interval = _sampler_interval()
    ttl = _leader_lock_ttl(interval)
    logger.info("Starting metrics sampler", extra={"interval_seconds": interval})
    while not stop_event.is_set():
        rds, token = await _acquire_leader(ttl)
        if rds is None:
            logger.debug("Metrics sample skipped (leader lock held elsewhere)")
        else:
            started = time.perf_counter()
            try:
                from streamarr.services.system_monitor import sample_resources

                storage, clients = await sample_inventory_metrics()
                await sample_resources(rds, storage, clients, interval)
            except Exception:
                record_metrics_sampler("error", time.perf_counter() - started)
                logger.warning("Metrics sampler run failed", exc_info=True)
            else:
                record_metrics_sampler("success", time.perf_counter() - started)
            finally:
                await _release_leader(rds, token)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except TimeoutError:
            pass

    logger.info("Metrics sampler stopped")
