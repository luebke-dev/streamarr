"""Public chart lookup, private play history and metadata administration."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest

from streamarr.integrations.listenbrainz.provider import ListenBrainz
from streamarr.modules.music.services.popularity import match_recordings

ARTIST, OTHER, SONG, TRACK = (str(UUID(int=n)) for n in range(1, 5))


async def test_radio_only_exposes_neighbor_ids_and_uses_its_own_cache():
    calls = []

    def respond(request):
        calls.append(request)
        assert request.url.path == f"/1/lb-radio/artist/{ARTIST}"
        assert request.url.params["mode"] == "medium"
        assert not request.content
        return httpx.Response(
            200,
            json={
                ARTIST: [{"similar_artist_mbid": ARTIST}],
                OTHER: [{"similar_artist_mbid": OTHER, "recording_name": "Example"}],
                TRACK: [{"similar_artist_mbid": OTHER}],
                "invalid": [None],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        service = ListenBrainz("demo", client=http)
        for _ in range(2):
            assert await service.get_details(ARTIST, radio=True) == {"artists": [OTHER]}
        assert await ListenBrainz(client=http).get_details(ARTIST, radio=True) == {}
    assert len(calls) == 1


def _response(**changes):
    return {
        "artist_mbids": [ARTIST],
        "recording_name": "Morning",
        "recording_mbid": SONG,
        "release_name": "Day",
        "length": 186000,
        "total_listen_count": 12,
        **changes,
    }


async def test_public_rank_filters_guest_spots_and_reuses_chart():
    calls = []

    def respond(request):
        calls.append(request)
        assert request.headers["Authorization"] == "Token demo"
        assert request.url.path == f"/1/popularity/top-recordings-for-artist/{ARTIST}"
        assert not request.url.query and not request.content
        return httpx.Response(
            200,
            json=[
                _response(),
                _response(
                    recording_mbid=TRACK,
                    total_listen_count=90,
                    artist_mbids=[ARTIST, OTHER],
                ),
                _response(
                    recording_mbid=OTHER,
                    total_listen_count=160,
                    artist_mbids=[OTHER, ARTIST],
                ),
                _response(recording_mbid=OTHER, artist_mbids=[]),
                _response(recording_mbid=OTHER, total_listen_count=None),
                _response(recording_mbid="bad"),
                _response(),
                None,
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        provider = ListenBrainz(user_token="demo", client=http)
        assert await provider.get_details("../bad") == {}
        assert await ListenBrainz(client=http).get_details(ARTIST) == {}
        result = await provider.get_details(ARTIST)
        assert [x["id"] for x in result["recordings"]] == [TRACK, SONG]
        result["recordings"].clear()
        assert len((await provider.get_details(ARTIST))["recordings"]) == 2
        assert len(calls) == 1


@pytest.mark.parametrize("code", [301, 401, 429, 503, 200])
async def test_redirect_denial_or_invalid_response_fall_back(code):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(
            code, headers={"Location": "https://example.org/"}, text="unavailable"
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=True
    ) as http:
        provider = ListenBrainz(user_token="demo", client=http)
        artist = str(uuid4())
        assert await provider.get_details(artist) == {}
        assert await provider.get_details(artist) == {}
        assert len(calls) == 1
        assert not (await provider.validate_config({}))["valid"]


def test_catalog_ids_precede_strict_file_tag_matches():
    def track(title, album="Day", duration=186200, mbid=None):
        return SimpleNamespace(
            title=title,
            external_ids=[],
            extra_data={
                "duration_ms": duration,
                "musicbrainz_recording": mbid,
                "album": album,
            },
        )

    data = {"id": SONG, "title": "Morning", "duration_ms": 186000, "album": "Day"}
    by_id = track("Localized title", mbid=SONG)
    first = track("Morning (feat. Guest)")
    other = track("Morning", album="Old")
    wrong = [
        track("Morning", duration=218000),
        track("Morning (remix)"),
        track("Morning", mbid=TRACK),
    ]
    assert match_recordings(wrong, [data]) == []
    assert match_recordings([first, other], [data]) == [first]
    assert match_recordings([first, track("Morning")], [data]) == []
    assert match_recordings([first, by_id], [data]) == [by_id]
