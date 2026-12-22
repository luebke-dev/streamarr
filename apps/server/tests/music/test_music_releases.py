"""Exercise the acquisition path with real database rows and isolated indexer feeds."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.acquisition.services.release_matcher import ReleaseMatcher
from streamarr.modules.acquisition.services.release_search import ReleaseSearchService
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.indexers.clients.base import IndexerError
from streamarr.modules.indexers.clients.newznab import Newznab
from streamarr.modules.indexers.clients.torznab import Torznab
from streamarr.modules.indexers.models.indexer import Indexer, IndexerCategory
from streamarr.modules.media.models.media import (
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.playback.queries import release_flags, song_sources_failed


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Our Band - New Moon (2024) [FLAC]", True),
        ("Our_Band_-_New_Moon-2024-FLAC-SET", True),
        ("Our.Band.New.Moon.2024.MP3.320kbps", True),
        ("Our Band - New Moon [FLAC] Disc 1", True),
        ("Our Band - First Light (MP3)", True),
        ("Our Band - New Moon 2 (2024) [FLAC]", False),
        ("Our Band - Different album (2024) [FLAC]", False),
        ("Other Band - New Moon (2024) [FLAC]", False),
        ("Our Band - First Light Remix [MP3]", False),
        ("Our Band - New Moon.iso", False),
        ("Our Band", False),
    ],
)
def test_album_or_track_not_an_artist_only_match(title, expected):
    rows = ReleaseMatcher.filter_matching_releases(
        [{"title": title, "size": 6_000_000}],
        media_title="First Light",
        artist="Our Band",
        album_title="New Moon",
        song_title="First Light",
    )
    assert bool(rows) == expected


@pytest.mark.parametrize(
    "suffix",
    [
        "16BIT-44-KHZ-WEB-FLAC-2019-GROUP",
        "24BIT-44.1kHz-WEB-FLAC-2019-GROUP",
        "EP-WEB-2019-GROUP",
    ],
)
def test_scene_audio_suffix_is_not_a_title_or_an_artist_separator(suffix):
    artist = "Two-Tone Choir"
    album = "Night Music (From the Documentary Series)"
    title = f"{artist}-{album}-{suffix}"
    match = ReleaseMatcher.match_music_release
    assert match(title, artist, album, "Rain").is_match
    assert not match(title, "Another Choir", album, "Rain").is_match
    assert not match(title, artist, "Night Music", "Rain").is_match
    assert not match(title, artist, f"{album} 2", "Rain").is_match


def test_music_edition_words_and_title_hyphens_remain_significant():
    match = ReleaseMatcher.match_music_release
    title = "Two-Tone Choir - Re-Entry EP (2019) [FLAC]"
    assert match(title, "Two-Tone Choir", "Re-Entry EP").is_match
    assert not match(title, "Two-Tone Choir", "Re-Entry").is_match


def test_music_unicode_and_numeric_titles():
    match = ReleaseMatcher.match_music_release
    assert match("Björk - 1989 (2024) [FLAC]", "Bjork", "1989").is_match
    assert match("夕日 - 黄昏 - FLAC", "夕日", song_title="黄昏").is_match
    assert not match("夕日 - 昼 - FLAC", "夕日", song_title="黄昏").is_match


def feed_client(monkeypatch, fn):
    from streamarr.modules.indexers.clients import base

    monkeypatch.setattr(base, "assert_safe_url", AsyncMock(return_value=None))
    monkeypatch.setattr(
        base,
        "make_async_client",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(fn)),
    )


@pytest.mark.parametrize("kind", [Newznab, Torznab])
@pytest.mark.parametrize("failure", [401, 403, 429, 500, 100])
async def test_protected_or_unavailable_indexer_does_not_get_a_second_request(
    monkeypatch, kind, failure
):
    requests = []

    def respond(request):
        requests.append(request)
        if failure == 100:
            return httpx.Response(200, json={"error": {"@attributes": {"code": 100}}})
        return httpx.Response(failure)

    feed_client(monkeypatch, respond)
    client = kind(base_url="https://feed.example")
    try:
        with pytest.raises(IndexerError):
            await client.search_music(artist="Our Band", album="New Moon")
        assert len(requests) == 1
    finally:
        await client.close()


async def test_ignore_unusable_audio_feed_and_do_not_expand_external_entities(
    monkeypatch,
):
    def respond(_request):
        return httpx.Response(
            200, content=b'<!DOCTYPE rss [<!ENTITY x "no">]><rss>&x;</rss>'
        )

    feed_client(monkeypatch, respond)
    client = Torznab(base_url="https://feed.example")
    try:
        with pytest.raises(IndexerError, match="document type"):
            await client.search_music(q="Our Band")
    finally:
        await client.close()


def configured_indexer(kind, cat, enabled=True, category="music"):
    return Indexer(
        guid=uuid4(),
        type=kind,
        label=kind,
        host=f"https://{kind}.example",
        api_key="fixture",
        enabled=enabled,
        categories=[
            IndexerCategory(
                guid=uuid4(),
                category_type=category,
                newznab_category_id=cat,
                label=category,
            )
        ],
    )


@pytest.mark.parametrize("album_search", [False, True])
async def test_indexers_independent_and_metadata_not_a_download(
    db_session, monkeypatch, album_search
):
    calls = []

    def respond(request):
        p = dict(request.url.params)
        calls.append((request.url.host, p))
        if request.url.host == "newznab.example":
            return httpx.Response(
                200,
                json={
                    "channel": {
                        "item": {
                            "title": "Our Band - New Moon (2024) [FLAC]",
                            "link": "https://newznab.example/file.nzb",
                            "size": "29000000",
                        }
                    }
                },
            )
        if p["t"] == "music":
            return httpx.Response(
                200, text='<error code="203" description="not available"/>'
            )
        if p.get("q") == "Our Band New Moon" and not album_search:
            return httpx.Response(
                200,
                json={
                    "channel": {
                        "item": {
                            "title": "Our Band - Wrong Album",
                            "link": "https://torznab.example/wrong",
                        }
                    }
                },
            )
        title = "New Moon (2024) [FLAC]" if album_search else "First Light [MP3 320]"
        size = 29000000 if album_search else 5400000
        return httpx.Response(
            200,
            text=f"""
            <rss xmlns:torznab="http://torznab.com/schemas/2015/feed">
              <channel><item>
                <title>Our Band - {title}</title>
                <enclosure url="https://torznab.example/file.torrent" />
                <torznab:attr name="size" value="{size}" />
              </item></channel>
            </rss>""",
        )

    feed_client(monkeypatch, respond)
    monkeypatch.setattr(
        "streamarr.modules.indexers.services.indexer.record_indexer", AsyncMock()
    )
    artist = MediaItem(media_type=MediaType.ARTISTS, title="Our Band")
    album = MediaItem(media_type=MediaType.ALBUMS, parent=artist, title="New Moon")
    song = MediaItem(
        media_type=MediaType.SONGS, title="First Light", parent=album, sequence_number=1
    )
    item = album if album_search else song
    db_session.add_all(
        [
            configured_indexer("newznab", 3040),
            configured_indexer("torznab", 3010),
            configured_indexer("newznab", 2000, category="movie"),
            configured_indexer("torznab", 3000, False),
            song,
        ]
    )
    await db_session.flush()
    legacy = MediaRelease(
        media_item_guid=item.guid, title="Our Band - New Moon (2024) [FLAC]"
    )
    legacy.links = [MediaReleaseLink(link_type="spotify", link="spotify:track:example")]
    db_session.add(legacy)
    await db_session.commit()
    assert await release_flags(db_session, item.guid) == (False, False)
    assert not await song_sources_failed(db_session, item.guid)
    service = ReleaseSearchService(db_session)
    monkeypatch.setattr(service, "_publish_releases_updated", AsyncMock())
    await service.search_and_store_releases(str(item.guid))
    newz = [params for host, params in calls if host == "newznab.example"]
    tor = [params for host, params in calls if host == "torznab.example"]
    assert len(newz) == 1
    assert newz[0]["t"] == "music" and newz[0]["artist"] == artist.title
    assert newz[0]["album"] == album.title and newz[0]["cat"] == "3040"
    assert [q["t"] for q in tor] == (
        ["music", "search"] if album_search else ["music", "search", "search"]
    )
    assert all(params["cat"] == "3010" for params in tor)
    assert tor[-1]["q"] == f"Our Band {item.title}"
    saved = (
        await db_session.scalars(
            select(MediaRelease)
            .where(
                MediaRelease.media_item_guid == item.guid,
                MediaRelease.guid != legacy.guid,
            )
            .options(selectinload(MediaRelease.links))
        )
    ).all()
    assert {
        (r.size, r.links[0].link_type, r.release_metadata["format"]) for r in saved
    } == {
        (29_000_000, "nzb", "FLAC"),
        (29_000_000, "torrent", "FLAC")
        if album_search
        else (5_400_000, "torrent", "MP3"),
    }
    assert (await release_flags(db_session, item.guid))[1]

    assert len(saved) == 2
    assert all("resolution" not in release.release_metadata for release in saved)
    # Deliberately only one network configured. A higher-quality NZB is useless here.
    torrent = SimpleNamespace(type="torrent_downloader")
    clients = AsyncMock(return_value=[torrent])
    monkeypatch.setattr(DownloaderService, "get_all", clients)
    auto = AutoDownloadService(db_session)
    monkeypatch.setattr(auto, "_is_eligible", AsyncMock(return_value=True))
    monkeypatch.setattr(
        auto, "_create_download", AsyncMock(return_value=SimpleNamespace(guid=uuid4()))
    )
    await db_session.refresh(item, ["releases"])
    assert await auto.auto_download(str(item.guid), requested_quality="4k")
    assert auto._create_download.await_args.args[2].link_type == "torrent"
    assert auto._create_download.await_args.args[3] is torrent
    clients.assert_awaited_once()


async def test_default_music_ranking_uses_existing_audio_quality_and_codec_preferences():
    from streamarr.modules.libraries.types.music import MusicLibraryPlugin

    plugin = MusicLibraryPlugin()

    async def score(label, preferences=None):
        metadata = await plugin.extract_release_metadata("Our Band - New Moon " + label)
        return await plugin.score_release(metadata, preferences)

    assert (
        await score("[FLAC]")
        > await score("[MP3 320kbps]")
        > await score("[MP3 128kbps]")
    )
    compatible = {"supported_audio_codecs": ["MP3"], "codec_mismatch_penalty": 50}
    assert await score("[FLAC]", compatible) < await score("[MP3 320kbps]", compatible)
