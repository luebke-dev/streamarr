"""One age policy for profiles, browsing, direct requests and shared screens."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import aliased

from streamarr.modules.libraries.services.catalog_availability import catalog_condition
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.media.services.media_access import can_read_media, visible_items

from .test_media_api import _create_media_item


async def test_profile_only_displays_the_limit(
    client, db_session, test_user, user_headers, admin_headers
):
    profile = f"/api/users/{test_user.guid}"
    url = f"{profile}/parental-control"
    for age in (12, 0, None):
        payload = {"parental_max_age": age}
        saved = await client.put(url, headers=admin_headers, json=payload)
        assert saved.status_code == 200 and saved.json() == payload
        for path in ("/api/auth/me", profile):
            assert (await client.get(path, headers=user_headers)).json()[
                "parental_max_age"
            ] == age
        assert (await client.get("/api/auth/status", headers=user_headers)).json()[
            "user"
        ]["parental_max_age"] == age
        for path in ("/api/users/me/parental-control", url):
            for attempt in (0, 18, None):
                response = await client.put(
                    path, headers=user_headers, json={"parental_max_age": attempt}
                )
                assert response.status_code in {403, 404, 405, 422}
        await client.put(
            profile,
            headers=user_headers,
            json={"parental_max_age": 21, "is_superuser": True},
        )
        await db_session.refresh(test_user)
        assert test_user.parental_max_age == age and not test_user.is_superuser


async def test_unset_is_not_a_request_to_remove_a_limit(
    client, db_session, test_user, test_superuser, admin_headers
):
    test_user.parental_max_age = 6
    await db_session.commit()
    for payload in (
        {},
        {"parental_max_age": -1},
        {"parental_max_age": 22},
        {"parental_max_age": False},
    ):
        resp = await client.put(
            f"/api/users/{test_user.guid}/parental-control",
            headers=admin_headers,
            json=payload,
        )
        assert resp.status_code == 422
    await db_session.refresh(test_user)
    assert test_user.parental_max_age == 6
    resp = await client.put(
        f"/api/users/{test_superuser.guid}/parental-control",
        headers=admin_headers,
        json={"parental_max_age": 6},
    )
    assert resp.status_code == 400


@pytest.mark.parametrize("old_types", [False, True])
async def test_unrated_children_use_the_show_unless_explicitly_rated(
    client, db_session, test_user, user_headers, old_types
):
    test_user.parental_max_age = 12
    permissions = SimpleNamespace(
        allowed_libraries=["series", "movies", "games", "music", "books"]
    )

    async def create(kind, parent=None, age=None):
        return await _create_media_item(
            db_session,
            media_type=kind,
            parent_guid=parent.guid if parent else None,
            min_age=age,
        )

    season_type = MediaType.SHOWS if old_types else MediaType.SEASONS
    episode_type = MediaType.SHOWS if old_types else MediaType.EPISODES
    show = await create(MediaType.SHOWS, age=0)
    season = await create(season_type, show)
    episode = await create(episode_type, season)
    explicit = await create(episode_type, season, 6)
    allowed = [
        show,
        season,
        episode,
        explicit,
        await create(episode_type, show),
        await create(MediaType.MOVIES, age=12),
        await create(MediaType.GAMES, age=0),
        await create(MediaType.SONGS),
        await create(MediaType.ALBUMS),
        await create(MediaType.BOOKS),
    ]
    unrated = await create(MediaType.SHOWS)
    blocked = [
        await create(episode_type, season, 18),
        await create(MediaType.MOVIES),
        await create(MediaType.GAMES),
        unrated,
        await create(season_type, unrated),
        await create(episode_type, unrated),
        await create(episode_type),
        await create(episode_type, await create(MediaType.SHOWS, age=16)),
        await create(MediaType.SONGS, age=18),
    ]
    candidates = allowed + blocked
    for target in (MediaItem, aliased(MediaItem)):
        stmt = select(target.guid).where(
            target.guid.in_([item.guid for item in candidates])
        )
        visible = await db_session.scalars(
            visible_items(stmt, test_user, permissions, model=target)
        )
        assert set(visible) == {item.guid for item in allowed}
    db_session.add_all(
        [
            MediaFile(media_item_guid=item.guid, file_path=f"/test/{item.guid}")
            for item in candidates
        ]
    )
    await db_session.flush()
    condition = await catalog_condition(db_session, test_user, permissions)
    cards = await db_session.scalars(select(MediaItem.guid).where(condition))
    assert set(cards) == {item.guid for item in allowed}
    assert all(can_read_media(test_user, permissions, item) for item in allowed)
    assert not any(can_read_media(test_user, permissions, item) for item in blocked)

    async def details(item):
        return (
            await client.get(f"/api/media/{item.guid}", headers=user_headers)
        ).status_code

    assert await details(episode) == 200
    assert await details(blocked[1]) == 404
    assert await details(blocked[0]) == 404
    show.min_age = 18
    await db_session.commit()
    await db_session.refresh(episode)
    assert await details(episode) == 404
    assert await details(explicit) == 200
    test_user.parental_max_age = None
    await db_session.commit()
    assert await details(blocked[1]) == 200


async def test_existing_favorites_lists_and_queues_follow_the_new_limit(
    client, db_session, test_user, user_headers
):
    playlist = await client.post(
        "/api/playlists",
        headers=user_headers,
        json={"name": "Shared list", "visibility": "private"},
    )
    guid = playlist.json()["guid"]
    blocked = await _create_media_item(db_session, title="Unrated movie")
    allowed = await _create_media_item(db_session, title="Family movie", min_age=6)
    for item in (blocked, allowed):
        added = await client.post(
            f"/api/playlists/{guid}/items",
            headers=user_headers,
            json={"item_type": "movie", "item_guid": str(item.guid)},
        )
        assert added.is_success
        assert (
            await client.post(
                f"/api/favorites/movies/{item.guid}", headers=user_headers
            )
        ).is_success
    test_user.parental_max_age = 12
    await db_session.commit()
    for path in (
        "/api/favorites",
        f"/api/playlists/{guid}/items?per_page=1",
        f"/api/lists/{guid}/items?per_page=1",
        f"/api/playlists/{guid}/queue",
    ):
        result = await client.get(path, headers=user_headers)
        assert result.status_code == 200, path
        assert result.json()["total"] == 1, path
        assert (
            str(blocked.guid) not in result.text and str(allowed.guid) in result.text
        ), path
    for path in (
        f"/api/lists/{guid}",
        f"/api/playlists/{guid}",
        f"/api/lists/{guid}/items/optimized",
    ):
        result = await client.get(path, headers=user_headers)
        assert result.status_code == 200, path
        assert (
            str(blocked.guid) not in result.text and str(allowed.guid) in result.text
        ), path
        assert "parental_max_age" not in result.text
    for method, suffix in (("GET", "/status"), ("POST", "")):
        result = await client.request(
            method,
            f"/api/favorites/movies/{blocked.guid}{suffix}",
            headers=user_headers,
        )
        assert result.status_code == 404
    test_user.parental_max_age = None
    await db_session.commit()
    result = await client.get("/api/favorites", headers=user_headers)
    assert result.json()["total"] == 2


async def test_game_age_override_is_admin_only_and_survives_refresh(
    client, db_session, test_user, user_headers, admin_headers
):
    from streamarr.modules.metadata.providers.base import NormalizedMetadata
    from streamarr.modules.metadata.services.metadata_refresh import MetadataService

    game = await _create_media_item(db_session, media_type=MediaType.GAMES)
    test_user.parental_max_age = 0
    await db_session.commit()
    detail = f"/api/media/{game.guid}"
    url = f"{detail}/metadata/manual"

    async def visible():
        response = await client.get(detail, headers=user_headers)
        return response.status_code

    assert await visible() == 404
    assert (
        await client.put(url, headers=user_headers, json={"min_age": 0})
    ).status_code == 403
    for invalid in [True, -1, 25]:
        assert (
            await client.put(url, headers=admin_headers, json={"min_age": invalid})
        ).status_code == 422
    for value, expected in [(0, 200), (18, 404), (None, 404)]:
        response = await client.put(url, headers=admin_headers, json={"min_age": value})
        assert response.status_code == 200
        assert response.json()["min_age"] == value
        assert await visible() == expected
        await db_session.refresh(game)
        MetadataService._apply_normalized(
            game, NormalizedMetadata(min_age=6, content_rating="USK 6")
        )
        assert game.min_age == (6 if value is None else value)
        assert game.content_rating == ("USK 6" if value is None else None)
        await db_session.rollback()
        await db_session.refresh(game)
