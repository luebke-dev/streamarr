"""DB-bound integration tests for SmartCollectionService.

These use the in-memory SQLite ``db_session`` fixture from conftest.py
plus a stub builder so we don't hit any external API. They are the
"phase J" smoke tests: they verify the full pipeline
(builder → resolver → filters → ListService.replace_items) actually
populates a List row.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from streamarr.modules.metadata.providers.list_sources import (
    ExternalRef,
    ListSourceMediaType,
)
from streamarr.modules.collections.models.list import List as ListModel, ListItem
from streamarr.modules.media.models.media import MediaExternalId, MediaItem
from streamarr.modules.collections.models.smart_collection import (
    SmartCollectionMediaType,
    SmartCollectionRule,
    SmartCollectionRun,
    SmartCollectionRunStatus,
    SmartCollectionSyncMode,
)
from streamarr.modules.collections.smart import SmartCollectionService
from streamarr.modules.collections.smart.builders.base import (
    BuildResult,
    SmartCollectionBuilder,
)


class _StubBuilder(SmartCollectionBuilder):
    """In-memory builder that returns a fixed list of refs."""

    def __init__(self, refs: list[ExternalRef], type_: str = "stub") -> None:
        self.type = type_
        self._refs = refs

    async def fetch(self, config, *, media_type, limit, db) -> BuildResult:  # noqa: ARG002
        return BuildResult(refs=list(self._refs), debug={"stub": True})


def _stub_factory(refs):
    return lambda builder_type, api_keys=None: _StubBuilder(refs)  # noqa: ARG005


@pytest.mark.asyncio
async def test_full_run_populates_list(db_session, monkeypatch):
    """End-to-end: create rule + media item → run → list has the item."""

    # 1. Seed a MediaItem with an external TMDb id 42.
    item = MediaItem(
        guid=uuid.uuid4(),
        media_type="MOVIES",
        title="The Stub",
        release_date=datetime(2020, 1, 1, tzinfo=UTC),
    )
    db_session.add(item)
    await db_session.flush()
    db_session.add(
        MediaExternalId(
            media_item_guid=item.guid,
            provider="tmdb",
            external_id="42",
        )
    )

    # 2. Create a smart-collection rule pointing at a stub builder.
    rule = SmartCollectionRule(
        guid=uuid.uuid4(),
        name="Test rule",
        media_type=SmartCollectionMediaType.MOVIE,
        builder_type="stub",
        builder_config={},
        filters={},
        sync_mode=SmartCollectionSyncMode.SYNC,
        item_limit=20,
        schedule_cron="0 6 * * *",
        enabled=True,
    )
    db_session.add(rule)
    await db_session.commit()

    # 3. Patch build_builder to hand back our stub.
    refs = [
        ExternalRef(
            provider="tmdb",
            external_id="42",
            media_type=ListSourceMediaType.MOVIE,
            title="The Stub",
            year=2020,
        )
    ]
    monkeypatch.setattr(
        "streamarr.modules.collections.smart.service.build_builder",
        _stub_factory(refs),
    )

    # 4. Run the service.
    service = SmartCollectionService(db_session)
    result = await service.run(rule.guid)

    # 5. Verify outcome.
    assert result.status == SmartCollectionRunStatus.SUCCESS, result.error
    assert result.items_fetched == 1
    assert result.items_resolved == 1
    assert result.items_added == 1

    # Rule got a list_guid pointing at a freshly-created List.
    await db_session.refresh(rule)
    assert rule.list_guid is not None
    target_list = await db_session.get(ListModel, rule.list_guid)
    assert target_list is not None
    assert target_list.name == "Test rule"
    assert target_list.update_source == f"smart:{rule.guid}"

    # And the ListItem references our MediaItem.
    items = (
        await db_session.execute(
            ListItem.__table__.select().where(
                ListItem.list_guid == rule.list_guid
            )
        )
    ).all()
    assert len(items) == 1
    assert items[0].item_guid == item.guid

    # Run row recorded the metrics.
    runs = (
        await db_session.execute(
            SmartCollectionRun.__table__.select().where(
                SmartCollectionRun.rule_guid == rule.guid
            )
        )
    ).all()
    assert len(runs) == 1
    assert runs[0].status == "SUCCESS"
    assert runs[0].items_added == 1


@pytest.mark.asyncio
async def test_filter_drops_low_rating(db_session, monkeypatch):
    """Filter DSL must screen out items that don't meet ``min_rating``."""
    item = MediaItem(
        guid=uuid.uuid4(),
        media_type="MOVIES",
        title="Low rated",
        release_date=datetime(2021, 1, 1, tzinfo=UTC),
    )
    db_session.add(item)
    await db_session.flush()
    db_session.add(
        MediaExternalId(
            media_item_guid=item.guid, provider="tmdb", external_id="99"
        )
    )

    rule = SmartCollectionRule(
        guid=uuid.uuid4(),
        name="Min rating 9",
        media_type=SmartCollectionMediaType.MOVIE,
        builder_type="stub",
        builder_config={},
        filters={"min_rating": 9.0},
        sync_mode=SmartCollectionSyncMode.SYNC,
        item_limit=20,
        schedule_cron="0 6 * * *",
        enabled=True,
    )
    db_session.add(rule)
    await db_session.commit()

    refs = [
        ExternalRef(
            provider="tmdb",
            external_id="99",
            media_type=ListSourceMediaType.MOVIE,
            title="Low rated",
            year=2021,
            extra={"vote_average": 6.5},
        )
    ]
    monkeypatch.setattr(
        "streamarr.modules.collections.smart.service.build_builder",
        _stub_factory(refs),
    )

    service = SmartCollectionService(db_session)
    result = await service.run(rule.guid)
    assert result.status == SmartCollectionRunStatus.SUCCESS
    # Item was fetched and resolved but filtered out by min_rating
    assert result.items_resolved == 1
    assert result.items_filtered == 0
    assert result.items_added == 0


@pytest.mark.asyncio
async def test_unresolved_refs_dont_break_run(db_session, monkeypatch):
    """A ref for an unknown external_id is reported as unresolved, not fatal."""
    rule = SmartCollectionRule(
        guid=uuid.uuid4(),
        name="No matching item",
        media_type=SmartCollectionMediaType.MOVIE,
        builder_type="stub",
        builder_config={},
        filters={},
        sync_mode=SmartCollectionSyncMode.SYNC,
        item_limit=20,
        schedule_cron="0 6 * * *",
        enabled=True,
    )
    db_session.add(rule)
    await db_session.commit()

    refs = [
        ExternalRef(
            provider="tmdb",
            external_id="does-not-exist",
            media_type=ListSourceMediaType.MOVIE,
        )
    ]
    monkeypatch.setattr(
        "streamarr.modules.collections.smart.service.build_builder",
        _stub_factory(refs),
    )

    service = SmartCollectionService(db_session)
    result = await service.run(rule.guid)
    assert result.status == SmartCollectionRunStatus.SUCCESS
    assert result.items_fetched == 1
    assert result.items_resolved == 0
    assert result.items_unresolved == 1
    assert result.items_added == 0


@pytest.mark.asyncio
async def test_fallback_batches_pairs_and_preserves_ambiguity(db_session, monkeypatch):
    from unittest.mock import AsyncMock

    from streamarr.modules.collections.smart import resolver

    movie = ListSourceMediaType.MOVIE

    def film(name, year):
        return MediaItem(
            media_type="MOVIES", title=name, release_date=datetime(year, 1, 1, tzinfo=UTC)
        )

    first, second = film("First", 2021), film("Second", 2023)
    db_session.add_all([first, second, film("Same", 2020), film("Same", 2020)])
    await db_session.commit()
    refs = [
        ExternalRef("tmdb", str(i), movie, title=title, year=year)
        for i, (title, year) in enumerate(
            [("second", 2023), ("Same", 2020), ("FIRST", 2021), ("First", 2023), ("missing", None)]
        )
    ]
    execute = AsyncMock(wraps=db_session.execute)
    monkeypatch.setattr(db_session, "execute", execute)
    lookup = resolver.RefResolver(db_session)
    result = await lookup.resolve(refs, media_type=movie)
    assert result.resolved == [(refs[0], second), (refs[2], first)]
    assert result.unresolved == [refs[1], refs[3], refs[4]]
    # One provider query plus one title/year query, independent of the number of misses.
    assert execute.await_count == 2
    monkeypatch.setattr(resolver, "_BATCH_SIZE", 2)
    assert await lookup.resolve(refs, media_type=movie) == result


@pytest.mark.asyncio
async def test_local_and_direct_matches_precede_fallback(db_session):
    from streamarr.modules.collections.smart.resolver import RefResolver

    movie = ListSourceMediaType.MOVIE
    item = MediaItem(media_type="MOVIES", title="Example", release_date=datetime(2011, 1, 1, tzinfo=UTC))
    db_session.add(item)
    await db_session.flush()
    db_session.add(MediaExternalId(media_item_guid=item.guid, provider="tmdb", external_id="123"))
    await db_session.commit()
    local = ExternalRef("local", str(item.guid), movie)
    direct = ExternalRef("tmdb", "123", movie)
    fallback = ExternalRef("tmdb", "unknown", movie, title="Example", year=2011)
    lookup = RefResolver(db_session)
    result = await lookup.resolve([fallback, direct], media_type=movie)
    assert result.resolved == [(direct, item)] and result.unresolved == [fallback]
    result = await lookup.resolve([direct, local], media_type=movie)
    assert result.resolved == [(local, item)] and result.unresolved == [direct]
    strict = RefResolver(db_session, enable_title_year_fallback=False)
    assert (await strict.resolve([fallback], media_type=movie)).unresolved == [fallback]


@pytest.mark.asyncio
async def test_local_refs_preserve_list_order_across_batches(db_session, monkeypatch):
    from streamarr.modules.collections.smart import resolver

    monkeypatch.setattr(resolver, "_BATCH_SIZE", 2)
    items = [MediaItem(media_type="MOVIES", title=str(i)) for i in range(3)]
    db_session.add_all(items)
    await db_session.commit()
    movie = ListSourceMediaType.MOVIE
    refs = [ExternalRef("local", str(item.guid), movie) for item in reversed(items)]
    missing = ExternalRef("local", str(uuid.uuid4()), movie)
    result = await resolver.RefResolver(db_session).resolve([*refs, missing], media_type=movie)
    assert result.resolved == list(zip(refs, reversed(items), strict=True))
    assert result.unresolved == [missing]
