import logging

from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.artwork.jobs.artwork_warmup import warm_recent_artwork_impl
from streamarr.modules.artwork.jobs.overlay import (
    bulk_rerender_for_template_impl,
    render_overlay_for_item_impl,
    tick_render_missing_overlays_impl,
)

# Unified media models

logger = logging.getLogger(__name__)


@broker.task(
    task_name="streamarr.worker:render_overlay_for_item", retry_on_error=True, delay=15
)
async def render_overlay_for_item(media_guid: str, target: str = "POSTER") -> dict:
    """Render & cache overlays for a single MediaItem (poster or backdrop)."""
    return await render_overlay_for_item_impl(media_guid, target)


@broker.task(task_name="streamarr.worker:bulk_rerender_overlays_for_template")
async def bulk_rerender_overlays_for_template(template_guid: str) -> dict:
    """Re-render every item potentially matching ``template_guid``.

    Invoked from the admin API after a template edit, so the change
    propagates without waiting for the next natural trigger.
    """
    enqueued = await bulk_rerender_for_template_impl(template_guid)
    return {"enqueued": enqueued}


@broker.task(
    task_name="streamarr.worker:tick_render_missing_overlays",
    schedule=[{"cron": "*/30 * * * *"}],
)  # Every 30 minutes
async def tick_render_missing_overlays() -> dict:
    """Backstop scheduler: render overlays for items that lack one.

    Catches items that pre-date a new template, items whose initial
    import hook failed, and recovery after Redis flushes.
    """
    enqueued = await tick_render_missing_overlays_impl()
    return {"enqueued": enqueued}


@broker.task(
    task_name="streamarr.worker:tick_warm_artwork_cache",
    schedule=[{"cron": "40 * * * *"}],
)  # Hourly, off the hour
async def tick_warm_artwork_cache() -> dict:
    """Keep the newest posters warm so a cold browser hits the disk cache.

    Hourly rather than per-import: new artwork only exists after the queued
    metadata refresh has run, and the warmup is idempotent - an already cached
    variant costs a glob and no fetch - so the steady-state run is nearly free.
    """
    return await warm_recent_artwork_impl()
