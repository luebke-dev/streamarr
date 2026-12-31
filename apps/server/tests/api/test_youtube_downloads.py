"""No external media: real FFmpeg, isolated database and fake signed HTTP peer."""

import asyncio
import json
import subprocess
import time
import uuid
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from streamarr.core.config import settings
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.acquisition.services.release_search import (
    IndexerService,
    ReleaseSearchService,
)
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.models.trailer import TrailerAsset
from streamarr.modules.downloads.schemas.youtube import SongHit, source_id
from streamarr.modules.downloads.service_auth import HEADER, _signature
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.downloads.services.youtube_music import unique_hit
from streamarr.modules.media.models.media import MediaFile, MediaRelease
from streamarr.modules.playback.queries import current_download
from streamarr.modules.playback.services.tokens import get_play_token_service
from tests.api.test_downloaders_api import _create_downloader
from tests.api.test_trailers_api import _create_item
from tests.music import test_recording_evidence as fixtures
from tests.music.test_recording_evidence import requires_probe, tone

selected = fixtures.selected

pytestmark = [requires_probe, pytest.mark.usefixtures("media_runner")]
ID = "USERFIX1234"
HOST = "http://ytdlp-downloader:3000"
HIT = {
    "title": "Calibration",
    "artist": "Lab",
    "album": "Instrument test",
    "duration_ms": 3600,
    "source_id": ID,
}


@pytest.fixture
async def provider(monkeypatch, db_session, tmp_path):
    from streamarr.modules.downloads.tasks import handle_completed_download

    monkeypatch.setattr(handle_completed_download, "kiq", AsyncMock())
    peer = await _create_downloader(
        db_session, label="YouTube", type="ytdlp_downloader", host=HOST, api_key=None
    )
    monkeypatch.setattr(settings, "downloader_webhook_secret", "fixture-youtube-only")
    monkeypatch.setenv(
        "DOWNLOADER_MOUNT_MAP", json.dumps({"ytdlp": ["/downloads", str(tmp_path)]})
    )
    calls = []

    async def transport(_self, request, **_kwargs):
        assert request.url.host == "ytdlp-downloader" and request.method == "POST"
        signature = request.headers[HEADER]
        scope = "api\nPOST\n" + request.url.raw_path.decode()
        assert signature == _signature(
            "ytdlp", int(signature.split(".")[0]), scope, request.content
        )
        data = json.loads(request.content)
        path = request.url.path
        calls.append((path, data))
        if path == "/api/search":
            assert data == {"query": "Lab Calibration Instrument test"}
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            **HIT,
                            "source_id": "LIVEFIX1234",
                            "title": "Calibration (Live)",
                        },
                        HIT,
                    ]
                },
            )
        if path == "/api/inspect":
            assert data["source_id"] == ID
            metadata = {
                **HIT,
                "title": "Lab - Calibration",
                "track": "Calibration",
                "channel": "Lab",
                "channel_id": "UC123",
                "audio_kbps": 128,
                "kind": data["kind"],
            }
            return httpx.Response(
                200, json={"metadata": metadata, "fingerprint": "a" * 64}
            )
        assert path == "/api/jobs" and data["selection"]["fingerprint"] == "a" * 64
        assert data["selection"]["source"]["source_id"] == ID and set(data) == {
            "job_id",
            "priority",
            "selection",
        }
        return httpx.Response(200, json={"id": data["job_id"], "status": "queued"})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport)
    return peer, calls


async def deliver(client, job, filename, service="ytdlp", **changes):
    data = {
        "id": str(job.guid),
        "path": f"/downloads/{job.guid}",
        "files": [filename],
        "status": "completed",
        **changes,
    }
    raw = json.dumps(data).encode()
    return await client.post(
        "/api/webhooks/ytdlp",
        content=raw,
        headers={
            "content-type": "application/json",
            HEADER: _signature(service, int(time.time()), "webhook", raw),
        },
    )


async def finish(db, job):
    await db.refresh(job)
    receipt = job.import_receipt
    assert receipt
    return await DownloadService(db).handle_completed_download(
        job.external_id, receipt["path"], receipt["files"], str(job.guid)
    )


async def enqueue_song(db, song, provider):
    peer, calls = provider
    await ReleaseSearchService(db).search_and_store_releases(str(song.guid))
    assert [path for path, _ in calls] == ["/api/search", "/api/inspect"]
    release = (
        await db.scalars(
            select(MediaRelease)
            .where(MediaRelease.media_item_guid == song.guid)
            .options(selectinload(MediaRelease.links))
        )
    ).one()
    assert release.quality == "lossy-aac"
    assert release.release_metadata["bitrate"] == 128
    link = release.links[0]
    assert link.link_type == "youtube" and link.link == ID
    job = await DownloadService(db).add_media_download(
        link.guid, [peer], "MUSIC", priority=10
    )
    assert job.status == "queued"
    assert (await current_download(db, song.guid)).guid == job.guid
    assert calls[-1][1]["priority"] == 10
    assert calls[-1][1]["job_id"] == str(job.guid)
    return job


@pytest.mark.parametrize("single", [False, True])
async def test_song_search_and_import(
    db_session, client, selected, provider, tmp_path, single, monkeypatch
):
    if single:
        monkeypatch.setitem(HIT, "album", HIT["title"])
    job = await enqueue_song(db_session, selected, provider)
    folder = tmp_path / str(job.guid)
    folder.mkdir()
    audio = tone(folder / "recording.m4a", {})
    assert (await deliver(client, job, audio.name, service="usenet")).status_code in {
        401,
        403,
    }
    assert (await deliver(client, job, "other.m4a")).status_code == 400
    assert (
        await deliver(client, job, audio.name, path="/downloads/other")
    ).status_code == 400
    assert (await deliver(client, job, audio.name)).status_code == 200
    result = await finish(db_session, job)
    assert result["success"] and result["files_imported"] == 1
    assert job.status == DownloadStatus.IMPORTED
    assert (await deliver(client, job, audio.name)).json()[
        "reason"
    ] == "already_imported"
    media = (await db_session.scalars(select(MediaFile))).one()
    assert media.media_item_guid == selected.guid and await asyncio.to_thread(
        Path(media.file_path).is_file
    )
    assert await db_session.scalar(select(TrailerAsset)) is None


async def test_contradiction_and_storage_outage(
    db_session, client, selected, provider, tmp_path
):
    job = await enqueue_song(db_session, selected, provider)
    assert (await deliver(client, job, "recording.m4a")).status_code == 200
    assert (await finish(db_session, job))["deferred"]
    folder = tmp_path / str(job.guid)
    folder.mkdir()
    tone(folder / "recording.m4a", {"title": "Another Recording"})
    job.import_receipt = {**job.import_receipt, "waiting": False}
    await db_session.commit()
    assert not (await finish(db_session, job))["success"]
    assert job.status == DownloadStatus.FAILED
    assert not await db_session.scalar(select(MediaFile))
    assert len(provider[1]) == 3


async def test_unavailable_downloader_never_becomes_an_indexer(db_session, selected):
    peer = await _create_downloader(db_session)
    assert not DownloaderService.compatible_clients([peer], "youtube")
    assert await ReleaseSearchService(db_session).find_matches(
        await ReleaseSearchService(db_session).load_media_item(str(selected.guid))
    ) == ([], 0)


def test_only_single_ids_or_literal_youtube_links():
    for raw in [
        ID,
        "https://youtu.be/" + ID,
        "https://music.youtube.com/watch?v=" + ID,
    ]:
        assert source_id(raw) == ID
    for raw in [
        "https://example.net/watch?v=" + ID,
        "https://youtube.com@host/watch?v=" + ID,
        "https://youtu.be/" + ID + "?sig=other",
        "http://youtube.com/watch?v=" + ID,
        "https://youtube.com/watch?v=" + ID + "&list=playlist",
    ]:
        with pytest.raises(ValueError):
            source_id(raw)


async def test_never_take_first_result(selected):
    exact = SongHit(**HIT)

    def choose(*hits):
        return unique_hit(selected, "Lab", "Instrument test", list(hits))

    assert choose(exact, exact) == exact
    assert choose(exact, exact.model_copy(update={"source_id": "OTHERFIX123"})) is None
    for delta in [
        {"artist": "Other"},
        {"title": "Calibration (Remix)"},
        {"title": "Cover - Calibration"},
        {"duration_ms": 16000},
        {"album": "Other"},
    ]:
        assert choose(exact.model_copy(update=delta)) is None


async def test_trailer_is_separate_and_reuses_secure_delivery(
    db_session, client, admin_headers, user_headers, provider, tmp_path
):
    entry = {
        "id": "cut",
        "name": "Demo",
        "url": "https://youtu.be/" + ID,
        "cut": "Cinema",
        "language": "de",
        "type": "teaser",
        "official": True,
    }
    item = await _create_item(
        db_session, title="Test film", extra_data={"trailers": [entry]}
    )
    original = item.availability_status
    path = f"/api/media/{item.guid}/trailers"
    assert (await client.get(path, headers=user_headers)).json()[
        "playback"
    ] == "on_demand"
    assert not provider[1]
    first = await client.post(path + "/play", headers=user_headers)
    assert first.status_code == 202, first.text
    assert first.json() == {"status": "preparing"}
    assert (await client.get(path, headers=user_headers)).json()[
        "playback"
    ] == "preparing"
    second = await client.post(path + "/play", headers=admin_headers)
    assert second.json() == first.json()
    assert [p for p, d in provider[1]].count("/api/jobs") == 1
    assert [p for p, d in provider[1]].count("/api/inspect") == 1
    job = (await db_session.scalars(select(Download))).one()
    folder = tmp_path / str(job.guid)
    folder.mkdir()
    file = folder / "trailer.mp4"
    await asyncio.to_thread(
        subprocess.run,
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=24:d=3.6",
            "-f",
            "lavfi",
            "-i",
            "sine=997:duration=3.6",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(file),
        ],
        check=True,
        timeout=12,
    )
    assert (await deliver(client, job, file.name)).status_code == 200
    assert (await finish(db_session, job))["trailer"]
    assert not await db_session.scalar(select(MediaFile))
    await db_session.refresh(item)
    assert item.availability_status == original
    assert not await current_download(db_session, item.guid)
    endpoint = f"/api/media/{item.guid}/trailers"
    assert (await client.get(endpoint, headers=user_headers)).json()[
        "playback"
    ] == "ready"
    res = await client.post(endpoint + "/play", headers=user_headers)
    assert res.status_code == 200
    assert "/downloads" not in res.text and "no-store" in res.headers["cache-control"]
    token = res.json()["token"]
    play = await get_play_token_service().get_token(token)
    assert play.content_type == "trailer" and play.content_id == str(item.guid)
    assert Path(play.file_path) == file
    assert (
        await client.post(
            f"/api/media/{uuid.uuid4()}/trailers/play", headers=user_headers
        )
    ).status_code == 404


async def test_fixed_service_is_opt_in_and_registered_only_once(
    db_session, client, admin_headers
):
    from streamarr.modules.downloads.services.youtube_music import enabled

    base = "/api/downloaders"
    service = next(
        entry
        for entry in (await client.get(f"{base}/types", headers=admin_headers)).json()
        if entry["domain"] == "ytdlp_downloader"
    )
    assert service["fixed_host"] == HOST
    payload = {"type": service["domain"], "host": HOST, "label": service["name"]}
    assert not await enabled(db_session)
    for change in [{"host": "http://other:3000"}, {"ssl": True}, {"verify_ssl": False}]:
        assert (
            await client.post(base, json={**payload, **change}, headers=admin_headers)
        ).status_code == 422
    row = await client.post(base, json=payload, headers=admin_headers)
    assert row.status_code == 200
    assert await enabled(db_session)
    assert (
        await client.post(base, json=payload, headers=admin_headers)
    ).status_code == 409
    assert (
        await client.delete(f"{base}/{row.json()['guid']}", headers=admin_headers)
    ).status_code == 204
    assert not await enabled(db_session)


def indexer_result(audio_format):
    return {
        "title": f"Lab - Calibration [{audio_format}]",
        "link_type": "nzb",
        "link": "https://indexer.example/calibration.nzb",
        "size": 6_400_000,
    }


@pytest.mark.parametrize(
    ("codec", "expected"), [("FLAC", "nzb"), ("MP3 128kbps", "youtube")]
)
async def test_parallel_song_search_uses_the_same_quality_rules(
    db_session, selected, provider, monkeypatch, codec, expected
):
    """Neither transport can be chosen simply because it responded first."""
    await _create_downloader(db_session)
    indexer_ready, provider_ready = asyncio.Event(), asyncio.Event()

    async def indexers(**options):
        assert options["song"] == "Calibration"
        indexer_ready.set()
        await asyncio.wait_for(provider_ready.wait(), timeout=1)
        return [indexer_result(codec)]

    transport = httpx.AsyncClient.send

    async def marked(client, request, **kwargs):
        if request.url.path == "/api/inspect":
            await asyncio.wait_for(indexer_ready.wait(), timeout=1)
            provider_ready.set()
        return await transport(client, request, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "send", marked)
    monkeypatch.setattr(
        IndexerService, "search_music_releases", AsyncMock(side_effect=indexers)
    )
    guid = str(selected.guid)
    await ReleaseSearchService(db_session).search_and_store_releases(guid)
    auto = AutoDownloadService(db_session)
    item = await auto.selection.load_media_item(guid, refresh=True)
    assert {link.link_type for row in item.releases for link in row.links} == {
        "nzb",
        "youtube",
    }
    plan = await auto.plan_release(item, None)
    assert plan and plan.release.links[0].link_type == expected
    assert len(provider[1]) == 2


async def test_outage_cannot_hide_a_working_indexer(
    db_session, selected, provider, monkeypatch
):
    monkeypatch.setattr(
        IndexerService,
        "search_music_releases",
        AsyncMock(return_value=[indexer_result("FLAC")]),
    )
    from streamarr.modules.downloads.clients.ytdlp_downloader import YtdlpDownloader

    unavailable = AsyncMock(side_effect=httpx.ConnectTimeout("offline"))
    monkeypatch.setattr(YtdlpDownloader, "search", unavailable)
    await _create_downloader(db_session)
    auto = AutoDownloadService(db_session)
    plan = await auto.plan_release(
        await auto.selection.load_media_item(str(selected.guid)), None
    )
    unavailable.assert_awaited_once()
    assert plan and plan.release.links[0].link_type == "nzb"
    assert not provider[1]


@pytest.mark.parametrize("failed", [False, True])
async def test_enable_after_an_old_indexer_search_refreshes_once(
    db_session, selected, provider, monkeypatch, failed
):
    from datetime import UTC, datetime, timedelta

    from streamarr.modules.playback.queries import song_sources_failed

    await _create_downloader(db_session)
    guid = str(selected.guid)
    auto = AutoDownloadService(db_session)
    search = ReleaseSearchService(db_session)
    item = await search.load_media_item(guid)
    result = indexer_result("MP3 128kbps")
    matches = search._match_music_releases(item, [result], None)
    await search._persist_releases(item, matches)
    item.last_searched_at = datetime.now(UTC) - timedelta(days=1)
    if failed:
        (
            await db_session.scalars(select(MediaRelease))
        ).one().blacklisted_reason = "incomplete"
    await db_session.commit()
    assert not await song_sources_failed(db_session, selected.guid)
    indexers = AsyncMock(return_value=[result])
    monkeypatch.setattr(IndexerService, "search_music_releases", indexers)
    for _ in range(2):
        plan = await auto.plan_release(
            await auto.selection.load_media_item(guid, refresh=True), None
        )
        assert plan and plan.release.links[0].link_type == "youtube"
    indexers.assert_awaited_once()
    assert len(provider[1]) == 2


async def test_remove_service_hides_stale_candidates(db_session, selected, provider):
    from streamarr.modules.playback.queries import release_flags

    await ReleaseSearchService(db_session).search_and_store_releases(str(selected.guid))
    assert await release_flags(db_session, selected.guid) == (True, True)
    await DownloaderService(db_session).delete(provider[0])
    assert await release_flags(db_session, selected.guid) == (False, False)


@pytest.mark.parametrize("kind", ["MOVIES", "SHOWS"])
async def test_tmdb_attaches_official_trailers_and_never_queues_on_import(
    db_session, client, user_headers, test_user, provider, kind
):
    from streamarr.integrations.tmdb.provider import TMDB
    from streamarr.modules.media.models.media import MediaType
    from streamarr.modules.metadata.services.metadata_refresh import MetadataService
    from tests.integrations.test_plugin_tmdb import _mock_response

    test_user.audio_languages = ["de"]
    test_user.ui_language = "en-US"
    trailer = {
        "key": ID,
        "site": "YouTube",
        "type": "Trailer",
        "name": "Test",
        "id": "a",
        "iso_639_1": "de",
        "official": True,
    }
    details = {
        "id": 511,
        "title" if kind == "MOVIES" else "name": "Instrument test",
        "videos": {
            "results": [
                {**trailer, "id": "interview", "type": "Behind the Scenes"},
                {**trailer, "id": "foreign", "key": "ENGLISH6789", "iso_639_1": "en"},
                {
                    **trailer,
                    "id": "unofficial",
                    "key": "NOTOFFICIAL",
                    "official": False,
                },
                {**trailer, "id": "spoof", "key": "FAKETEST123", "site": "Elsewhere"},
                {**trailer, "id": "broken", "key": "../other"},
                {**trailer, "url": "https://other.invalid/private"},
            ]
        },
    }
    transport = AsyncMock(spec=httpx.AsyncClient)
    transport.get.return_value = _mock_response(details)
    tmdb = TMDB(api_key="fixture", language="de-DE", client=transport)
    result = await MetadataService(db_session).import_media(
        tmdb, "511", "tmdb", MediaType(kind), include_seasons=False
    )
    await db_session.commit()
    assert transport.get.await_count == 1
    params = transport.get.await_args.kwargs["params"]
    assert "videos" in params["append_to_response"].split(",")
    assert params["include_video_language"].startswith("de,en")
    path = f"/api/media/{result.item.guid}/trailers"
    rows = (await client.get(path, headers=user_headers)).json()
    assert rows["total"] == 3 and rows["playback"] == "on_demand"
    assert all(
        v["provider"] == "tmdb" and "other.invalid" not in v["url"]
        for v in rows["items"]
    )
    assert not provider[1]
    assert not await db_session.scalar(select(Download))
    assert (await client.post(path + "/play", headers=user_headers)).status_code == 202
    assert provider[1][0] == ("/api/inspect", {"source_id": ID, "kind": "trailer"})
    job = (await db_session.scalars(select(Download))).one()
    assert job.user_guid == test_user.guid
    assert (await db_session.get(TrailerAsset, job.guid)).variant["language"] == "de"


async def test_trailer_permissions_and_missing_source_never_invoke_downloader(
    db_session, client, user_headers, provider, test_user
):
    from streamarr.modules.settings.services.store import SettingsService

    test_user.parental_max_age = 12
    data = {"trailers": [{"url": "https://youtu.be/" + ID}]}
    hidden = await _create_item(db_session, title="Adult", min_age=18, extra_data=data)
    wrong = await _create_item(db_session, title="Other", min_age=6, extra_data={})
    public = await _create_item(db_session, title="Family", min_age=6, extra_data=data)
    for title in [hidden, wrong]:
        res = await client.post(
            f"/api/media/{title.guid}/trailers/play",
            headers=user_headers,
            json={"source_id": ID},
        )
        assert res.status_code in {403, 404}
    await SettingsService(db_session).set(
        "plugin.movies.enable_on_demand_downloads", False
    )
    res = await client.post(
        f"/api/media/{public.guid}/trailers/play", headers=user_headers
    )
    assert res.status_code == 404
    assert provider[1] == []


@pytest.mark.parametrize("found", [False, True])
@pytest.mark.usefixtures("token_sessions")
async def test_play_poll_waits_for_search_even_after_recent_lookup(
    db_session, selected, provider, test_user, monkeypatch, found
):
    from datetime import UTC, datetime

    from streamarr.modules.acquisition.services import search_dispatch
    from streamarr.modules.acquisition.tasks import (
        auto_download_media_item,
        search_media_item_releases,
    )
    from streamarr.modules.downloads.tasks import add_music_download
    from streamarr.modules.playback.queries import current_download
    from streamarr.modules.playback.services.availability import check_availability
    from streamarr.modules.playback.services.play import resolve_play_action

    monkeypatch.setattr(add_music_download, "kiq", AsyncMock())
    dispatch = AsyncMock()
    acquire = AsyncMock()
    monkeypatch.setattr(search_media_item_releases, "kiq", dispatch)
    monkeypatch.setattr(auto_download_media_item, "kiq", acquire)
    selected.last_searched_at = datetime.now(UTC)
    await db_session.commit()

    async def play():
        return (
            await resolve_play_action(
                db_session, selected, selected.guid, test_user.guid
            )
        ).status

    async def poll():
        return (await check_availability(db_session, selected, test_user.guid)).status

    assert await play() == "searching"
    assert await search_dispatch.active(selected.guid)
    assert await poll() == "searching"
    assert await play() == "searching"
    dispatch.assert_awaited_once()
    acquire.assert_not_awaited()
    args = dispatch.await_args.args
    assert args == (str(selected.guid), str(test_user.guid))
    await search_dispatch.finished(selected.guid, uuid.uuid4().hex)
    assert await search_dispatch.active(selected.guid)
    if not found:
        monkeypatch.setattr(
            ReleaseSearchService, "find_matches", AsyncMock(return_value=([], 0))
        )
    await search_media_item_releases(*args, **dispatch.await_args.kwargs)
    assert not await search_dispatch.active(selected.guid)
    if found:
        assert [path for path, _ in provider[1]] == ["/api/search", "/api/inspect"]
        assert await poll() == "downloadable"
        assert await play() == "downloading"
        add_music_download.kiq.assert_awaited_once()
        assert (await current_download(db_session, selected.guid)).priority == 10
        acquire.assert_not_awaited()
    else:
        assert await poll() == "unavailable"
        acquire.assert_not_awaited()
    dispatch.assert_awaited_once()


async def test_failed_search_dispatch_does_not_leave_a_waiting_player(monkeypatch):
    from streamarr.modules.acquisition.services import search_dispatch
    from streamarr.modules.acquisition.tasks import search_media_item_releases

    guid = uuid.uuid4()
    dispatch = AsyncMock(side_effect=RuntimeError("test dispatch"))
    monkeypatch.setattr(search_media_item_releases, "kiq", dispatch)
    with pytest.raises(RuntimeError, match="test dispatch"):
        await search_dispatch.enqueue(guid, None)
    assert not await search_dispatch.active(guid)
    dispatch.side_effect = None
    assert await search_dispatch.enqueue(guid, None)
    monkeypatch.setattr(
        ReleaseSearchService,
        "search_and_store_releases",
        AsyncMock(side_effect=RuntimeError("test worker")),
    )
    with pytest.raises(RuntimeError, match="test worker"):
        await search_media_item_releases(
            *dispatch.await_args.args, **dispatch.await_args.kwargs
        )
    assert not await search_dispatch.active(guid)
