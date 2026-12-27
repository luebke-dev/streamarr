"""Movie identity must hold before a release can make a film downloadable."""

from unittest.mock import AsyncMock

from sqlalchemy import select

from streamarr.modules.acquisition.services.release_search import ReleaseSearchService
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.indexers.services.indexer import IndexerService
from streamarr.modules.libraries.services.catalog_availability import browse_sources
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.playback.queries import release_flags


async def test_wrong_installments_do_not_prevent_later_search(
    db_session, client, user_headers, monkeypatch
):
    movie = MediaItem(
        media_type=MediaType.MOVIES,
        title="Die lange Reise 3",
        original_title="The Long Journey 3",
        external_ids=[
            MediaExternalId(
                provider="tmdb", external_id="123", media_type=MediaType.MOVIES
            )
        ],
    )
    db_session.add(movie)
    db_session.add(
        Downloader(
            type="usenet_downloader", label="Usenet", host="https://example.invalid"
        )
    )
    await db_session.commit()
    url = f"/api/media/{movie.guid}/availability"

    async def availability():
        result = await client.get(url, headers=user_headers)
        assert result.status_code == 200
        return result.json()["status"]

    async def in_catalog(category):
        sources = await browse_sources(db_session, None, category)
        return await db_session.scalar(
            select(MediaItem.guid).where(
                MediaItem.guid == movie.guid, sources.condition()
            )
        )

    search = AsyncMock(
        return_value=[
            {"title": name, "link": "https://example.invalid/release"}
            for name in ("Die.Lange.Reise.2010.1080p", "Die.Lange.Reise.2.2013.720p")
        ]
    )
    monkeypatch.setattr(IndexerService, "search_movies", search)
    notify = AsyncMock()
    monkeypatch.setattr(
        "streamarr.modules.acquisition.services.availability_requests.notify_matches",
        notify,
    )
    service = ReleaseSearchService(db_session)
    monkeypatch.setattr(service, "_publish_releases_updated", AsyncMock())
    await service.search_and_store_releases(str(movie.guid))
    assert await release_flags(db_session, movie.guid) == (False, False)
    assert await availability() == "unavailable"
    assert await in_catalog(None) is None
    assert await in_catalog("MOVIES") is None
    notify.assert_not_awaited()

    # An old hit marked as a different installment keeps its audit trail,
    # but must neither restore availability nor suppress the next search.
    old = MediaRelease(
        media_item_guid=movie.guid,
        title=search.return_value[0]["title"],
        links=[MediaReleaseLink(link="https://example.invalid/old", link_type="nzb")],
        blacklisted_reason="Different movie installment",
    )
    db_session.add(old)
    await db_session.commit()
    db_session.expire(movie, ["releases"])
    assert await availability() == "unavailable"
    assert await in_catalog(None) is None
    assert await in_catalog("MOVIES") is None

    correct = "The.Long.Journey.III.2025.1080p"
    search.return_value.append(
        {"title": correct, "link": "https://example.invalid/right"}
    )
    await service.search_and_store_releases(str(movie.guid))
    assert search.await_count == 2
    assert await release_flags(db_session, movie.guid) == (True, True)
    assert await availability() == "downloadable"
    assert await in_catalog(None) == movie.guid
    assert await in_catalog("MOVIES") == movie.guid
    saved = await db_session.scalars(
        select(MediaRelease).where(MediaRelease.media_item_guid == movie.guid)
    )
    assert {row.title: row.blacklisted_reason for row in saved} == {
        old.title: "Different movie installment",
        correct: None,
    }
    notify.assert_awaited_once()
