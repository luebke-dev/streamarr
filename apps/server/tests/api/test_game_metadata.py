"""Game metadata editing uses the same protections as scheduled refreshes."""

from datetime import datetime
from unittest.mock import AsyncMock

from streamarr.integrations.igdb.provider import IGDB
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.metadata.services.metadata_refresh import MetadataService

GAME = {
    "id": 123,
    "name": "Game",
    "summary": "IGDB description",
    "cover": {"image_id": "cover"},
    "screenshots": [{"image_id": "bg"}],
    "first_release_date": 946684800,
}


async def test_game_editor_guards_and_releases_fields_independently(
    db_session, client, admin_headers, user_headers
):
    media = MediaService(db_session)
    item = await media.create_media_item(
        MediaType.GAMES,
        "Edited title",
        description="Source text",
        extra_data={"locked_fields": ["min_age", "content_rating"]},
    )
    await media.add_external_id(item.guid, "igdb", "123")
    url = f"/api/media/{item.guid}"
    edit = url + "/metadata/manual"
    data = {
        "description": "Manual",
        "release_date": "2012-09-10",
        "field_locks": {"backdrop_path": True},
    }
    assert (await client.put(edit, json=data, headers=user_headers)).status_code == 403
    for bad in ({"min_age": False}, {"description": "false"}, {"coordinator": True}):
        response = await client.put(
            edit, json={"field_locks": bad}, headers=admin_headers
        )
        assert response.status_code == 422
    response = await client.put(edit, json=data, headers=admin_headers)
    assert response.status_code == 200, response.text
    custom = "https://example.invalid/own.jpg"
    response = await client.put(
        url + "/images/poster", json={"path": custom}, headers=admin_headers
    )
    assert response.status_code == 200
    detail = await client.get(edit, headers=admin_headers)
    fields = {f["key"]: f for f in detail.json()["fields"]}
    assert fields["description"]["value"] == "Manual"
    assert {key for key, field in fields.items() if field["locked"]} == {
        "backdrop_path",
        "description",
        "poster_path",
        "release_date",
    }
    assert (await client.get(edit, headers=user_headers)).status_code == 403
    provider = IGDB("id", "secret", client=AsyncMock())
    provider.get_game_details = AsyncMock(return_value=GAME)
    service = MetadataService(db_session)
    current = await service.refresh(item.guid, provider, "123")
    assert current.description == "Manual"
    assert current.poster_path == custom
    assert current.backdrop_path is None
    assert current.release_date == datetime(2012, 9, 10)

    response = await client.put(
        edit,
        headers=admin_headers,
        json={"field_locks": {"description": False, "poster_path": False}},
    )
    assert response.status_code == 200
    assert response.json()["poster_path"] == custom
    current = await service.refresh(item.guid, provider, "123")
    assert current.description == "IGDB description"
    assert current.poster_path.endswith("/cover.jpg")
    assert current.backdrop_path is None
    assert current.release_date == datetime(2012, 9, 10)
    assert set(current.extra_data["locked_fields"]) == {
        "min_age",
        "content_rating",
        "backdrop_path",
        "release_date",
    }


def test_game_description_favors_the_story_over_the_catalog_summary():
    assert IGDB.normalize_game({**GAME, "storyline": " Story "}).description == "Story"
    assert (
        IGDB.normalize_game({**GAME, "storyline": " "}).description == GAME["summary"]
    )
    assert IGDB.normalize_game({"storyline": " ", "summary": " "}).description is None


async def test_game_refresh_preserves_manual_story_and_modes_only(
    db_session, client, admin_headers
):
    item = await MediaService(db_session).create_media_item(
        MediaType.GAMES, "RPG", extra_data={"game_modes": [{"id": 9, "name": "Co-op"}]}
    )
    await MediaService(db_session).add_external_id(item.guid, "igdb", "123")
    url = f"/api/media/{item.guid}/metadata/manual"
    patch = {
        "description": "Manual story",
        "attributes": {"game_modes": ["Co-op", "Solo"]},
    }
    assert (await client.put(url, headers=admin_headers, json=patch)).status_code == 200
    provider = IGDB("id", "secret", client=AsyncMock())
    provider.get_game_details = AsyncMock(
        return_value={
            **GAME,
            "storyline": "From IGDB",
            "game_modes": [{"name": "Online"}],
            "themes": [{"id": 2, "name": "Fantasy"}],
        }
    )
    service = MetadataService(db_session)
    item = await service.refresh(item.guid, provider, "123")
    assert item.description == "Manual story"
    assert item.extra_data["summary"] == "IGDB description"
    assert item.extra_data["themes"] == [{"id": 2, "name": "Fantasy"}]
    assert item.extra_data["game_modes"] == [
        {"id": 9, "name": "Co-op"},
        {"name": "Solo"},
    ]
