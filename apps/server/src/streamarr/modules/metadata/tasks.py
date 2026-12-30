import asyncio
import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker, worker_task
from streamarr.infrastructure.messaging.redis_event import notify_metadata_updated
from streamarr.integrations.tmdb.provider import TMDB
from streamarr.modules.automation.jobs.descriptions import (
    notify_refresh_result,
    translation_status,
)

# Unified media models
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.media_hierarchy import is_show_tree
from streamarr.modules.metadata.jobs.game_identification import (
    configured_igdb,
    identify_games,
)
from streamarr.modules.recommendations.services.trending import TrendingService
from streamarr.modules.settings.services.store import get_tmdb_api_key

logger = logging.getLogger(__name__)


async def _import_trending(kind: MediaType, task) -> None:
    async with sessionmanager.session() as db:
        service = TrendingService(db)
        ranked = await service.fetch_tmdb_ids(kind)
        missing = await service.missing_tmdb_ids(kind, ranked)

    # Queuing jobs and waiting for their first results need no DB connection.
    for external_id in missing:
        await task.kiq(external_id)
    if missing:
        await asyncio.sleep(30)

    async with sessionmanager.session() as db:
        await TrendingService(db).update_tmdb_list(kind, ranked)


@broker.task(
    task_name="streamarr.worker:import_trending_movies",
    schedule=[{"cron": "0 */6 * * *"}],
)  # Every 6 hours
async def import_trending_movies() -> None:
    await _import_trending(MediaType.MOVIES, import_movie)


@broker.task(task_name="streamarr.worker:import_movie_metadata")
async def import_movie_metadata(title: str, year: int) -> None:
    """Import a movie by searching for title and year."""
    try:
        logger.info("Starting import for movie '%s' (%s)", title, year)
        async with sessionmanager.session() as db:
            tmdb_api_key = await get_tmdb_api_key(db)
            if not tmdb_api_key:
                raise ValueError("TMDB API key is required for movie imports")
            tmdb = TMDB(api_key=tmdb_api_key)
            search_results = await tmdb.search_movies(query=title, year=year)

            if not search_results.get("results"):
                logger.warning("No results found for '%s' (%s)", title, year)
                return

            # Take the first result
            movie_result = search_results["results"][0]
            tmdb_id = movie_result.get("id")

            if tmdb_id:
                await import_movie.kiq(tmdb_id)
                logger.info(
                    "Queued import for movie '%s' with TMDB ID %s", title, tmdb_id
                )
            else:
                logger.warning("No TMDB ID found for '%s' (%s)", title, year)

    except Exception as e:
        logger.error("Failed to import movie '%s' (%s): %s", title, year, e)
        raise


async def _notify_import(media_item, media_type_str: str, **extra):
    """Send Redis notification after successful import."""
    try:
        from streamarr.infrastructure.messaging.redis_event import (
            get_redis_event_service,
        )

        redis_service = get_redis_event_service()
        await redis_service.publish(
            channel="search:imports",
            event="media_imported",
            data={
                "guid": str(media_item.guid),
                "title": media_item.title,
                "media_type": media_type_str,
                "poster_path": media_item.poster_path,
                **extra,
            },
        )
    except Exception as e:
        # Notification is best-effort — never let a Redis blip fail the
        # import. Log so a broken pubsub doesn't go silent forever.
        logger.warning("Failed to publish import notification: %s", e)


async def _queue_overlay_render(media_item) -> None:
    """Best-effort queue of a poster overlay render after import or probe.

    Idempotent and silent on failure — the renderer cache-hash short
    circuits when nothing has changed, and a missed enqueue just delays
    the first browse-time render to the next ``tick_overlay_renders``.
    """
    if not media_item or not getattr(media_item, "poster_path", None):
        return
    media_type = getattr(media_item, "media_type", None)
    mt_value = getattr(media_type, "value", str(media_type))
    if mt_value not in ("MOVIES", "SHOWS"):
        return
    try:
        await worker_task("render_overlay_for_item").kiq(str(media_item.guid), "POSTER")
    except Exception as exc:
        logger.debug(
            "queue overlay render skipped for %s: %s",
            getattr(media_item, "guid", "?"),
            exc,
        )


@broker.task(task_name="streamarr.worker:backfill_age_ratings")
async def backfill_age_ratings() -> None:
    """Populate ``min_age`` / ``content_rating`` for movies and shows that lack them.

    One-shot admin task: walks every top-level MOVIES/SHOWS MediaItem with a
    TMDB external_id and a NULL ``min_age``, fetches TMDB details, and stores
    the parsed certification. Safe to re-run.
    """
    from streamarr.integrations.tmdb.provider import TMDB
    from streamarr.modules.media.models.media import (
        MediaExternalId,
        MediaItem,
        MediaType,
    )
    from streamarr.shared.age_rating import parse_min_age

    logger.info("Starting age-rating backfill at %s", datetime.now(UTC))
    updated = 0
    async with sessionmanager.session() as db:
        api_key = await get_tmdb_api_key(db)
        if not api_key:
            logger.warning("TMDB API key not configured; skipping backfill")
            return

        rows = await db.execute(
            select(MediaItem, MediaExternalId.external_id)
            .join(MediaExternalId, MediaExternalId.media_item_guid == MediaItem.guid)
            .where(
                MediaItem.media_type.in_((MediaType.MOVIES, MediaType.SHOWS)),
                MediaItem.parent_guid.is_(None),
                MediaItem.min_age.is_(None),
                MediaExternalId.provider == "tmdb",
            )
        )
        items = rows.all()

        tmdb = TMDB(api_key=api_key)
        try:
            for media_item, tmdb_id in items:
                try:
                    if media_item.media_type == MediaType.MOVIES:
                        raw = await tmdb.get_movie_details(str(tmdb_id))
                        cert = TMDB.extract_certification(raw, "movie")
                    else:
                        raw = await tmdb.get_show_details(str(tmdb_id))
                        cert = TMDB.extract_certification(raw, "tv")
                    if not cert:
                        continue
                    media_item.content_rating = cert
                    media_item.min_age = parse_min_age(cert)
                    updated += 1
                except Exception as e:
                    logger.warning(
                        "Backfill failed for %s (tmdb %s): %s",
                        media_item.guid,
                        tmdb_id,
                        e,
                    )
            await db.commit()
        finally:
            await tmdb.close()

    logger.info("Age-rating backfill complete: %s items updated", updated)


async def _import_tmdb(tmdb_id: int, kind: MediaType) -> None:
    try:
        async with sessionmanager.session() as db:
            tmdb_api_key = await get_tmdb_api_key(db)
            if not tmdb_api_key:
                logger.error("TMDB API key not configured")
                return

            tmdb = TMDB(api_key=tmdb_api_key)
            try:
                from streamarr.modules.metadata.services.metadata_refresh import (
                    MetadataService,
                )

                service = MetadataService(db)
                result = await service.import_media(
                    plugin=tmdb,
                    external_id=str(tmdb_id),
                    provider_name="tmdb",
                    media_type=kind,
                    translations=True,
                )
                if result:
                    await db.commit()
                    if result.created or result.episodes or result.seasons:
                        await _notify_import(result.item, kind.value, tmdb_id=tmdb_id)
                        await _queue_overlay_render(result.item)
            finally:
                await tmdb.close()

    except Exception as e:
        logger.error("Failed to import %s %s: %s", kind.value, tmdb_id, e)
        raise


@broker.task(task_name="streamarr.worker:import_movie", retry_on_error=True, delay=30)
async def import_movie(tmdb_id: int) -> None:
    await _import_tmdb(tmdb_id, MediaType.MOVIES)


@broker.task(
    task_name="streamarr.worker:import_trending_shows",
    schedule=[{"cron": "0 */6 * * *"}],
)  # Every 6 hours
async def import_trending_shows() -> None:
    await _import_trending(MediaType.SHOWS, import_show)


@broker.task(
    task_name="streamarr.worker:import_trending_games",
    schedule=[{"cron": "0 */6 * * *"}],
)  # Every 6 hours
async def import_trending_games() -> None:
    async with sessionmanager.session() as db:
        await TrendingService(db).update_trending_games_list()


@broker.task(task_name="streamarr.worker:import_show", retry_on_error=True, delay=30)
async def import_show(tmdb_id: int) -> None:
    await _import_tmdb(tmdb_id, MediaType.SHOWS)


@broker.task(task_name="streamarr.worker:import_game", retry_on_error=True, delay=30)
async def import_game(igdb_id: int) -> None:
    """Import a game by its IGDB ID."""
    try:
        async with sessionmanager.session() as db:
            igdb = await configured_igdb(db)
            if not igdb:
                logger.error("IGDB credentials not configured")
                return

            try:
                from streamarr.modules.metadata.services.metadata_refresh import (
                    MetadataService,
                )

                service = MetadataService(db)
                result = await service.import_media(
                    plugin=igdb,
                    external_id=str(igdb_id),
                    provider_name="igdb",
                    media_type=MediaType.GAMES,
                )
                if result and result.created:
                    await db.commit()
                    await _notify_import(result.item, "GAMES", igdb_id=igdb_id)
            finally:
                await igdb.close()

    except Exception as e:
        logger.error("Failed to import game %s: %s", igdb_id, e)
        raise


@broker.task(task_name="streamarr.worker:import_book", retry_on_error=True, delay=30)
async def import_book(openlibrary_id: str) -> None:
    """Import a book by its Open Library work ID with Author hierarchy."""
    try:
        async with sessionmanager.session() as db:
            from streamarr.modules.libraries.services.book_import import (
                BookImportService,
            )

            service = BookImportService(db)
            result = await service.import_book(openlibrary_id)

            if result:
                logger.info(
                    "Imported book: %s by %s",
                    result["title"],
                    result.get("author", "Unknown"),
                )

    except Exception as e:
        logger.error("Failed to import book %s: %s", openlibrary_id, e)
        raise


@broker.task(
    task_name="streamarr.worker:download_missing_subtitles",
    retry_on_error=True,
    delay=30,
)
async def download_missing_subtitles(
    media_item_guid: str,
    languages: list[str],
) -> dict:
    """Download the best configured missing subtitle per requested language."""
    from streamarr.modules.metadata.services.subtitle_provider import (
        download_best_missing_subtitles,
    )

    async with sessionmanager.session() as db:
        item = await db.get(MediaItem, media_item_guid)
        if not item:
            return {"success": False, "error": "Media item not found"}
        added = await download_best_missing_subtitles(db, item, languages)
        await db.commit()
        return {"success": True, "added": added}


async def _refresh_provider(db, media_type):
    if media_type == MediaType.MOVIES or is_show_tree(media_type):
        key = await get_tmdb_api_key(db)
        return (TMDB(api_key=key) if key else None), "tmdb"
    if media_type == MediaType.GAMES:
        return await configured_igdb(db), "igdb"
    if media_type == MediaType.BOOKS:
        from streamarr.integrations.openlibrary.provider import OpenLibrary

        return OpenLibrary(), "openlibrary"
    return None, None


async def _refresh_artist(db: AsyncSession, item: MediaItem) -> None:
    from streamarr.modules.libraries.services.music_collection import children_changed
    from streamarr.modules.search.services.search import SearchService

    guid = item.guid
    service = SearchService(db)
    updated: bool | None = False
    try:
        async with asyncio.timeout(90):
            updated = await service.refresh_artist(item)
    finally:
        await service.close()
        # A concurrent import owns the notification when it holds the artist lock.
        if updated and (state := await translation_status(db, guid)):
            if state == "failed":
                await notify_metadata_updated(
                    guid, success=False, translation_failed=True
                )
        elif updated is not None:
            await children_changed(guid, discography_updated=updated)


@broker.task(task_name="streamarr.worker:refresh_media_item_metadata")
async def refresh_media_item_metadata(media_item_guid_str: str) -> None:
    """Own the worker session and provider lifecycle for one metadata refresh."""
    from streamarr.modules.metadata.services.metadata_refresh import (
        load_refresh_item,
        refresh_from_provider,
    )

    metadata_plugin = None
    refreshed_guid = None
    refreshed = False
    try:
        guid = uuid.UUID(media_item_guid_str)
        async with sessionmanager.session() as db:
            item = await load_refresh_item(db, guid)
            if not item:
                logger.warning("Media item %s not found", guid)
                return
            if item.media_type == MediaType.ARTISTS:
                await _refresh_artist(db, item)
                return

            refreshed_guid = guid
            if item.media_type == MediaType.GAMES and not any(
                ref.provider == "igdb" for ref in item.external_ids
            ):
                await db.rollback()
                result = await identify_games([guid], dry_run=False)
                refreshed = bool(result["saved"])
            else:
                metadata_plugin, provider = await _refresh_provider(db, item.media_type)
                if not metadata_plugin:
                    logger.warning("No metadata plugin for media item %s", guid)
                    return
                refreshed = (
                    await refresh_from_provider(db, item, metadata_plugin, provider)
                    is not None
                )
            if refreshed:
                await notify_refresh_result(db, guid)
    except Exception as e:
        logger.error(
            "Failed to refresh metadata for media item %s: %s",
            media_item_guid_str,
            e,
            exc_info=True,
        )
        raise
    finally:
        if refreshed_guid is not None and not refreshed:
            await notify_metadata_updated(refreshed_guid, success=False)
        if metadata_plugin and hasattr(metadata_plugin, "close"):
            await metadata_plugin.close()


@broker.task(task_name="streamarr.worker:match_unidentified_media")
async def match_unidentified_media(dry_run: bool = True, limit: int = 200) -> dict:
    """Attach TMDB ids to items the scanner left without one.

    Defaults to a dry run: it reports what it would attach and writes
    nothing. Pass ``dry_run=False`` to apply, which also queues a metadata
    refresh for every item it identified.
    """
    from streamarr.modules.metadata.jobs.metadata_match import match_media_items_impl

    return await match_media_items_impl(
        dry_run=dry_run,
        limit=limit,
        enqueue_metadata=refresh_media_item_metadata.kiq,
    )


@broker.task(task_name="streamarr.worker:identify_game_metadata")
async def identify_game_metadata() -> dict:
    """Manually retry all unlinked games, including those scanned before setup."""
    return await identify_games(dry_run=False)


@broker.task(task_name="streamarr.worker:identify_scanned_media")
async def identify_scanned_media(
    limit: int = 500, *, game_ids: list[str] | None = None
) -> dict:
    """Identify a batch of scanned games via IGDB or resolve film and TV IDs via TMDB.

    The TMDB pass runs unattended and deliberately skips the title
    search: it only follows ids the library already carries in its paths
    (Sonarr's ``[tvdbid-...]``, an NFO's ``[tmdbid-...]``), which resolve
    exactly. Items needing a search are left for ``match_unidentified_media``,
    where a human sees the candidates first.
    """
    from streamarr.modules.metadata.jobs.metadata_match import match_media_items_impl

    if game_ids is not None:
        return await identify_games([uuid.UUID(g) for g in game_ids], dry_run=False)
    return await match_media_items_impl(
        dry_run=False,
        limit=limit,
        allow_search=False,
        enqueue_metadata=refresh_media_item_metadata.kiq,
    )


@broker.task(
    task_name="streamarr.worker:auto_refresh_metadata", schedule=[{"cron": "0 3 * * *"}]
)  # Daily at 3 AM
async def auto_refresh_metadata() -> None:
    """Automatically refresh metadata for items not updated in the last 30 days.

    Processes up to 100 items per run to stay within API rate limits.
    """
    from datetime import UTC, timedelta

    logger.info("Starting automatic metadata refresh")
    cutoff = datetime.now(UTC) - timedelta(days=30)

    try:
        async with sessionmanager.session() as db:
            # Find items with stale metadata (oldest first)
            result = await db.execute(
                select(MediaItem)
                .where(
                    MediaItem.media_type.in_(
                        [
                            MediaType.MOVIES,
                            MediaType.SHOWS,
                            MediaType.GAMES,
                            MediaType.BOOKS,
                        ]
                    )
                )
                .where(
                    (MediaItem.media_type != MediaType.GAMES)
                    | MediaItem.external_ids.any(MediaExternalId.provider == "igdb"),
                    (MediaItem.updated_at < cutoff) | (MediaItem.updated_at.is_(None)),
                )
                .order_by(MediaItem.updated_at.asc().nullsfirst())
                .limit(100)
            )
            stale_items = result.scalars().all()

            if not stale_items:
                logger.info("No stale metadata items found")
                return

            logger.info(
                "Found %d items with stale metadata, queuing refresh", len(stale_items)
            )

            for item in stale_items:
                await refresh_media_item_metadata.kiq(str(item.guid))

            logger.info("Queued %d metadata refresh tasks", len(stale_items))

    except Exception as e:
        logger.error("Auto metadata refresh failed: %s", e)
        raise
