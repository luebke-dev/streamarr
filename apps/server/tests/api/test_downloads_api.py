"""Tests for downloads API endpoints (/api/downloads/*)."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.media.models.media import (
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def _create_downloader(db_session: AsyncSession) -> Downloader:
    """Create a minimal downloader to satisfy foreign key constraints."""
    dl = Downloader(
        guid=uuid.uuid4(),
        host="http://localhost:8080",
        api_key="test-key",
        type="usenet_downloader",
        label="Test DL",
        ssl=False,
        verify_ssl=True,
    )
    db_session.add(dl)
    await db_session.commit()
    await db_session.refresh(dl)
    return dl


async def _create_download(db_session: AsyncSession, downloader_id: uuid.UUID, **kwargs) -> Download:
    dl = Download(
        guid=kwargs.get("guid", uuid.uuid4()),
        title=kwargs.get("title", "Test.Movie.2024.1080p.WEB-DL"),
        type=kwargs.get("type", "nzb"),
        status=kwargs.get("status", "downloading"),
        progress=kwargs.get("progress", 50.0),
        downloader_id=downloader_id,
        user_guid=kwargs.get("user_guid"),
        media_release_link_guid=kwargs.get("media_release_link_guid"),
    )
    db_session.add(dl)
    await db_session.commit()
    await db_session.refresh(dl)
    return dl


async def _create_movie_with_release_link(db_session: AsyncSession) -> tuple[MediaItem, MediaReleaseLink]:
    """Create a movie → release → link chain."""
    movie = MediaItem(title="Test Movie", media_type=MediaType.MOVIES)
    db_session.add(movie)
    await db_session.flush()

    release = MediaRelease(
        media_item_guid=movie.guid,
        title="Test.Movie.2024.1080p.WEB-DL",
        size=1_000_000,
    )
    db_session.add(release)
    await db_session.flush()

    link = MediaReleaseLink(
        media_release_guid=release.guid,
        link="https://example.com/nzb/12345",
        link_type="nzb",
    )
    db_session.add(link)
    await db_session.commit()
    await db_session.refresh(link)
    await db_session.refresh(movie)
    return movie, link


async def _create_episode_with_release_link(
    db_session: AsyncSession,
) -> tuple[MediaItem, MediaItem, MediaItem, MediaReleaseLink]:
    """Create show → season → episode → release → link chain."""
    show = MediaItem(title="Breaking Bad", media_type=MediaType.SHOWS)
    db_session.add(show)
    await db_session.flush()

    season = MediaItem(
        title="Season 1",
        media_type=MediaType.SHOWS,
        parent_guid=show.guid,
        sequence_number=1,
    )
    db_session.add(season)
    await db_session.flush()

    episode = MediaItem(
        title="Pilot",
        media_type=MediaType.SHOWS,
        parent_guid=season.guid,
        sequence_number=1,
    )
    db_session.add(episode)
    await db_session.flush()

    release = MediaRelease(
        media_item_guid=episode.guid,
        title="Breaking.Bad.S01E01.720p",
        size=500_000,
    )
    db_session.add(release)
    await db_session.flush()

    link = MediaReleaseLink(
        media_release_guid=release.guid,
        link="https://example.com/nzb/11111",
        link_type="nzb",
    )
    db_session.add(link)
    await db_session.commit()
    for obj in (show, season, episode, link):
        await db_session.refresh(obj)
    return show, season, episode, link


# ---------------------------------------------------------------------------
# GET /api/downloads
# ---------------------------------------------------------------------------
class TestListDownloads:
    async def test_list_empty(self, client: AsyncClient, admin_headers):
        resp = await client.get("/api/downloads", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json() == []

    async def test_list_downloads(self, client: AsyncClient, db_session, admin_headers):
        downloader = await _create_downloader(db_session)
        await _create_download(db_session, downloader.guid, title="Movie.A.2024")
        await _create_download(db_session, downloader.guid, title="Movie.B.2024")

        resp = await client.get("/api/downloads", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2

    async def test_list_downloads_has_expected_fields(self, client: AsyncClient, db_session, admin_headers):
        downloader = await _create_downloader(db_session)
        await _create_download(db_session, downloader.guid, title="Test.Movie", status="completed", progress=100.0)

        resp = await client.get("/api/downloads", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        item = data[0]
        assert "guid" in item
        assert "title" in item
        assert "display_title" in item
        assert "type" in item
        assert "status" in item

    async def test_list_downloads_regular_user_forbidden(self, client: AsyncClient, user_headers):
        resp = await client.get("/api/downloads", headers=user_headers)
        assert resp.status_code == 403

    async def test_list_downloads_filter_by_user_guid(
        self, client: AsyncClient, db_session, test_user, test_superuser, admin_headers
    ):
        """Filter downloads by user_guid query parameter."""
        downloader = await _create_downloader(db_session)
        await _create_download(
            db_session, downloader.guid, title="UserDL", user_guid=test_user.guid
        )
        await _create_download(
            db_session, downloader.guid, title="AdminDL", user_guid=test_superuser.guid
        )

        resp = await client.get(
            f"/api/downloads?user_guid={test_user.guid}", headers=admin_headers
        )
        assert resp.status_code == 200
        data = resp.json()
        # Only user's downloads should appear
        assert all(d["user_guid"] == str(test_user.guid) for d in data)

    async def test_list_downloads_with_movie_release_link(
        self, client: AsyncClient, db_session, admin_headers
    ):
        """Downloads linked to a movie show the movie title as display_title."""
        downloader = await _create_downloader(db_session)
        movie, link = await _create_movie_with_release_link(db_session)
        await _create_download(
            db_session,
            downloader.guid,
            title="Test.Movie.2024.1080p.WEB-DL",
            media_release_link_guid=link.guid,
        )

        resp = await client.get("/api/downloads", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["media_item_guid"] == str(movie.guid)
        assert data[0]["media_title"] == "Test Movie"
        assert data[0]["display_title"] == "Test Movie"

    @pytest.mark.parametrize("legacy", [True, False])
    async def test_list_downloads_with_episode_release_link(
        self, client: AsyncClient, db_session, admin_headers, legacy
    ):
        """Downloads linked to an episode show formatted S01E01 display_title."""
        downloader = await _create_downloader(db_session)
        show, season, episode, link = await _create_episode_with_release_link(db_session)
        if not legacy:
            season.media_type = MediaType.SEASONS
            episode.media_type = MediaType.EPISODES
            await db_session.flush()
        await _create_download(
            db_session,
            downloader.guid,
            title="Breaking.Bad.S01E01.720p",
            media_release_link_guid=link.guid,
        )

        resp = await client.get("/api/downloads", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        item = data[0]
        assert item["show_title"] == "Breaking Bad"
        assert item["season_number"] == 1
        assert item["episode_number"] == 1
        assert "S01E01" in item["display_title"]

    async def test_queue_search_finds_the_visible_episode_label(
        self, client: AsyncClient, db_session, admin_headers, monkeypatch
    ):
        from unittest.mock import AsyncMock

        from streamarr.modules.downloads.services.download_control import (
            DownloadControlService,
        )

        monkeypatch.setattr(DownloadControlService, "_clients", AsyncMock(return_value=[]))
        downloader = await _create_downloader(db_session)
        _, _, _, link = await _create_episode_with_release_link(db_session)
        episode = await _create_download(
            db_session,
            downloader.guid,
            title="private-id",
            media_release_link_guid=link.guid,
        )
        await _create_download(db_session, downloader.guid, title="C title")
        for search in ("S01E01", "Breaking Bad - S01E01 - Pilot", ""):
            response = await client.get(
                "/api/downloads/queue",
                headers=admin_headers,
                params={"search": search, "order_by": "label", "per_page": 1},
            )
            assert response.status_code == 200
            assert response.json()["total"] == (1 if search else 2)
            assert response.json()["items"][0]["guid"] == str(episode.guid)

    async def test_list_downloads_with_started_by_user(
        self, client: AsyncClient, db_session, test_user, admin_headers
    ):
        """Downloads with user_guid show started_by_name."""
        downloader = await _create_downloader(db_session)
        await _create_download(
            db_session,
            downloader.guid,
            title="UserStarted",
            user_guid=test_user.guid,
        )

        resp = await client.get("/api/downloads", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["started_by_name"] is not None

    async def test_list_downloads_navigation_exception_handled(
        self, client: AsyncClient, admin_headers, db_session, monkeypatch
    ):
        """A damaged relation must not hide a job or the rest of the queue."""
        from streamarr.modules.downloads.services import download_queue

        def broken_link(_link):
            raise RuntimeError("Cannot read album metadata")

        downloader = await _create_downloader(db_session)
        _, link = await _create_movie_with_release_link(db_session)
        await _create_download(
            db_session, downloader.guid, title="Fallback.Title", media_release_link_guid=link.guid
        )
        await _create_download(db_session, downloader.guid, title="Unlinked")
        monkeypatch.setattr(download_queue, "album_target", broken_link)
        response = await client.get("/api/downloads", headers=admin_headers)
        assert response.status_code == 200
        jobs = {row["title"]: row for row in response.json()}
        assert jobs["Fallback.Title"]["display_title"] == "Fallback.Title"
        assert jobs["Fallback.Title"]["downloader_guid"] == str(downloader.guid)
        assert jobs["Unlinked"]["display_title"] == "Unlinked"


# ---------------------------------------------------------------------------
# DELETE /api/downloads/{download_id}
# ---------------------------------------------------------------------------
class TestDeleteDownload:
    async def test_delete_download(self, client: AsyncClient, db_session, admin_headers):
        downloader = await _create_downloader(db_session)
        dl = await _create_download(db_session, downloader.guid)

        resp = await client.delete(f"/api/downloads/{dl.guid}", headers=admin_headers)
        assert resp.status_code == 200
        assert "deleted" in resp.json()["detail"].lower() or "detail" in resp.json()

    async def test_delete_download_not_found(self, client: AsyncClient, admin_headers):
        fake = uuid.uuid4()
        resp = await client.delete(f"/api/downloads/{fake}", headers=admin_headers)
        assert resp.status_code == 404

    async def test_delete_download_regular_user_forbidden(self, client: AsyncClient, db_session, user_headers):
        downloader = await _create_downloader(db_session)
        dl = await _create_download(db_session, downloader.guid)

        resp = await client.delete(f"/api/downloads/{dl.guid}", headers=user_headers)
        assert resp.status_code == 403


async def test_audio_review_survives_without_retry_receipt(
    client, admin_headers, db_session
):
    from streamarr.modules.downloads.services.download_status import AUDIO_MATCH_REVIEW

    downloader = await _create_downloader(db_session)
    failed = await _create_download(
        db_session, downloader.guid, status="Failed", type="SONGS"
    )
    failed.error_reason = AUDIO_MATCH_REVIEW
    await db_session.commit()
    row = (await client.get("/api/downloads", headers=admin_headers)).json()[0]
    assert row["retry_action"] == "audio_review"


async def test_failed_download_shows_only_confirmed_retry(client, admin_headers, db_session):
    from streamarr.modules.downloads.services.download_status import note_retry

    downloader = await _create_downloader(db_session)
    failed = await _create_download(db_session, downloader.guid, status="Failed")
    await db_session.commit()
    url = "/api/downloads"
    assert (await client.get(url, headers=admin_headers)).json()[0]["retry_action"] is None
    await note_retry(failed.guid, "alternative")
    assert (await client.get(url, headers=admin_headers)).json()[0]["retry_action"] == "alternative"


@pytest.mark.parametrize("kind", ["sabnzbd", "deluge"])
async def test_retired_download_is_history_only(db_session, monkeypatch, kind):
    from streamarr.modules.downloads.queries import has_active_download
    from streamarr.modules.downloads.services.download import DownloadService
    from streamarr.modules.downloads.services.download_queue import list_downloads
    from streamarr.modules.downloads.services.downloader import DownloaderService
    from streamarr.modules.playback.queries import current_download

    movie, link = await _create_movie_with_release_link(db_session)
    old = await _create_downloader(db_session)
    old.type = kind
    await db_session.commit()
    job = await _create_download(
        db_session, old.guid, status="pending", media_release_link_guid=link.guid
    )
    job.external_id = str(job.guid)
    await db_session.commit()
    native = await _create_downloader(db_session)
    service = DownloadService(db_session)
    monkeypatch.setattr(DownloaderService, "get_client", lambda _: pytest.fail("Unexpected submission"))

    assert await current_download(db_session, movie.guid) is None
    assert not await has_active_download(db_session, movie.guid)
    assert await service.get_by_external_id(job.external_id) is None
    [history] = await list_downloads(db_session)
    assert history["status"] == "inactive" and history["speed_bps"] is None
    assert await service.add_media_download(link.guid, [native], "movie") is None
    await db_session.refresh(job)
    assert job.status == "pending" and job.downloader_id == old.guid
