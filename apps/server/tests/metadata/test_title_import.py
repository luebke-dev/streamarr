"""Integration checks for all TMDB title entry points, with only HTTP and the broker stubbed."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from streamarr.modules.artwork.jobs import poster_metadata as warmup
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.services.library_imports import LibraryImportService
from streamarr.modules.media.models.media import MediaExternalId, MediaItem, MediaType
from streamarr.modules.media.models.person import MediaCast, Person
from streamarr.modules.media.services.person import PersonService
from streamarr.modules.metadata import tasks
from streamarr.modules.metadata.services.metadata_refresh import MetadataService
from streamarr.modules.search.services.search import SearchService
from tests.metadata.tmdb_stub import tmdb_stub

pytestmark = pytest.mark.asyncio


def local_sessions(db):
    @asynccontextmanager
    async def session():
        yield db

    return SimpleNamespace(session=session)


@pytest.mark.parametrize("entry", ["search", "manual", "trending", "worker"])
@pytest.mark.parametrize("kind", [MediaType.MOVIES, MediaType.SHOWS])
async def test_every_title_import_saves_the_same_cast(
    entry, kind, db_session, monkeypatch
):
    show = kind == MediaType.SHOWS
    now = datetime.now(UTC)
    library = Library(
        name="Titles",
        type=kind.value,
        plugin_id=kind.value.lower(),
        path="/media",
        enabled=True,
        created_at=now,
        updated_at=now,
    )
    db_session.add(library)
    await db_session.commit()
    api = tmdb_stub()
    actor = {"id": 101, "name": "First actor", "profile_path": "/actor.jpg"}
    if show:
        actor["roles"] = [{"character": "Hero"}]
    else:
        actor["character"] = "Hero"
    details = {
        "id": 321,
        "name" if show else "title": "Feature",
        "aggregate_credits" if show else "credits": {
            "cast": [actor],
            "crew": [{"id": 101, "name": "First actor", "job": "Director"}],
        },
        "external_ids": {"imdb_id": "tt0000321"},
        "genres": [{"id": 35, "name": "Comedy"}],
    }
    get_details = api.get_show_details if show else api.get_movie_details
    get_details.return_value = details
    service = LibraryImportService(db_session)
    monkeypatch.setattr(service, "_metadata_plugin", AsyncMock(return_value=api))
    if entry == "manual":
        await service.import_by_external_id(library.guid, "321")
    elif entry == "trending":
        trending = api.get_trending_shows if show else api.get_trending_movies
        trending.return_value = {"results": [{"id": 321, "title": "Feature"}]}
        result = await service.import_trending_items(library.guid)
        assert result["imported_count"] == 1
    elif entry == "worker":
        monkeypatch.setattr(tasks, "sessionmanager", local_sessions(db_session))
        monkeypatch.setattr(tasks, "TMDB", lambda **kwargs: api)
        monkeypatch.setattr(tasks, "get_tmdb_api_key", AsyncMock(return_value="test"))
        monkeypatch.setattr(tasks, "_notify_import", AsyncMock())
        monkeypatch.setattr(tasks, "_queue_overlay_render", AsyncMock())
        monkeypatch.setattr(MetadataService, "_refresh_translations", AsyncMock())
        await tasks._import_tmdb(321, kind)
    else:
        search = SearchService(db_session)
        monkeypatch.setattr(search, "_get_tmdb_client", AsyncMock(return_value=api))
        monkeypatch.setattr(
            search, "_acquire_import_lock", AsyncMock(return_value=True)
        )
        monkeypatch.setattr(search, "_queue_show_import", AsyncMock())
        imported = await search.get_or_import_item(
            tmdb_id=321, media_type_str=kind.value
        )
        assert imported
        assert search._queue_show_import.await_count == int(show)

    title = (await db_session.scalars(select(MediaItem))).one()
    assert title.media_type == kind
    assert title.title == "Feature"
    assert not ({"credits", "aggregate_credits"} & title.extra_data.keys())
    assert set(await db_session.scalars(select(MediaExternalId.external_id))) == {
        "321",
        "tt0000321",
    }
    assert (await service.import_by_external_id(library.guid, "321")).already_existed
    get_details.assert_awaited_once()
    people = (await db_session.scalars(select(Person))).all()
    assert len(people) == 1
    assert people[0].profile_path == "/actor.jpg"
    cast = await PersonService(db_session).get_cast_for_media(title.guid)
    assert [(entry.job, entry.character) for entry in cast] == [
        ("Actor", "Hero"),
        ("Director", None),
    ]


async def test_import_defers_and_fills_season_tree_once(db_session):
    api = tmdb_stub()
    api.get_show_details.return_value = {
        "id": 1,
        "name": "Show",
        "seasons": [{"season_number": 1}],
        "aggregate_credits": {"cast": [{"id": 3, "name": "Actor"}]},
    }
    api.get_show_season.return_value = {
        "id": 42,
        "name": "First",
        "season_number": 1,
        "episodes": [{"id": 42, "episode_number": 1, "name": "Episode"}],
    }
    api.get_movie_details.return_value = {"id": 42, "title": "Movie"}
    service = MetadataService(db_session)
    await service.import_media(api, "42", "tmdb", MediaType.MOVIES)
    result = await service.import_media(
        api, "1", "tmdb", MediaType.SHOWS, include_seasons=False
    )
    assert result.created and result.episodes == result.seasons == 0
    api.get_show_season.assert_not_awaited()
    result = await service.import_media(api, "1", "tmdb", MediaType.SHOWS)
    assert not result.created and result.episodes == result.seasons == 1
    repeat = await service.import_media(api, "1", "tmdb", MediaType.SHOWS)
    assert not repeat.created and repeat.episodes == repeat.seasons == 0
    api.get_show_season.assert_awaited_once()
    assert set(
        await db_session.scalars(
            select(MediaExternalId.provider).where(MediaExternalId.external_id == "42")
        )
    ) == {"tmdb", "tmdb_episode", "tmdb_season"}
    assert len((await db_session.scalars(select(MediaCast))).all()) == 1
    await db_session.rollback()
    assert not await db_session.scalar(select(MediaItem.guid))


@pytest.mark.parametrize("kind", [MediaType.MOVIES, MediaType.SHOWS])
async def test_cast_only_warmup_preserves_artwork_and_manual_edits(
    kind, db_session, monkeypatch
):
    monkeypatch.setattr(warmup, "sessionmanager", local_sessions(db_session))
    title = MediaItem(
        title="Manual title",
        media_type=kind,
        min_age=0,
        poster_path="/poster.jpg",
        backdrop_path="/bg.jpg",
        extra_data={"logo_path": "/logo.png"},
    )
    db_session.add(title)
    await db_session.flush()
    external = MediaExternalId(
        media_item_guid=title.guid, provider="tmdb", external_id="66"
    )
    db_session.add(external)
    await db_session.commit()
    row = (await db_session.execute(warmup.candidates())).one()
    assert row.needs_cast and not row.needs_artwork
    api = tmdb_stub()
    api._request = AsyncMock(
        return_value={"id": 7, "cast": [{"id": 3, "name": "Actor"}]}
    )
    assert not await warmup.fetch_missing(api, row)
    api._request.return_value["id"] = 66
    values = await warmup.fetch_missing(api, row)
    endpoint = (
        "movie/66/credits" if kind == MediaType.MOVIES else "tv/66/aggregate_credits"
    )
    api._request.assert_awaited_with(endpoint=endpoint)
    external.external_id = "77"
    await db_session.commit()
    assert not await warmup.store_missing(row, values)
    external.external_id = "66"
    title.extra_data = {**title.extra_data, "locked_fields": ["cast"]}
    await db_session.commit()
    assert not await warmup.store_missing(row, values)
    title.extra_data = {"logo_path": "/logo.png"}
    await db_session.commit()
    assert await warmup.store_missing(row, values)
    assert not await warmup.store_missing(row, values)
    assert title.title == "Manual title" and title.poster_path == "/poster.jpg"
    assert (await db_session.execute(warmup.candidates())).first() is None
    assert (await db_session.scalars(select(MediaCast))).one().job == "Actor"


async def test_completing_artwork_and_cast_takes_one_request(db_session, monkeypatch):
    monkeypatch.setattr(warmup, "sessionmanager", local_sessions(db_session))
    item = MediaItem(title="Title", media_type=MediaType.MOVIES)
    db_session.add(item)
    await db_session.flush()
    db_session.add(
        MediaExternalId(media_item_guid=item.guid, provider="tmdb", external_id="42")
    )
    await db_session.commit()
    row = (await db_session.execute(warmup.candidates())).one()
    api = tmdb_stub()
    api._request = AsyncMock(
        return_value={
            "id": 42,
            "poster_path": "/title.jpg",
            "credits": {"cast": [{"id": 1, "name": "Name"}]},
        }
    )
    values = await warmup.fetch_missing(api, row)
    assert await warmup.store_missing(row, values)
    api._request.assert_awaited_once()
    assert "credits" in api._request.await_args.kwargs["params"][
        "append_to_response"
    ].split(",")
    assert item.poster_path == "/title.jpg"
    assert (await db_session.scalars(select(MediaCast))).one().job == "Actor"
    service = PersonService(db_session)
    assert not await service.store_cast(item, {"cast": [{}, None]}, replace=True)
    assert not await service.store_cast(item, {}, replace=True)
    assert (await db_session.scalars(select(MediaCast))).one().job == "Actor"


async def test_translations_do_not_commit_the_title_independently(
    db_session, monkeypatch
):
    from streamarr.modules.metadata.models.media_translation import MediaItemTranslation

    api = tmdb_stub()
    api.get_movie_details.return_value = {"id": 42, "title": "Original"}
    api.get_translations.return_value = {"de": {"title": "Übersetzung"}}
    service = MetadataService(db_session)
    monkeypatch.setattr(
        service, "_get_configured_languages", AsyncMock(return_value=["de"])
    )
    result = await service.import_media(
        api, "42", "tmdb", MediaType.MOVIES, translations=True
    )
    assert result.created
    assert (
        await db_session.scalars(select(MediaItemTranslation))
    ).one().title == "Übersetzung"
    await db_session.rollback()
    assert not await db_session.scalar(select(MediaItem.guid))


async def test_season_refresh_keeps_legacy_external_ids(db_session):
    service = MetadataService(db_session)
    show = MediaItem(title="Show", media_type=MediaType.SHOWS)
    db_session.add(show)
    await db_session.flush()
    season = MediaItem(
        title="Season",
        parent_guid=show.guid,
        media_type=MediaType.SHOWS,
        sequence_number=1,
    )
    db_session.add(season)
    await db_session.flush()
    db_session.add(
        MediaExternalId(media_item_guid=season.guid, provider="tmdb", external_id="42")
    )
    await db_session.commit()
    api = tmdb_stub()
    api.get_show_season.return_value = {
        "id": 42,
        "season_number": 1,
        "name": "New",
        "episodes": [],
    }
    await service.refresh_season(season.guid, api, "901", 1)
    assert (await db_session.scalars(select(MediaExternalId))).one().provider == "tmdb"
    assert season.media_type == MediaType.SEASONS
