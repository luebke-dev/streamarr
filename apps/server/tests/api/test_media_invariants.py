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
