from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from streamarr.modules.downloads import tasks
from streamarr.modules.downloads.clients.base import PLAY_NOW, PREFETCH
from streamarr.modules.downloads.models.downloads import DownloadStatus
from streamarr.modules.downloads.services import download as downloads
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.playback import tasks as player_tasks
from streamarr.modules.playback.models.media_marker import MediaMarker
from streamarr.modules.playback.services import video_preparation


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("priority", "hint", "preload_episode", "preload_movie"),
    [
        (PREFETCH, None, True, False),
        (PLAY_NOW, PREFETCH, True, True),
        (None, PLAY_NOW, True, True),
        (5, PREFETCH, False, False),
        (None, PREFETCH, True, False),
        (None, None, False, False),
    ],
)
@pytest.mark.parametrize("kind", [MediaType.EPISODES, MediaType.MOVIES])
async def test_import_uses_the_completed_jobs_priority(
    monkeypatch, priority, hint, preload_episode, preload_movie, kind
):
    db = AsyncMock()
    service = downloads.DownloadService(db)
    external_id = str(uuid4())
    job = SimpleNamespace(
        status=DownloadStatus.COMPLETED, external_id=external_id, downloader_id=uuid4()
    )
    client = AsyncMock()
    if priority is None:
        client.get_job.side_effect = TimeoutError()
    else:
        client.get_job.return_value = {"id": external_id, "priority": priority}
    monkeypatch.setattr(service, "get_by_external_id", AsyncMock(return_value=job))
    monkeypatch.setattr(service, "get_downloader_client", Mock(return_value=client))
    monkeypatch.setattr(downloads, "requested_priority", AsyncMock(return_value=hint))
    result = {
        "success": True,
        "files_imported": 1,
        "media_item_guid": str(uuid4()),
        "media_type": kind.value,
    }
    monkeypatch.setattr(service, "_import_from_storage", AsyncMock(return_value=result))
    imported = await service.handle_completed_download(external_id, "/downloads")
    assert imported["success"]
    expected = preload_movie if kind == MediaType.MOVIES else preload_episode
    assert imported["prepare_playback"] is expected
    client.get_job.assert_awaited_once_with(external_id)
    client.close.assert_awaited_once()
    if priority is not None:
        downloads.requested_priority.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result",
    [
        {"success": False, "deferred": True},
        {"success": False, "error": "failed"},
        {"success": True, "files_imported": 0, "already_imported": True},
        {"success": True, "media_type": "MOVIES", "files_imported": 1},
        {
            "success": True,
            "media_type": "SONGS",
            "files_imported": 1,
            "media_item_guid": str(uuid4()),
        },
    ],
)
async def test_no_priority_lookup_for_ineligible_import(monkeypatch, result):
    service = downloads.DownloadService(AsyncMock())
    job = SimpleNamespace(status=DownloadStatus.COMPLETED, downloader_id=uuid4())
    monkeypatch.setattr(service, "get_by_external_id", AsyncMock(return_value=job))
    monkeypatch.setattr(service, "_import_from_storage", AsyncMock(return_value=result))
    client = Mock()
    monkeypatch.setattr(service, "get_downloader_client", client)
    imported = await service.handle_completed_download(str(uuid4()), "/downloads")
    assert "prepare_playback" not in imported
    prepare = AsyncMock()
    monkeypatch.setattr(video_preparation, "prepare_imported_video", prepare)
    await tasks._prepare_imported_video(service.db, imported)
    prepare.assert_not_awaited()
    client.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("markers_complete", [True, False])
async def test_prefetch_prepares_only_the_imported_episode(
    db_session, tmp_path, monkeypatch, markers_complete
):
    season = MediaItem(guid=uuid4(), media_type=MediaType.SEASONS, title="Season")
    db_session.add(season)
    await db_session.flush()
    path = tmp_path / "final.mkv"
    path.touch()
    file = MediaFile(guid=uuid4(), file_path=str(path), duration=1100)
    episode = MediaItem(
        guid=uuid4(),
        title="Episode",
        parent_guid=season.guid,
        media_type=MediaType.EPISODES,
        files=[file],
    )
    db_session.add(episode)
    if markers_complete:
        db_session.add_all(
            [
                MediaMarker(
                    media_item_guid=episode.guid,
                    marker_type=kind,
                    source="manual",
                    start_seconds=1,
                    end_seconds=2,
                )
                for kind in ("intro", "credits")
            ]
        )
    await db_session.flush()
    job, trickplay, redis = AsyncMock(), AsyncMock(), AsyncMock()
    redis.set.side_effect = [True, False]
    monkeypatch.setattr(video_preparation, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(video_preparation, "start_trickplay_container", trickplay)
    monkeypatch.setattr(player_tasks.detect_intro_outro_season, "kiq", job)
    result = {
        "success": True,
        "files_imported": 1,
        "media_item_guid": str(episode.guid),
        "media_type": MediaType.EPISODES.value,
        "prepare_playback": True,
    }
    await tasks._prepare_imported_video(db_session, result)
    trickplay.assert_awaited_once_with(str(path), f"prepare-{file.guid}")
    if markers_complete:
        job.assert_not_awaited()
    else:
        job.assert_awaited_once_with(str(season.guid), str(episode.guid))
        # A simultaneous playback must reuse the pending analysis.
        await video_preparation.enqueue_marker_analysis(
            episode.guid, season_id=season.guid
        )
        job.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("preload", [True, False])
@pytest.mark.parametrize("ending", [None, "outro", "credits"])
async def test_movie_uses_only_credits_and_preloads_only_for_playback(
    db_session, tmp_path, monkeypatch, preload, ending
):
    path = tmp_path / "movie.mkv"
    path.touch()
    source = MediaFile(guid=uuid4(), file_path=str(path), duration=3600)
    movie = MediaItem(
        guid=uuid4(), title="Movie", media_type=MediaType.MOVIES, files=[source]
    )
    db_session.add(movie)
    if ending:
        db_session.add(
            MediaMarker(
                media_item_guid=movie.guid,
                marker_type=ending,
                source="manual",
                start_seconds=3300,
                end_seconds=3600,
            )
        )
    await db_session.flush()
    sprites, credits, episodes, redis = (
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
    )
    monkeypatch.setattr(video_preparation, "start_trickplay_container", sprites)
    monkeypatch.setattr(video_preparation, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(player_tasks.detect_credits_movie, "kiq", credits)
    monkeypatch.setattr(player_tasks.detect_intro_outro_season, "kiq", episodes)
    await video_preparation.prepare_imported_video(
        db_session, movie.guid, preload=preload
    )
    if preload:
        sprites.assert_awaited_once_with(str(path), f"prepare-{source.guid}")
    else:
        sprites.assert_not_awaited()
    if ending:
        credits.assert_not_awaited()
    else:
        credits.assert_awaited_once_with(str(movie.guid))
    episodes.assert_not_awaited()


@pytest.mark.asyncio
async def test_background_import_keeps_season_scan_without_sprites(
    db_session, monkeypatch
):
    season = MediaItem(guid=uuid4(), media_type=MediaType.SEASONS, title="Season")
    db_session.add(season)
    await db_session.flush()
    sprites, scan = AsyncMock(), AsyncMock()
    monkeypatch.setattr(video_preparation, "start_trickplay_container", sprites)
    monkeypatch.setattr(player_tasks.detect_intro_outro_season, "kiq", scan)
    for number in (1, 2):
        source = MediaFile(
            guid=uuid4(),
            file_path=f"/episode-{number}.mkv",
            chromaprint_raw="fingerprint",
        )
        item = MediaItem(
            guid=uuid4(),
            title=f"Episode {number}",
            media_type=MediaType.EPISODES,
            parent_guid=season.guid,
            files=[source],
        )
        db_session.add(item)
        await db_session.flush()
        await video_preparation.prepare_imported_video(
            db_session, item.guid, preload=False
        )
        if number == 1:
            scan.assert_not_awaited()
    scan.assert_awaited_once_with(str(season.guid))
    sprites.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_source_and_failed_enqueue_do_not_block_later_playback(
    db_session, tmp_path, monkeypatch
):
    path = tmp_path / "missing.mkv"
    movie = MediaItem(
        guid=uuid4(),
        title="Movie",
        media_type=MediaType.MOVIES,
        files=[MediaFile(guid=uuid4(), file_path=str(path), duration=100)],
    )
    db_session.add(movie)
    await db_session.flush()
    redis, sprites = AsyncMock(), AsyncMock()
    credits = AsyncMock(side_effect=ConnectionError("queue unavailable"))
    monkeypatch.setattr(video_preparation, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(video_preparation, "start_trickplay_container", sprites)
    monkeypatch.setattr(player_tasks.detect_credits_movie, "kiq", credits)
    await video_preparation.prepare_imported_video(db_session, movie.guid, preload=True)
    sprites.assert_not_awaited()
    credits.assert_not_awaited()
    path.touch()
    await video_preparation.prepare_imported_video(db_session, movie.guid, preload=True)
    sprites.assert_awaited_once()
    credits.assert_awaited_once()
    redis.delete.assert_awaited_once_with(f"markers:on-demand:{movie.guid}")
