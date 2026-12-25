"""Public identifiers only. No live catalog requests in the test suite."""

from unittest.mock import AsyncMock

import httpx
import pytest

from streamarr.integrations.musicbrainz.biography import linked_entity
from streamarr.integrations.musicbrainz.provider import MusicBrainz, _response_cache
from streamarr.modules.search.services.search import SearchService


def link(qid="Q72", **fields):
    return {
        "type": "wikidata",
        "url": {"resource": "https://www.wikidata.org/wiki/" + qid},
        **fields,
    }


def test_only_unique_active_wikidata_references_are_used():
    assert (
        linked_entity({"relations": [link(), link(), link("Q99", ended=True)]}) == "Q72"
    )
    assert linked_entity({"relations": [link(), link("Q99")]}) is None
    assert (
        linked_entity(
            {
                "relations": [
                    link("Q72?x=3"),
                    link(type="other"),
                    link(url={"resource": "https://example.org/wiki/Q72"}),
                    None,
                    link(url={}),
                    link(url=None),
                    link(ended=True),
                ]
            }
        )
        is None
    )


@pytest.fixture
async def wiki():
    _response_cache.clear()
    doc = {
        "pageid": 88,
        "ns": 0,
        "title": "North",
        "extract": "An example group.\nSecond paragraph.",
        "pageprops": {"wikibase_item": "Q72"},
    }
    site = {
        "id": "Q72",
        "sitelinks": {
            "dewiki": {"title": "North (Gruppe)"},
            "enwiki": {"title": "North"},
        },
    }
    replies = {
        "www.wikidata.org": {"entities": {"Q72": site}},
        "de.wikipedia.org": {"query": {"pages": [doc]}},
        "en.wikipedia.org": {"query": {"pages": [{**doc, "extract": "English lead."}]}},
    }
    calls = []

    def respond(request):
        assert request.url.scheme == "https"
        assert request.url.path == "/w/api.php"
        assert "github.com/luebke-dev/streamarr" in request.headers["user-agent"]
        calls.append(request)
        value = replies[request.url.host]
        if isinstance(value, httpx.Response):
            return value
        return httpx.Response(200, json=value)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=True
    ) as client:
        yield (
            MusicBrainz(
                client=client, artist_biographies=True, preferred_language="de-DE"
            ),
            calls,
            replies,
            site,
            doc,
        )
    _response_cache.clear()


@pytest.mark.asyncio
async def test_localized_plaintext_lead_is_cached_and_refreshable(wiki):
    brainz, calls, _, _, doc = wiki
    bio = await brainz.get_artist_biography("Q72")
    assert bio == {"text": "An example group.", "language": "de", "page_id": 88}
    assert [r.url.host for r in calls] == ["www.wikidata.org", "de.wikipedia.org"]
    assert calls[0].url.params["sitefilter"] == "dewiki|enwiki"
    assert calls[1].url.params["titles"] == "North (Gruppe)"
    assert calls[1].url.params["explaintext"] == "1"
    assert calls[1].url.params["exintro"] == "1"
    doc["extract"] = "New lead."
    assert await brainz.get_artist_biography("Q72") == bio
    assert len(calls) == 2
    assert (await brainz.get_artist_biography("Q72", refresh=True))[
        "text"
    ] == "New lead."
    brainz.biography_language = "en"
    assert (await brainz.get_artist_biography("Q72"))["text"] == "English lead."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"extract": "  "},
        {"ns": 1},
        {"pageprops": {"wikibase_item": "Q98"}},
        {"pageprops": {"wikibase_item": "Q72", "disambiguation": ""}},
        {"pageid": -1},
    ],
)
async def test_refuses_a_mismatched_page_and_uses_verified_english_fallback(
    wiki, change
):
    brainz, calls, _, _, doc = wiki
    doc.update(change)
    assert (await brainz.get_artist_biography("Q72"))["text"] == "English lead."
    assert calls[-1].url.host == "en.wikipedia.org"


@pytest.mark.asyncio
async def test_optional_lookup_is_bounded_and_never_follows_a_provider_url(wiki):
    brainz, calls, replies, site, _ = wiki
    assert not await brainz.get_artist_biography("Q123|Q72")
    brainz.disabled = True
    assert not await brainz.get_artist_biography("Q72")
    assert not calls
    brainz.disabled = False
    brainz.biography_language = "invalid.example"
    site["sitelinks"]["enwiki"]["title"] = "Title|Second"
    assert not await brainz.get_artist_biography("Q72")
    assert calls[0].url.params["sitefilter"] == "enwiki" and len(calls) == 1
    replies["www.wikidata.org"] = httpx.Response(
        302, headers={"Location": "https://example.org/"}
    )
    assert not await brainz.get_artist_biography("Q72")
    assert len(calls) == 2
    replies["www.wikidata.org"] = httpx.Response(503)
    assert not await brainz.get_artist_biography("Q72")
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_enrichment_is_optional_and_respects_the_configured_language(db_session):
    service = SearchService(db_session)
    await service._settings_service.set("metadata.preferred_language", "fr-CA")
    provider = await service._get_musicbrainz_client()
    assert not provider.biography_language
    provider.client.get = AsyncMock()
    assert not await provider.get_artist_biography("Q72")
    provider.client.get.assert_not_awaited()
    await service.close()
    await service._settings_service.set("plugin.musicbrainz.artist_biographies", True)
    service = SearchService(db_session)
    provider = await service._get_musicbrainz_client()
    assert provider.biography_language == "fr-CA"
    await service.close()
