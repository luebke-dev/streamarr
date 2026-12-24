"""End-to-end boundaries between RSS, requests and playback. No external traffic."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from streamarr.modules.acquisition.models.media_watch import MediaRequest
from streamarr.modules.acquisition.services import acquisition as ac
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.acquisition.services.availability_requests import notify_matches
from streamarr.modules.acquisition.services.release_search import ReleaseSearchService
from streamarr.modules.acquisition.services.rss_sync import (
    RssSyncResult,
    RssSyncService,
    process_announcement,
)
from streamarr.modules.acquisition.tasks import process_rss_release
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.notifications.models.notification import Notification
from streamarr.modules.playback.services.availability import _check_leaf_availability
from streamarr.modules.settings.services.store import SettingsService


def media(kind=MediaType.MOVIES, title="Example Film", **kwargs):
    return MediaItem(guid=uuid4(), media_type=kind, title=title, **kwargs)


def candidate(movie):
    r = MediaRelease(
        guid=uuid4(),
        media_item_guid=movie.guid,
        title="Example.Film.2025.1080p.WEB-DL.AVC",
        publish_date=datetime.now(UTC),
        release_metadata={"resolution": "1080p", "source": "webdl"},
    )
    r.links = [
        MediaReleaseLink(link="https://indexer.invalid/test.nzb", link_type="nzb")
    ]
    return r


async def test_watch_is_one_personal_request_then_one_match_then_playable(
    db_session, client, user_headers, test_user, test_superuser, tmp_path
):
    db = db_session
    movie = media()
    db.add(movie)
    await db.commit()
    url = f"/api/media/{movie.guid}/watch"
    with (
        patch.object(AutoDownloadService, "auto_download") as download,
        patch("streamarr.modules.acquisition.services.review_alerts._wake") as wake,
    ):
        first = await client.post(url, headers=user_headers, json={"enabled": True})
        assert first.status_code == 200
        assert (
            first.json()
            == (
                await client.post(url, headers=user_headers, json={"enabled": True})
            ).json()
        )
        rows = (
            await client.get(
                "/api/acquisition/requests?mine=true", headers=user_headers
            )
        ).json()
        assert [r["entry"]["status"] for r in rows] == ["watching"]
        entry = (await db.scalars(select(MediaRequest))).one()
        assert entry.status == "watching"
        with pytest.raises(HTTPException):
            await ac.transition(db, entry, movie, test_superuser.guid, "approve", "")
        wake.assert_not_called()
        release = candidate(movie)
        release.links[0].blacklisted_reason = "Blocked"
        db.add(release)
        await db.commit()
        assert await notify_matches(db, movie.guid) == 0
        wake.assert_not_called()
        release.links[0].blacklisted_reason = None
        await db.commit()
        assert await notify_matches(db, movie.guid) == 1
        assert await notify_matches(db, movie.guid) == 0
        assert entry.status == "matched"
        assert (
            await _check_leaf_availability(db, movie, test_user.guid)
        ).status == "downloadable"
        wake.assert_awaited_once()
        alert = (await db.scalars(select(Notification))).one()
        assert alert.user_id == test_user.guid
        assert "requests" in alert.extra_data and "admin" not in alert.extra_data
        path = tmp_path / "example.mkv"
        path.touch()
        db.add(MediaFile(file_path=str(path), media_item_guid=movie.guid))
        await db.flush()
        await ac.complete(db, movie.guid)
        await ac.complete(db, movie.guid)
        assert entry.status == "available"
        assert wake.await_count == 2
        download.assert_not_called()


async def test_rss_watch_matches_only_the_right_episode_and_can_be_withdrawn(
    db_session, test_user
):
    db = db_session
    show = media(MediaType.SHOWS, "Example Series")
    season = media(
        MediaType.SEASONS, "Season", parent_guid=show.guid, sequence_number=2
    )
    one, two = (
        media(MediaType.EPISODES, str(n), parent_guid=season.guid, sequence_number=n)
        for n in (1, 2)
    )
    db.add_all([show, season, one, two])
    await db.commit()
    await SettingsService(db).set("automation.rss_sync_enabled", True)
    result = await ac.set_watch(db, test_user, two, True)
    rss = RssSyncService(db)
    feed = [{"title": f"Example.Series.S02E0{n}.1080p"} for n in (1, 2, 2)]
    with (
        patch.object(rss, "_redis", return_value=None),
        patch.object(process_rss_release, "kiq", new_callable=AsyncMock) as jobs,
    ):
        await rss._process_feed(feed, 50, RssSyncResult(), 0)
        jobs.assert_awaited_once_with(str(two.guid), None)
    with (
        patch.object(ReleaseSearchService, "search_and_store_releases") as search,
        patch.object(AutoDownloadService, "auto_download") as transfer,
    ):
        await process_announcement(db, two.guid, None)
        search.assert_awaited_once_with(str(two.guid), None, force=True)
        assert not (await ac.set_watch(db, test_user, two, False))["is_watched"]
        assert not (await ac.set_watch(db, test_user, two, False))["is_watched"]
        assert (
            await db.get(MediaRequest, result["request_guid"])
        ).status == "cancelled"
        await process_announcement(db, two.guid, None)
        search.assert_awaited_once()
        transfer.assert_not_called()


async def test_no_match_notification_after_access_loss(db_session, test_user):
    db = db_session
    movie = media()
    db.add(movie)
    await db.commit()
    await ac.set_watch(db, test_user, movie, True)
    test_user.allowed_libraries = ["music"]
    db.add(candidate(movie))
    await db.commit()
    assert await notify_matches(db, movie.guid) == 0
    assert not await db.scalar(select(Notification))


async def test_rss_one_search_per_favorite_and_watch_then_recheck_actual_membership(
    db_session, test_superuser, test_user
):
    db = db_session
    movie = media(monitored=True, monitored_source="favorite")
    db.add(movie)
    await db.commit()
    await ac.set_watch(db, test_user, movie, True)
    settings = SettingsService(db)
    await settings.set("automation.rss_sync_enabled", True)
    await settings.set("automation.favorites_autodownload_enabled", True)
    await ListService(db).change_favorite(
        test_superuser.guid, movie.guid, "MOVIE", True
    )
    rss = RssSyncService(db)
    feed = [{"title": "Example.Film.1080p"}, {"title": "Example.Film.2160p"}]
    with (
        patch.object(rss, "_redis", return_value=None),
        patch.object(process_rss_release, "kiq", new_callable=AsyncMock) as jobs,
    ):
        await rss._process_feed(feed, 20, RssSyncResult(), 1)
        jobs.assert_awaited_once_with(str(movie.guid), str(movie.guid))
    with (
        patch.object(ReleaseSearchService, "search_and_store_releases") as search,
        patch.object(AutoDownloadService, "auto_download") as grab,
    ):
        await process_announcement(db, movie.guid, movie.guid)
        search.assert_awaited_once()
        grab.assert_awaited_once_with(
            str(movie.guid), backfill=True, search_missing=False
        )
        await ListService(db).change_favorite(
            test_superuser.guid, movie.guid, "MOVIE", False
        )
        await process_announcement(db, movie.guid, movie.guid)
        grab.assert_awaited_once()


async def test_real_search_notifies_only_after_verifying_a_matching_link(
    db_session, test_user, tmp_path
):
    from streamarr.modules.acquisition.services.availability_requests import (
        reconcile_imports,
    )
    from streamarr.modules.indexers.services.indexer import IndexerService
    from streamarr.modules.media.models.media import MediaExternalId

    movie = media()
    db = db_session
    db.add(movie)
    await db.flush()
    db.add(
        MediaExternalId(
            media_item_guid=movie.guid,
            media_type=movie.media_type,
            provider="tmdb",
            external_id="1001",
        )
    )
    await SettingsService(db).set("automation.rss_sync_enabled", True)
    request = await ac.set_watch(db, test_user, movie, True)
    row = await db.get(MediaRequest, request["request_guid"])
    link = "https://indexer.invalid/test.nzb"
    with (
        patch.object(IndexerService, "search_movies") as index,
        patch.object(AutoDownloadService, "queue_plan") as queue,
        patch("streamarr.modules.acquisition.services.review_alerts._wake") as wake,
    ):
        index.return_value = [{"title": "Another.Movie.2025.1080p", "link": link}]
        await process_announcement(db, movie.guid, None)
        assert row.status == "watching"
        wake.assert_not_called()
        index.return_value = [
            {
                "title": "Example.Film.2025.1080p.WEB-DL.AVC",
                "link": link,
                "link_type": "nzb",
            }
        ]
        await process_announcement(db, movie.guid, None)
        assert row.status == "matched"
        await process_announcement(db, movie.guid, None)
        assert index.await_count == 2
        queue.assert_not_called()
        wake.assert_awaited_once()
        file = tmp_path / "video.mp4"
        file.touch()
        db.add(MediaFile(file_path=str(file), media_item_guid=movie.guid))
        await db.commit()
        await reconcile_imports(db)
        assert row.status == "available"
        assert wake.await_count == 2


async def test_rss_upgrades_still_require_a_monitored_favorite(
    db_session, test_superuser, tmp_path
):
    db = db_session
    movie = media(monitored=True, monitored_source="favorite")
    db.add(movie)
    await db.flush()
    source = tmp_path / "video.mp4"
    source.touch()
    db.add(MediaFile(file_path=str(source), media_item_guid=movie.guid))
    await db.commit()
    settings = SettingsService(db)
    await settings.set("automation.rss_sync_enabled", True)
    await settings.set("automation.upgrades_enabled", True)
    with (
        patch.object(ReleaseSearchService, "search_and_store_releases"),
        patch(
            "streamarr.modules.acquisition.services.upgrade_scan.upgrade_cached"
        ) as upgrade,
        patch(
            "streamarr.modules.acquisition.services.upgrade_interfaces.cutoff_met",
            return_value=False,
        ),
        patch.object(AutoDownloadService, "auto_download") as download,
    ):
        await process_announcement(db, movie.guid, movie.guid)
        upgrade.assert_not_called()
        await ListService(db).change_favorite(
            test_superuser.guid, movie.guid, "MOVIE", True
        )
        await process_announcement(db, movie.guid, movie.guid)
        upgrade.assert_awaited_once()
        await settings.set("automation.upgrades_enabled", False)
        await process_announcement(db, movie.guid, movie.guid)
        upgrade.assert_awaited_once()
        download.assert_not_called()
