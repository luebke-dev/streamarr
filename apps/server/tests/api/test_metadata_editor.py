"""Common editor contracts across the catalog, with fake provider and scanner data."""

from unittest.mock import AsyncMock

import pytest

from streamarr.modules.automation.jobs.descriptions import now, source_key
from streamarr.modules.automation.models.assistant import DescriptionJob
from streamarr.modules.libraries.services.library_scanner import LibraryScanner
from streamarr.modules.libraries.services.music_collection import MusicCollection
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.metadata.providers.base import NormalizedMetadata
from streamarr.modules.metadata.services.metadata_refresh import MetadataService
from streamarr.modules.metadata.services.translation import TranslationService


async def fields(client, url, headers, **params):
    response = await client.get(url, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return {f["key"]: f for f in response.json()["fields"]}


@pytest.mark.parametrize(
    ("kind", "attribute", "value"),
    [
        ("MOVIES", "budget", 5000),
        ("SHOWS", "networks", ["Demo TV"]),
        ("SEASONS", "networks", ["Live TV"]),
        ("EPISODES", "production_code", "AB"),
        ("GAMES", "themes", ["Fantasy"]),
        ("ARTISTS", "country", "US"),
        ("ALBUMS", "release_type", "EP"),
        ("SONGS", "album_artist", "Band"),
        ("AUTHORS", "alternate_names", ["Pen name"]),
        ("BOOKS", "number_of_pages", 234),
        ("AUDIOBOOK_CHAPTERS", "narrator", "Speaker"),
    ],
)
async def test_common_and_specific_fields(
    db_session, client, admin_headers, kind, attribute, value
):
    item = await MediaService(db_session).create_media_item(MediaType(kind), "Original")
    url = f"/api/media/{item.guid}/metadata/manual"
    patch = {
        "title": "New",
        "tagline": "Tag",
        "description": "Edited",
        "original_title": "Before",
        "release_date": "2021-12-10",
        "genres": ["Drama", "Drama", "Family"],
        "attributes": {attribute: value},
    }
    response = await client.put(url, json=patch, headers=admin_headers)
    assert response.status_code == 200, response.text
    data = await fields(client, url, admin_headers)
    assert data["release_date"]["value"] == "2021-12-10"
    assert data["title"]["value"] == "New"
    assert data[attribute]["value"] == value and data[attribute]["attribute"]
    assert sorted(data["genres"]["value"]) == ["Drama", "Family"]
    assert {k for k, f in data.items() if f["locked"]} == {
        "title",
        "original_title",
        "tagline",
        "release_date",
        "description",
        "genres",
        attribute,
    }
    assert not data.keys() & {
        "sequence_number",
        "external_ids",
        "coordinator",
        "platforms",
    }


async def test_editor_rejects_cross_type_changes_and_invalid_locks(
    db_session,
    client,
    admin_headers,
    user_headers,
):
    item = await MediaService(db_session).create_media_item(MediaType.MOVIES, "Movie")
    url = f"/api/media/{item.guid}/metadata/manual"
    for payload in [
        {"title": " "},
        {"title": None},
        {"language": "und"},
        {"language": "de", "min_age": 0},
        {"language": "de", "field_locks": {"genres": True}},
        {"field_locks": {"label": False}},
        {"genres": ["  "]},
        {"external_ids": []},
        {"attributes": {"coordinator": "x"}},
        {"attributes": {"game_modes": ["A"]}},
        {"attributes": {"networks": []}},
        {"attributes": {"budget": True}},
        {"attributes": {"runtime": -1}},
        {"attributes": {"production_companies": ["A", 2]}},
        {"attributes": {"production_companies": ["A", {"id": 2}]}},
    ]:
        resp = await client.put(url, json=payload, headers=admin_headers)
        assert resp.status_code == 422, (payload, resp.text)
    assert (
        await client.get(url + "?language=zxx", headers=admin_headers)
    ).status_code == 422
    assert (await client.get(url, headers=user_headers)).status_code == 403
    assert (
        await client.put(
            url, headers=user_headers, json={"language": "de", "title": "X"}
        )
    ).status_code == 403
    assert (await fields(client, url, admin_headers))["title"]["value"] == "Movie"


async def test_translations_are_independent_and_unlock_only_one_field(
    db_session, client, admin_headers
):
    db = db_session
    item = await MediaService(db).create_media_item(
        MediaType.MOVIES, "Original", description="Source"
    )
    url = f"/api/media/{item.guid}/metadata/manual"
    translations = TranslationService(db)
    await translations.set_translations_from_provider(
        item.guid,
        {
            "de-DE": {"description": "Anbieter", "title": "Filmtitel"},
            "en-US": {"description": "Provider"},
        },
    )
    await db.commit()
    assert (await fields(client, url, admin_headers))["description"][
        "value"
    ] == "Source"
    german = await fields(client, url, admin_headers, language="deu")
    assert set(german) == {"description", "title", "tagline"}
    assert german["description"]["value"] == "Anbieter"
    french = await fields(client, url, admin_headers, language="fr")
    assert french["description"]["value"] is None
    patch = {
        "language": "de-DE",
        "description": "Eigene Fassung",
        "field_locks": {"title": True},
    }
    assert (await client.put(url, json=patch, headers=admin_headers)).status_code == 200
    await db.refresh(item)
    assert source_key(item.description, item.extra_data, "de") is None
    assert source_key(item.description, item.extra_data, "fr")
    MetadataService._apply_normalized(
        item, NormalizedMetadata(description="Updated source")
    )
    incoming = {
        "de": {"title": "Neuer Titel", "description": "Ersetzt", "tagline": "Kurz"},
        "en": {"description": "Changed"},
    }
    await translations.set_translations_from_provider(item.guid, incoming)
    await db.commit()
    actual = await translations.get_translated_fields(item, "de")
    assert actual == {
        "title": "Filmtitel",
        "description": "Eigene Fassung",
        "tagline": "Kurz",
    }
    assert (await translations.get_translated_fields(item, "en"))[
        "description"
    ] == "Changed"
    assert item.description == "Updated source"
    assert (
        await client.put(
            url, json={"description": "New original"}, headers=admin_headers
        )
    ).status_code == 200
    assert (await fields(client, url, admin_headers, language="de"))["description"][
        "value"
    ] == "Eigene Fassung"
    patch = {"language": "de", "field_locks": {"title": False}}
    assert (await client.put(url, json=patch, headers=admin_headers)).status_code == 200
    await translations.set_translations_from_provider(item.guid, incoming)
    await db.commit()
    german = await fields(client, url, admin_headers, language="de")
    assert german["title"]["value"] == "Neuer Titel" and not german["title"]["locked"]
    assert (await fields(client, url, admin_headers, language="en"))["description"][
        "value"
    ] == "Changed"
    assert (
        german["description"]["value"] == "Eigene Fassung"
        and german["description"]["locked"]
    )


async def test_locking_generated_text_pins_it_to_the_translation(
    db_session, client, admin_headers
):
    db = db_session
    item = await MediaService(db).create_media_item(
        MediaType.GAMES, "Game", description="Source"
    )
    url = f"/api/media/{item.guid}/metadata/manual"
    db.add(
        DescriptionJob(
            item_guid=item.guid,
            language="de",
            source_revision=source_key(item.description, {}, "de"),
            due_at=now(),
            model="fake",
            prompt_revision="fake",
            state="complete",
            description="Übersetzt",
        )
    )
    await db.commit()
    assert (await fields(client, url, admin_headers, language="de"))["description"][
        "value"
    ] == "Übersetzt"
    patch = {"language": "de", "field_locks": {"description": True}}
    assert (await client.put(url, json=patch, headers=admin_headers)).status_code == 200
    await db.refresh(item)
    item.description = "Revised source"
    await db.commit()
    data = await fields(client, url, admin_headers, language="de")
    assert data["description"]["locked"] and data["description"]["value"] == "Übersetzt"
    assert (await fields(client, url, admin_headers))["description"][
        "value"
    ] == "Revised source"


async def test_provider_and_scanner_respect_field_locks(
    db_session, client, admin_headers
):
    db = db_session
    media = MediaService(db)
    item = await media.create_media_item(
        MediaType.MOVIES,
        "Movie",
        poster_path="/tmdb.jpg",
        extra_data={"production_companies": [{"id": 7, "name": "Studio"}]},
    )
    url = f"/api/media/{item.guid}/metadata/manual"
    patch = {
        "title": "My movie",
        "genres": ["Adventure"],
        "release_date": "1999-05-04",
        "attributes": {"production_companies": ["Studio", "Other"]},
        "field_locks": {"poster_path": True},
    }
    assert (await client.put(url, json=patch, headers=admin_headers)).status_code == 200
    await db.refresh(item)
    provider = AsyncMock()
    provider.get_translations.return_value = {}
    provider.get_normalized_details.return_value = NormalizedMetadata(
        title="Other movie",
        poster_path="/movie.jpg",
        tagline="fresh",
        description="Provider",
        extra={
            "production_companies": [{"name": "New"}],
            "genres": [{"name": "Comedy"}],
            "status": "Released",
        },
    )
    await MetadataService(db).refresh(item.guid, provider, "1")
    await db.refresh(item)
    assert (
        item.title == "My movie"
        and item.poster_path == "/tmdb.jpg"
        and item.tagline == "fresh"
    )
    assert item.extra_data["production_companies"] == [
        {"id": 7, "name": "Studio"},
        {"name": "Other"},
    ]
    assert item.extra_data["status"] == "Released"
    await LibraryScanner(db)._apply_local_metadata(
        item,
        {
            "_local_metadata": {
                "values": {
                    "title": "NFO",
                    "tagline": "From NFO",
                    "year": 2010,
                    "release_date": "2010-03-03",
                },
                "poster_path": "/nonexistent.jpg",
            }
        },
    )
    await db.commit()
    data = await fields(client, url, admin_headers)
    assert (
        data["title"]["value"] == "My movie" and data["tagline"]["value"] == "From NFO"
    )
    assert data["release_date"]["value"] == "1999-05-04"
    assert data["genres"]["value"] == ["Adventure"]


async def test_locked_song_credit_does_not_block_replay_gain(db_session):
    item = await MediaService(db_session).create_media_item(
        MediaType.SONGS,
        "Song",
        extra_data={"artist": "My singer", "locked_fields": ["artist", "description"]},
    )
    MusicCollection.merge_tags(
        item, {"artist": "Other singer", "album": "B", "replay_gain": {"gain": 0.2}}
    )
    assert item.extra_data["artist"] == "My singer"
    assert (
        item.extra_data["album"] == "B"
        and item.extra_data["replay_gain"]["gain"] == 0.2
    )
    assert not item.description
