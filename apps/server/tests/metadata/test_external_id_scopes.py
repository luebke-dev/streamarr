"""Provider identity must survive both scan/import orders and mixed filmographies."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.libraries.services.library_scanner import LibraryScanner
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.person import PersonService
from streamarr.modules.metadata import tasks
from streamarr.modules.metadata.services.metadata_refresh import MetadataService
from tests.metadata.tmdb_stub import tmdb_stub

pytestmark = pytest.mark.asyncio


def title(db, kind, number, provider="tmdb"):
    item = MediaItem(title=kind.value, media_type=kind)
    db.add(MediaExternalId(media_item=item, provider=provider, external_id=number))
    return item


async def test_scanner_allows_shared_numbers_but_only_within_the_right_type(db_session):
    scanner = LibraryScanner(db_session)
    for kind in (MediaType.SHOWS, MediaType.SEASONS, MediaType.EPISODES):
        title(db_session, kind, "42")
    movie = MediaItem(title="Local", media_type=MediaType.MOVIES)
    other = MediaItem(title="Other", media_type=MediaType.MOVIES)
    db_session.add_all([movie, other])
    await db_session.flush()
    ids = {"tmdb": "42"}
    assert await scanner._attach_provider_ids(movie, ids)
    assert not await scanner._attach_provider_ids(other, ids)
    assert await scanner._by_provider_ids(MediaType.MOVIES, ids) is movie
    assert not await scanner._attach_provider_ids(movie, {"tmdb": "99"})
    assert len((await db_session.scalars(select(MediaExternalId))).all()) == 4


@pytest.mark.parametrize(
    ("provider", "second_type"),
    [("tmdb", MediaType.MOVIES), ("imdb", MediaType.SHOWS)],
)
async def test_other_provider_and_same_type_collisions_stay_blocked(
    db_session, provider, second_type
):
    title(db_session, MediaType.MOVIES, "42", provider)
    await db_session.commit()
    title(db_session, second_type, "42", provider)
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_import_reuses_local_movie_by_imdb_and_preserves_playable_item(
    db_session,
):
    local = title(db_session, MediaType.MOVIES, "tt0000604", "imdb")
    local.title = "Original"
    local.availability_status = AvailabilityStatus.AVAILABLE
    local.extra_data = {"locked_fields": ["description"]}
    local.monitored = True
    await db_session.flush()
    file = MediaFile(media_item_guid=local.guid, file_path="/a.mkv", file_name="a.mkv")
    db_session.add(file)
    await db_session.commit()
    api = tmdb_stub()
    api.get_movie_details.return_value = {
        "id": 604,
        "title": "Übersetzung",
        "imdb_id": "tt0000604",
        "overview": "Private lock",
        "poster_path": "/poster.jpg",
        "credits": {"cast": [{"id": 3, "name": "Actor"}]},
    }
    service = MetadataService(db_session)
    for _ in range(2):
        result = await service.import_media(api, "604", "tmdb", MediaType.MOVIES)
        assert result.item.guid == local.guid and not result.created
        await db_session.commit()
    assert local.availability_status == AvailabilityStatus.AVAILABLE
    assert local.title == "Original" and local.monitored and local.description is None
    assert local.poster_path == "/poster.jpg"
    assert (await db_session.scalars(select(MediaItem))).one() is local
    assert (
        await db_session.scalars(select(MediaFile))
    ).one().media_item_guid == local.guid
    assert sorted(await db_session.scalars(select(MediaExternalId.provider))) == [
        "imdb",
        "tmdb",
    ]
    assert len(await PersonService(db_session).get_cast_for_media(local.guid)) == 1
    api.get_movie_details.assert_awaited_once()


async def test_filmography_keeps_movie_and_series_with_same_id(db_session, monkeypatch):
    title(db_session, MediaType.SHOWS, "9")
    title(db_session, MediaType.EPISODES, "42")
    await db_session.commit()
    api = tmdb_stub()
    api.get_person_details = AsyncMock(return_value=None)
    api.get_person_combined_credits = AsyncMock(
        return_value={
            "cast": [
                {"id": 9, "media_type": "movie"},
                {"id": 9, "media_type": "tv"},
                {"id": 42, "media_type": "tv"},
            ],
            "crew": [{"id": 9, "media_type": "movie"}],
        }
    )
    monkeypatch.setattr(
        "streamarr.integrations.tmdb.provider.TMDB", lambda **kwargs: api
    )
    monkeypatch.setattr(
        LibraryService, "get_library_by_type", AsyncMock(return_value=True)
    )
    movie, show = AsyncMock(), AsyncMock()
    monkeypatch.setattr(tasks.import_movie, "kiq", movie)
    monkeypatch.setattr(tasks.import_show, "kiq", show)
    stats = await PersonService(db_session).import_person_filmography(
        SimpleNamespace(tmdb_id=1, name="Actor"), "test"
    )
    assert stats["already_exists"] == 1
    movie.assert_awaited_once_with(9)
    show.assert_awaited_once_with(42)
