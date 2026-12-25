from unittest.mock import AsyncMock, patch

import pytest

from streamarr.modules.playback.services.availability import check_availability
from streamarr.modules.playback.services.play import (
    prefetch_next_episode,
    resolve_play_action,
)

from .test_media_api import MediaFile, MediaType, _create_media_item

pytestmark = pytest.mark.asyncio


async def test_delete_preserves_shared_episode_file(
    client, db_session, test_superuser, admin_headers, tmp_path
):
    path = tmp_path / "double.mkv"
    path.write_bytes(b"demo")
    items = [
        await _create_media_item(db_session, media_type=MediaType.EPISODES)
        for _ in range(2)
    ]
    files = [MediaFile(media_item_guid=i.guid, file_path=str(path)) for i in items]
    db_session.add_all(files)
    await db_session.commit()
    r = await client.delete(
        f"/api/media/{items[0].guid}/files/{files[0].guid}?delete_from_disk=true",
        headers=admin_headers,
    )
    assert r.status_code == 204
    assert path.is_file(), "Other episode lost its file"


async def test_variants(db_session, test_user, tmp_path):
    item = await _create_media_item(db_session)
    for name in ["missing", "present"]:
        path = tmp_path / name
        db_session.add(
            MediaFile(
                media_item_guid=item.guid,
                file_path=str(path),
                quality_rank=10 if name == "missing" else 1,
                probe_data='{"streams":[{}]}',
            )
        )
        await db_session.commit()
    path.write_bytes(b"local")
    with patch(
        "streamarr.modules.acquisition.services.acquisition.instant",
        AsyncMock(return_value=False),
    ):
        r = await check_availability(db_session, item, test_user.guid)
    assert r.status == "available"

    result = await resolve_play_action(db_session, item, item.guid)
    assert result.status == "ready" and result.file_path == str(path)


@pytest.mark.parametrize("legacy", [True, False])
async def test_prefetch(db_session, test_user, legacy):
    show = await _create_media_item(db_session, media_type=MediaType.SHOWS)
    season = await _create_media_item(
        db_session,
        media_type=MediaType.SHOWS if legacy else MediaType.SEASONS,
        parent_guid=show.guid,
    )
    episode = await _create_media_item(
        db_session,
        media_type=MediaType.SHOWS if legacy else MediaType.EPISODES,
        parent_guid=season.guid,
    )
    with patch(
        "streamarr.modules.settings.services.sections.SettingsSections.get_library_settings",
        AsyncMock(return_value={}),
    ) as check:
        await prefetch_next_episode(db_session, episode.guid, user_guid=test_user.guid)
        check.assert_awaited_once()


async def test_episode_search(db_session, test_user):
    from streamarr.modules.playback.services.availability import _maybe_trigger_search

    item = await _create_media_item(db_session, media_type=MediaType.EPISODES)
    with patch(
        "streamarr.modules.acquisition.tasks.search_media_item_releases.kiq",
        AsyncMock(),
    ):
        assert await _maybe_trigger_search(db_session, item, test_user.guid)


@pytest.mark.parametrize(
    "reason",
    [
        "disabled",
        "request",
        "local",
        "queued",
        "Downloading",
        "Paused",
        "Completed",
        "limit",
    ],
)
async def test_prefetch_skips_ineligible_or_already_claimed_episode(
    db_session, test_user, tmp_path, reason
):
    from streamarr.modules.acquisition.tasks import auto_download_media_item
    from streamarr.modules.settings.services.store import SettingsService

    from .test_downloads_api import (
        _create_download,
        _create_downloader,
        _create_episode_with_release_link,
    )

    _, season, following, link = await _create_episode_with_release_link(db_session)
    following.sequence_number = 2
    current = await _create_media_item(
        db_session,
        media_type=MediaType.EPISODES,
        parent_guid=season.guid,
        sequence_number=1,
    )
    if reason in {"queued", "Downloading", "Paused", "Completed"}:
        downloader = await _create_downloader(db_session)
        job = await _create_download(
            db_session,
            downloader.guid,
            status=reason,
            media_release_link_guid=link.guid,
        )
        job.external_id = str(job.guid)
    elif reason == "local":
        path = tmp_path / "next.mp4"
        path.write_bytes(b"already available")
        db_session.add(MediaFile(media_item_guid=following.guid, file_path=str(path)))
    elif reason == "limit":
        test_user.prefetch_limit = 0
    await db_session.commit()
    await SettingsService(db_session).set_many(
        {
            "plugin.shows.enable_prefetch_downloads": reason != "disabled",
            "plugin.shows.enable_on_demand_downloads": reason != "request",
        }
    )
    client = AsyncMock()
    client.promote_job.return_value = True
    with (
        patch.object(auto_download_media_item, "kiq", new_callable=AsyncMock) as send,
        patch(
            "streamarr.modules.downloads.services.downloader.DownloaderService.get_client",
            return_value=client,
        ),
    ):
        await prefetch_next_episode(db_session, current.guid, user_guid=test_user.guid)
        send.assert_not_awaited()
    if reason in {"queued", "Downloading"}:
        client.promote_job.assert_awaited_once_with(job.external_id, priority=9)
    else:
        client.promote_job.assert_not_called()
    client.resume_job.assert_not_called()


async def test_failed_search(db_session, test_user):
    from streamarr.modules.playback.services.availability import _maybe_trigger_search

    item = await _create_media_item(db_session)
    with patch(
        "streamarr.modules.acquisition.tasks.search_media_item_releases.kiq",
        AsyncMock(side_effect=RuntimeError("offline")),
    ):
        with pytest.raises(RuntimeError):
            await _maybe_trigger_search(db_session, item, test_user.guid)
    await db_session.refresh(item)
    assert item.last_searched_at is None


@pytest.mark.parametrize("legacy", [False, True])
async def test_prefetch_across_seasons_respects_the_current_user(
    db_session, test_superuser, legacy
):
    from streamarr.modules.downloads.services.download import DownloadService
    from streamarr.modules.downloads.services.download_status import playback_requested

    show = await _create_media_item(db_session, media_type=MediaType.SHOWS)
    episodes = []
    for number in [1, 2]:
        season = await _create_media_item(
            db_session,
            media_type=MediaType.SHOWS if legacy else MediaType.SEASONS,
            parent_guid=show.guid,
            sequence_number=number,
        )
        episodes.append(
            await _create_media_item(
                db_session,
                media_type=MediaType.SHOWS if legacy else MediaType.EPISODES,
                parent_guid=season.guid,
                sequence_number=1,
            )
        )
    with (
        patch(
            "streamarr.modules.settings.services.sections.SettingsSections.get_library_settings",
            AsyncMock(return_value={"enable_prefetch_downloads": True}),
        ),
        patch(
            "streamarr.modules.acquisition.services.acquisition.instant",
            AsyncMock(return_value=True),
        ),
        patch(
            "streamarr.modules.acquisition.tasks.auto_download_media_item.kiq",
            new_callable=AsyncMock,
        ) as send,
    ):
        await prefetch_next_episode(
            db_session, episodes[0].guid, user_guid=test_superuser.guid
        )
        send.assert_awaited_once_with(
            str(episodes[1].guid), None, str(test_superuser.guid)
        )
    # Dispatch runs in another worker, after release selection. A prefetch
    # must not make an availability check claim the user pressed Play.
    following = episodes[1].guid
    assert not await playback_requested(following)
    client = AsyncMock()
    client.add_by_url.return_value = {"job_id": "queued"}
    await DownloadService._submit(client, "test", following, following)
    client.add_by_url.assert_awaited_once_with(
        "test", job_id=str(following), priority=9
    )
