"""IGDB links should neither create duplicate games nor change local launch data."""

import uuid
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from streamarr.integrations.igdb import catalog
from streamarr.integrations.igdb.provider import IGDB, IGDBUnavailable
from streamarr.modules.media.models.media import MediaExternalId, MediaItem, MediaType
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.metadata.jobs.game_identification import _snapshot, apply_links
from streamarr.modules.metadata.services.game_match import LocalGame, resolve
from streamarr.modules.metadata.services.metadata_refresh import MetadataService

pytestmark = pytest.mark.asyncio

GAME = {
    "id": 123,
    "name": "The Example 2",
    "slug": "the-example-2",
    "platforms": [19, 58],
    "first_release_date": 946684800,
    "summary": "IGDB description",
    "cover": {"image_id": "cover"},
    "screenshots": [{"image_id": "image"}],
    "genres": [{"name": "Puzzle"}],
    "age_ratings": [
        {"organization": {"name": "USK"}, "rating_category": {"rating": "USK_6"}}
    ],
    "alternative_names": [{"name": "Example Two"}],
}


def local(name="The Example 2", platform="snes", year=None, steam=None):
    return LocalGame(uuid.uuid4(), name, year, frozenset([platform]), steam)


async def test_game_import_saves_first_release_date_and_canonical_link(db_session):
    igdb = IGDB("id", "secret", client=AsyncMock())
    igdb.get_game_details = AsyncMock(
        return_value={**GAME, "platforms": [{"name": "Super Nintendo", "id": 19}]}
    )
    service = MetadataService(db_session)
    result = await service.import_media(igdb, "123", "igdb", MediaType.GAMES)
    await db_session.commit()
    assert result.created
    stored = await MediaService(db_session).get_by_external_id(
        "igdb", "123", MediaType.GAMES
    )
    await db_session.refresh(stored)
    assert stored.release_date == datetime(2000, 1, 1)
    assert stored.content_rating == "USK 6"
    assert stored.extra_data["slug"] == "the-example-2"
    assert not (
        await service.import_media(igdb, "123", "igdb", MediaType.GAMES)
    ).created
    igdb.get_game_details.assert_awaited_once()


async def test_links_fill_gaps_respect_locks_and_do_not_create_games(db_session):
    db = db_session
    service = MediaService(db)
    config = {
        "coordinator": {"profile": "retro", "app_ref": "private"},
        "locked_fields": ["description"],
    }
    game = await service.create_media_item(
        MediaType.GAMES, "Example Two", poster_path="user-cover", extra_data=config
    )
    await service.set_platforms(game.guid, [{"name": "Super Nintendo"}])
    candidates, existing = await _snapshot(db, [game.guid])
    assert candidates[0].platforms == {"snes"}
    assert not existing
    assert await apply_links(
        db, {game.guid: GAME}, expected={game.guid: candidates[0]}
    ) == {game.guid}
    await db.commit()
    stored = await service.get_by_external_id(
        "igdb", "123", MediaType.GAMES, load_options=[selectinload(MediaItem.genres)]
    )
    assert stored.guid == game.guid
    assert stored.description is None and stored.poster_path == "user-cover"
    assert stored.title == "Example Two"
    assert stored.original_title == "The Example 2"
    assert stored.release_date.year == 2000
    assert stored.min_age == 6
    assert stored.extra_data["coordinator"] == config["coordinator"]
    assert stored.extra_data["igdb_slug"] == "the-example-2"
    assert [g.name for g in stored.genres] == ["Puzzle"]
    assert await apply_links(db, {stored.guid: {**GAME, "id": 222}}) == set()
    assert (await _snapshot(db, [game.guid])) == ([], {123})


async def test_linked_refresh_replaces_remote_art_and_text_but_keeps_play_settings(
    db_session,
):
    profile = {"profile": "private", "app_ref": "games/test"}
    media = MediaService(db_session)
    item = await media.create_media_item(
        MediaType.GAMES,
        "Local alias",
        description="Outdated",
        poster_path="https://example.invalid/old.jpg",
        backdrop_path="https://example.invalid/bg.jpg",
        release_date=datetime(2011, 1, 1),
        extra_data={"coordinator": profile, "locked_fields": ["release_date"]},
        min_age=16,
        content_rating="USK 16",
    )
    await media.add_external_id(item.guid, "igdb", "123")
    provider = IGDB("id", "secret", client=AsyncMock())
    provider.get_game_details = AsyncMock(return_value=GAME)
    service = MetadataService(db_session)
    refreshed = await service.refresh(item.guid, provider, "123")
    assert refreshed.title == "Local alias"
    assert refreshed.description == "IGDB description"
    assert refreshed.poster_path.endswith("/cover.jpg")
    assert refreshed.backdrop_path.endswith("/image.jpg")
    assert refreshed.release_date == datetime(2011, 1, 1)
    assert refreshed.min_age == 16 and refreshed.content_rating == "USK 16"
    assert refreshed.extra_data["coordinator"] == profile
    assert refreshed.extra_data["metadata_provenance"]["poster_path"] == "remote"

    provider.get_game_details.return_value = {
        "id": 123,
        "name": "Game",
        "summary": "   ",
    }
    again = await service.refresh(item.guid, provider, "123")
    assert again.poster_path.endswith("/cover.jpg")
    assert again.backdrop_path.endswith("/image.jpg")
    assert again.description == "IGDB description"


async def test_lock_during_network_request_wins_and_wrong_game_is_never_applied(
    db_session,
):
    media = MediaService(db_session)
    item = await media.create_media_item(MediaType.GAMES, "Custom game")
    await media.add_external_id(item.guid, "igdb", "123")

    async def lookup(_game_id):
        # Simulate another transaction committing a local edit behind the identity map.
        await db_session.execute(
            update(MediaItem)
            .where(MediaItem.guid == item.guid)
            .values(description="Edited", extra_data={"locked_fields": ["description"]})
            .execution_options(synchronize_session=False)
        )
        return GAME

    provider = IGDB("id", "secret", client=AsyncMock())
    provider.get_game_details = lookup
    service = MetadataService(db_session)
    updated = await service.refresh(item.guid, provider, "123")
    assert updated.description == "Edited"
    assert updated.poster_path.endswith("/cover.jpg")
    provider.get_game_details = AsyncMock(return_value={**GAME, "id": 456})
    assert await service.refresh(item.guid, provider, "123") is None
    assert await service.refresh(item.guid, provider, "456") is None


async def test_skip_reserved_renamed_locked_and_wrong_kind(db_session):
    service = MediaService(db_session)
    existing = await service.create_media_item(MediaType.GAMES, "Existing")
    await service.add_external_id(existing.guid, "igdb", "123")
    other = await service.create_media_item(MediaType.GAMES, "Changed")
    locked = await service.create_media_item(
        MediaType.GAMES, "Lock", extra_data={"locked_fields": ["external_ids"]}
    )
    movie = await service.create_media_item(MediaType.MOVIES, "The Example 2")
    assert (
        await apply_links(
            db_session,
            {
                other.guid: GAME,
                locked.guid: {**GAME, "id": 111},
                movie.guid: {**GAME, "id": 555},
            },
        )
        == set()
    )
    assert (
        await apply_links(
            db_session,
            {other.guid: {**GAME, "id": 456}},
            expected={other.guid: local()},
        )
        == set()
    )
    assert not other.release_date
    assert list(await db_session.scalars(select(MediaExternalId.external_id))) == [
        "123"
    ]


async def test_matches_require_exact_title_platform_and_local_year(monkeypatch):
    provider = AsyncMock()
    monkeypatch.setattr(catalog, "title_candidates", AsyncMock(return_value=[GAME]))
    for game in [local("Example 2, The"), local("Example Two"), local(year=2000)]:
        found, report = await resolve(provider, [game], set())
        assert report["matched"] == 1 and found[0].verifies(GAME)
    for game in [
        local("The Example"),
        local("The Example 2+"),
        local(platform="nes"),
        local(year=2001),
    ]:
        assert not (await resolve(provider, [game], set()))[0]
    assert not (await resolve(provider, [local()], {123}))[0]
    assert not (await resolve(provider, [local(), local()], set()))[0]
    assert not (
        await resolve(
            provider,
            [
                LocalGame(
                    uuid.uuid4(), GAME["name"], None, frozenset(["snes", "nes"]), None
                )
            ],
            set(),
        )
    )[0]


async def test_main_title_wins_over_alias_and_only_one_platform_catalog_is_requested():
    games = [local("Example Two"), local(), *[local(str(i)) for i in range(18)]]
    provider = AsyncMock()
    provider.catalog_query.side_effect = [[GAME], []]
    matches, report = await resolve(provider, games, set())
    assert len(matches) == 1 and matches[0].local == games[1]
    assert report["conflicts"] == 1
    assert provider.catalog_query.await_count == 2
    assert "id>123" in provider.catalog_query.await_args.args[1]


async def test_steam_edition_with_exact_title_wins_over_base_game(monkeypatch):
    provider = AsyncMock()
    edition = {**GAME, "version_parent": 112, "platforms": [6]}
    provider.catalog_query.side_effect = [
        [{"id": 89, "game": 112, "uid": "456", "external_game_source": 1}],
        [],
    ]
    monkeypatch.setattr(catalog, "title_candidates", AsyncMock(return_value=[edition]))
    matches, _ = await resolve(
        provider, [local(platform="pc", steam="456", year=1999)], set()
    )
    assert matches[0].igdb_id == 123 and matches[0].verifies(edition)


async def test_ambiguous_malformed_or_partial_catalog_does_not_assign(monkeypatch):
    provider = AsyncMock()
    provider.catalog_query.side_effect = [[GAME], [GAME]]
    with pytest.raises(IGDBUnavailable):
        await resolve(provider, [local() for _ in range(20)], set())
    search = AsyncMock(return_value=[GAME, {**GAME, "id": 456}])
    monkeypatch.setattr(catalog, "title_candidates", search)
    assert not (await resolve(provider, [local()], set()))[0]
    search.reset_mock()
    await resolve(
        provider,
        [
            local("/private/game.sfc"),
            local("https://example.org/a"),
            local("someone@example.org"),
        ],
        set(),
    )
    search.assert_not_awaited()
