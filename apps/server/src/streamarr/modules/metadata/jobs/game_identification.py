"""One IGDB identification path for the scanner, admin task and game editor."""

import logging
from itertools import batched
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.cache.control import clear_rendered_layout_cache
from streamarr.integrations.igdb import catalog
from streamarr.integrations.igdb.provider import IGDB
from streamarr.modules.automation.jobs.descriptions import queue_descriptions
from streamarr.modules.media.models.media import MediaExternalId, MediaItem, MediaType
from streamarr.modules.metadata.services.game_match import LocalGame, Match, resolve
from streamarr.modules.metadata.services.metadata_refresh import MetadataService
from streamarr.modules.settings.services.store import get_igdb_credentials
from streamarr.shared.extra_data import load_extra_data

logger = logging.getLogger(__name__)


async def configured_igdb(db: AsyncSession) -> IGDB | None:
    client_id, secret = await get_igdb_credentials(db)
    return IGDB(client_id, secret) if client_id and secret else None


def _can_identify(item: MediaItem) -> bool:
    data = load_extra_data(item)
    locked = set(data.get("locked_fields") or ())
    external = data.get("external_ids")
    return not (
        locked.intersection({"igdb", "igdb_id", "external_ids"})
        or data.get("igdb_id")
        or (isinstance(external, dict) and external.get("igdb"))
        or any(entry.provider == "igdb" for entry in item.external_ids)
    )


def _pending(item_guids: list[UUID] | None):
    query = (
        select(MediaItem)
        .where(
            MediaItem.media_type == MediaType.GAMES,
            MediaItem.parent_guid.is_(None),
            ~MediaItem.external_ids.any(MediaExternalId.provider == "igdb"),
        )
        .options(
            selectinload(MediaItem.external_ids), selectinload(MediaItem.platforms)
        )
    )
    if item_guids is not None:
        query = query.where(MediaItem.guid.in_(item_guids))
    return query.order_by(MediaItem.guid)


async def _snapshot(
    db: AsyncSession, item_guids: list[UUID] | None
) -> tuple[list[LocalGame], set[int]]:
    query = (
        _pending(item_guids)
        .execution_options(populate_existing=True)
        .options(
            load_only(
                MediaItem.guid,
                MediaItem.title,
                MediaItem.release_date,
                MediaItem.extra_data,
            ),
        )
    )
    games = [
        LocalGame.from_item(item)
        for item in await db.scalars(query)
        if _can_identify(item)
    ]
    existing = await db.scalars(
        select(MediaExternalId.external_id).where(MediaExternalId.provider == "igdb")
    )
    return games, {int(value) for value in existing if value.isdecimal()}


async def apply_links(
    db: AsyncSession,
    links: dict[UUID, catalog.Game],
    *,
    expected: dict[UUID, LocalGame] | None = None,
) -> set[UUID]:
    """Lock after network I/O and reserve IDs before modifying any metadata."""
    if not links:
        return set()
    rows = await db.scalars(
        _pending(list(links))
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    items = {
        row.guid: row
        for row in rows
        if _can_identify(row)
        and (expected is None or expected.get(row.guid) == LocalGame.from_item(row))
    }
    if not items:
        return set()
    # Two workers may have resolved the same IGDB record in parallel.
    stmt = (
        insert(MediaExternalId)
        .on_conflict_do_nothing()
        .returning(MediaExternalId.media_item_guid)
    )
    inserted = await db.scalars(
        stmt,
        [
            {
                "media_item_guid": guid,
                "media_type": MediaType.GAMES,
                "provider": "igdb",
                "external_id": str(links[guid]["id"]),
            }
            for guid in sorted(items, key=lambda x: links[x]["id"])
        ],
    )
    claimed = set(inserted)
    await MetadataService(db).fill_game_metadata(
        [(items[guid], IGDB.normalize_game(links[guid])) for guid in claimed],
        refresh=True,
    )
    await queue_descriptions(db, [items[guid] for guid in claimed])
    return claimed


async def _save(igdb: IGDB, matches: list[Match]) -> int:
    saved = 0
    try:
        for batch in batched(matches, 100, strict=False):
            details = await catalog.game_details(
                igdb, [match.igdb_id for match in batch]
            )
            links = {
                m.local.guid: details[m.igdb_id]
                for m in batch
                if m.igdb_id in details and m.verifies(details[m.igdb_id])
            }
            async with sessionmanager.session() as db:
                claimed = await apply_links(
                    db,
                    links,
                    expected={match.local.guid: match.local for match in batch},
                )
                await db.commit()
                saved += len(claimed)
    finally:
        if saved:
            await clear_rendered_layout_cache("media_changed")
    return saved


async def identify_games(
    item_guids: list[UUID] | None = None, *, dry_run: bool = True
) -> dict:
    """Identify unlinked games. Hold no connection while waiting for the provider."""
    async with sessionmanager.session() as db:
        igdb = await configured_igdb(db)
        if not igdb:
            return {"status": "igdb_not_configured", "saved": 0}
        try:
            games, taken = await _snapshot(db, item_guids)
        except Exception:
            await igdb.close()
            raise
    try:
        matches, report = await resolve(igdb, games, taken)
        saved = 0 if dry_run else await _save(igdb, matches)
        logger.info(
            "IGDB identification: %s games checked, %s linked", len(games), saved
        )
        return {"status": "completed", **report, "saved": saved, "dry_run": dry_run}
    finally:
        await igdb.close()
