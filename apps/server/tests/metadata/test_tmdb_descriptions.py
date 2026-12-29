"""Use the same description source for interactive imports, workers and refreshes."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from streamarr.modules.automation.jobs.descriptions import source_key
from streamarr.modules.automation.models.assistant import (
    AssistantSettings,
    DescriptionJob,
)
from streamarr.modules.automation.services.assistant import AssistantConfig
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.metadata.services.metadata_refresh import MetadataService
from streamarr.modules.metadata.services.translation import TranslationService
from tests.metadata.tmdb_stub import tmdb_stub


def _translations(**languages):
    return {
        "id": 42,
        "translations": [
            {"iso_639_1": language, "data": {"overview": text}}
            for language, text in languages.items()
        ],
    }


@pytest.mark.parametrize("kind", [MediaType.MOVIES, MediaType.SHOWS])
@pytest.mark.parametrize("translations", [False, True])
async def test_empty_local_overview_uses_original_once_and_queues_translation(
    db_session, kind, translations
):
    db = db_session
    settings = AssistantConfig.model_validate(
        {
            "endpoint": "https://models.invalid/v1",
            "translation": {
                "enabled": True,
                "model": "test",
                "languages": ["de", "en"],
            },
        }
    )
    db.add(AssistantSettings(id=1, config=settings.model_dump()))
    api = tmdb_stub()
    details = {
        "id": 42,
        "original_language": "en",
        "overview": "  ",
        "translations": _translations(en="Original", de=" "),
    }
    api.get_movie_details.return_value = {**details, "title": "Movie"}
    api.get_show_details.return_value = {**details, "name": "Series"}
    service = MetadataService(db)
    result = await service.import_media(
        api, "42", "tmdb", kind, translations=translations
    )
    assert result.created
    item = result.item
    assert item.description == "Original"
    assert item.extra_data["description_language"] == "en"
    assert "translations" not in item.extra_data
    api.get_translations.assert_not_awaited()
    job = (await db.scalars(select(DescriptionJob))).one()
    assert (job.item_guid, job.language, job.state) == (item.guid, "de", "queued")
    assert job.source_revision == source_key("Original", item.extra_data, "de")
    await db.commit()
    details["translations"]["translations"][0]["data"]["overview"] = "New source"
    await service.refresh(item.guid, api, "42")
    assert item.description == "New source"
    api.get_translations.assert_not_awaited()
    await db.refresh(job)
    assert job.source_revision == source_key("New source", item.extra_data, "de")


async def test_regional_translation_precedes_original_without_overwriting_manual_fields(
    db_session,
):
    api = tmdb_stub()
    api.get_movie_details.return_value = {
        "id": 42,
        "title": "Movie",
        "original_language": "fr",
        "overview": "",
        "translations": _translations(en="English", fr="Français", de="Deutsch"),
    }
    service = MetadataService(db_session)
    result = await service.import_media(api, "42", "tmdb", MediaType.MOVIES)
    item = result.item
    assert item.description == "Deutsch"
    assert item.extra_data["description_language"] == "de"
    api.get_movie_details.return_value["translations"] = _translations(
        en="English", fr="Français"
    )
    await db_session.commit()
    await service.refresh(item.guid, api, "42")
    assert item.description == "Français"
    item.description = "Mein Text"
    item.extra_data = {
        **item.extra_data,
        "locked_fields": ["description"],
        "description_language": "de",
    }
    await db_session.commit()
    await service.refresh(item.guid, api, "42")
    assert item.description == "Mein Text"
    assert item.extra_data["description_language"] == "de"
    assert (await TranslationService(db_session).get_translated_fields(item, "en"))[
        "description"
    ] == "English"


async def test_unavailable_translations_never_clear_existing_text(db_session):
    api = tmdb_stub()
    api.get_movie_details.return_value = {
        "id": 42,
        "title": "Film",
        "overview": "Inhalt",
    }
    service = MetadataService(db_session)
    item = (await service.import_media(api, "42", "tmdb", MediaType.MOVIES)).item
    api.get_translations.assert_not_awaited()
    await db_session.commit()
    api.get_movie_details.return_value["overview"] = ""
    api.get_translations.return_value = {}
    await service.refresh(item.guid, api, "42")
    api.get_translations.assert_awaited_once()
    assert item.description == "Inhalt"


async def test_other_titles_translations_are_discarded():
    from streamarr.integrations.tmdb.provider import TMDB

    api = TMDB(api_key="test", client=AsyncMock())
    api._request = AsyncMock(
        return_value={
            "id": 99,
            "translations": [{"iso_639_1": "en", "data": {"overview": "Wrong film"}}],
        }
    )
    assert await api.get_translations(42, "movie") == {}


@pytest.mark.parametrize("kind", ["movie", "tv"])
async def test_tmdb_reads_overview_and_translations_in_one_request(kind):
    from streamarr.integrations.tmdb.provider import TMDB

    api = TMDB(api_key="test", client=AsyncMock())
    api._request = AsyncMock(
        return_value={
            "id": 42,
            "title" if kind == "movie" else "name": "Example",
            "overview": "",
            "original_language": "it",
            "translations": _translations(en="English"),
        }
    )
    details = await api.get_normalized_details(42, kind)
    assert details.description == "English"
    assert details.extra["description_language"] == "en"
    api._request.assert_awaited_once()
    assert "translations" in api._request.await_args.kwargs["params"][
        "append_to_response"
    ].split(",")
