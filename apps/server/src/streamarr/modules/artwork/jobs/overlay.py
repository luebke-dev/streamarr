"""Taskiq workers driving the overlay engine."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select

from streamarr.core.database import sessionmanager
from streamarr.modules.artwork.models.overlay import (
    OverlayApplication,
    OverlayMediaScope,
    OverlayTarget,
    OverlayTemplate,
)
from streamarr.modules.artwork.overlays import OverlayService
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)


_SCOPE_TO_MEDIA_TYPES = {
    OverlayMediaScope.MOVIE: ("MOVIES",),
    OverlayMediaScope.SHOW: ("SHOWS",),
    OverlayMediaScope.BOTH: ("MOVIES", "SHOWS"),
}


async def _overlays_enabled() -> bool:
    async with sessionmanager.session() as db:
        return bool(await SettingsService(db).get("overlays.enabled", True))


async def render_overlay_for_item_impl(
    media_guid: str,
    target: str = OverlayTarget.POSTER.value,
) -> dict[str, Any]:
    """Render overlays for a single item, returning a JSON-friendly result."""
    if not await _overlays_enabled():
        return {"skipped": True, "reason": "overlays-disabled"}

    try:
        guid = uuid.UUID(media_guid)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid media_guid {media_guid!r}") from exc
    target_enum = OverlayTarget(target)

    async with sessionmanager.session() as db:
        service = await OverlayService.from_settings(db)
        try:
            result = await service.apply(guid, target=target_enum)
        finally:
            await service.close()

    return {
        "media_guid": str(result.media_guid),
        "target": result.target.value,
        "rendered": result.rendered,
        "templates_evaluated": result.templates_evaluated,
        "templates_applied": result.templates_applied,
        "output_path": result.output_path,
        "source_hash": result.source_hash,
        "skipped_reason": result.skipped_reason,
    }


async def _scoped_media_types(db, target: OverlayTarget) -> tuple[str, ...]:
    """Media types some enabled template could actually apply to.

    An OverlayApplication row only exists once a template has really been
    rendered onto an item, so "has no row yet" is the backstop's only
    notion of outstanding work. That makes it blind in one direction: an
    item no template can apply to never gets a row, and so stays
    outstanding forever. Narrowing the candidates to what enabled
    templates target keeps the backstop from re-queueing work it has
    already established there is nothing to do about.
    """
    scopes = (
        await db.execute(
            select(OverlayTemplate.media_scope)
            .where(OverlayTemplate.enabled.is_(True))
            .where(OverlayTemplate.target == target)
            .distinct()
        )
    ).scalars().all()
    return tuple(
        dict.fromkeys(
            media_type
            for scope in scopes
            for media_type in _SCOPE_TO_MEDIA_TYPES.get(scope, ())
        )
    )


async def tick_render_missing_overlays_impl(batch: int = 200) -> int:
    """Backstop: queue overlay renders for items that don't have one yet.

    Catches anything the import/probe hooks missed (e.g. items that
    already existed before a template was added). Runs on a slow cron
    (every 30 min) and processes up to ``batch`` items per pass to keep
    Redis queue depth bounded.
    """
    if not await _overlays_enabled():
        return 0

    async with sessionmanager.session() as db:
        # ``overlays.enabled`` defaults to true, so the switch alone says
        # nothing about whether there is any overlay to draw. With every
        # template disabled each render returns "no-applicable-templates"
        # and writes no row, which left this tick re-queueing the same
        # items every half hour indefinitely.
        media_types = await _scoped_media_types(db, OverlayTarget.POSTER)
        if not media_types:
            logger.debug("overlay backstop tick: no enabled POSTER template")
            return 0

        # Items that *should* have an overlay (movie/show, top-level,
        # have a poster) but for which we've never written an
        # OverlayApplication row.
        rows = await db.execute(
            select(MediaItem.guid)
            .outerjoin(
                OverlayApplication,
                OverlayApplication.media_item_guid == MediaItem.guid,
            )
            .where(MediaItem.media_type.in_(media_types))
            .where(MediaItem.parent_guid.is_(None))
            .where(MediaItem.poster_path.isnot(None))
            .where(OverlayApplication.media_item_guid.is_(None))
            .limit(batch)
        )
        guids = [row[0] for row in rows.all()]

    if not guids:
        return 0
    from streamarr.modules.artwork.tasks import render_overlay_for_item

    for guid in guids:
        await render_overlay_for_item.kiq(str(guid), "POSTER")
    logger.info(
        "overlay backstop tick: enqueued %d missing item renders", len(guids)
    )
    return len(guids)


async def bulk_rerender_for_template_impl(template_guid: str) -> int:
    """Re-render every item that *might* match a single template.

    Called whenever an admin saves an edit to a template. Filters to the
    media types the template's scope allows, queues a render task per
    item, and returns the count enqueued. The renderer's hash check
    means unaffected items will short-circuit cheaply.
    """
    try:
        guid = uuid.UUID(template_guid)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid template_guid {template_guid!r}") from exc

    async with sessionmanager.session() as db:
        template = await db.get(OverlayTemplate, guid)
        if template is None:
            return 0
        media_types = _SCOPE_TO_MEDIA_TYPES.get(
            template.media_scope, ("MOVIES", "SHOWS")
        )

        rows = await db.execute(
            select(MediaItem.guid)
            .where(MediaItem.media_type.in_(media_types))
            .where(MediaItem.poster_path.isnot(None))
            .where(MediaItem.parent_guid.is_(None))
        )
        guids = [row[0] for row in rows.all()]
        target_value = template.target.value

    from streamarr.modules.artwork.tasks import render_overlay_for_item

    for media_guid in guids:
        await render_overlay_for_item.kiq(str(media_guid), target_value)
    if guids:
        logger.info(
            "overlay bulk re-render: enqueued %d items for template %s",
            len(guids),
            guid,
        )
    return len(guids)
