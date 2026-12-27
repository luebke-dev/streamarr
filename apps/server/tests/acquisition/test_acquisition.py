import asyncio
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from streamarr.modules.acquisition.models.media_watch import ArchivedFile
from streamarr.modules.acquisition.routes import acquisition as api
from streamarr.modules.acquisition.schemas.scoring import FormatRule
from streamarr.modules.acquisition.services import acquisition as ac
from streamarr.modules.acquisition.services.quality_profile import (
    QualityProfileService,
    default_profile,
)
from streamarr.modules.acquisition.services.release_rules import evaluate, ready_at
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.libraries.services import video_import as vi
from streamarr.modules.libraries.services.library_paths import place
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.playback.services.availability import _check_leaf_availability
from streamarr.modules.settings.services.store import SettingsService


def item(kind="MOVIES", title="Test Movie", **kw):
    return MediaItem(guid=uuid4(), media_type=MediaType(kind), title=title, **kw)


async def test_policy_gate_and_limits(db_session, test_user, test_superuser, tmp_path):
    db = db_session
    a, b = item(), item()
    db.add_all([a, b])
    await db.commit()
    with pytest.raises(HTTPException) as e:
        await ac.submit_request(db, test_user, a, "")
    assert e.value.status_code == 409
    issue = await ac.submit_issue(db, test_user, a, "wrong_content", "x")
    assert issue.status == "pending"
    await SettingsService(db).set("plugin.movies.enable_on_demand_downloads", False)
    await api.save(
        ac.Policy(quotas=[ac.Quota(subject=test_user.guid, movies=1)]),
        db,
        test_superuser,
    )
    assert (await api.settings(db, test_superuser))["policy"].quotas[0].movies == 1
    assert (await _check_leaf_availability(db, a, test_user.guid)).status == "request"
    c = await ac.submit_request(db, test_user, a, "please")
    assert c.status == "pending"
    assert c is await ac.submit_request(db, test_user, a, "please")
    with pytest.raises(HTTPException) as e:
        await ac.submit_request(db, test_user, b, "")
    assert e.value.status_code == 429
    with patch(
        "streamarr.modules.acquisition.tasks.acquire_request.kiq",
        new_callable=AsyncMock,
    ) as job:
        await api.update_request(
            c.guid, api.RequestUpdate(action="approve"), db, test_superuser, None
        )
        job.assert_awaited_once()
    assert c.status == "queued"
    media = tmp_path / "import.mkv"
    db.add(MediaFile(media_item_guid=a.guid, file_path=str(media), height=2160))
    await db.flush()
    await ac.complete(db, a.guid)
    assert c.status == "queued"
    media.touch()
    await db.flush()
    await ac.complete(db, a.guid)
    assert issue.status == "pending"
    assert c.status == "available"


async def test_restore_and_refuse_collision(tmp_path, db_session):
    db = db_session
    src = tmp_path / "a.mkv"
    src.write_bytes(b"original")
    dest = place(src, tmp_path / "lib.mkv", True)
    assert dest.samefile(src)
    assert place(src, dest, False) != dest
    a = item()
    f = MediaFile(guid=uuid4(), media_item_guid=a.guid, file_path=str(dest))
    db.add_all([a, f])
    await db.commit()
    assert await vi.archive(db, f)
    assert not dest.exists() and src.exists()
    r = await db.scalar(select(ArchivedFile))
    dest.write_bytes(b"new")
    with pytest.raises(ValueError):
        await vi.restore(db, r)
    assert dest.read_bytes() == b"new"
    dest.unlink()
    await vi.restore(db, r)
    assert dest.read_bytes() == b"original"


async def test_series(db_session, test_superuser):
    db = db_session
    show = item("SHOWS", "The Show")
    season = item("SEASONS", parent_guid=show.guid, sequence_number=1)
    eps = [
        item(
            "EPISODES",
            parent_guid=season.guid,
            sequence_number=i,
            release_date=datetime(2024, 2, i),
        )
        for i in [1, 2, 3]
    ]
    db.add_all([show, season, *eps])
    await db.commit()
    assert (
        await api.monitor(show.guid, api.Monitor(mode="pilot"), db, test_superuser)
    )["monitored"] == 1
    assert eps[0].monitored and not eps[1].monitored
    assert vi.numbered("The.Show.2024.02.03.mkv", 1, eps, {"series_type": "daily"}) == [
        3
    ]
    assert vi.numbered(
        "The Show - 013 [1080p].mkv", 1, eps, {"series_type": "anime", "offset": 10}
    ) == [3]
    assert vi.numbered("The.Show.S03E05.mkv", 1, eps, {"mapping": {"3x5": [1, 1]}}) == [
        1
    ]
    files = [Path("The.Show.S01E01-E02.mkv"), Path("The.Show.S01E03.mkv")]
    plan = await vi.episode_plan(db, eps[0], files, DownloadService(db))
    assert plan == {eps[0]: files[0], eps[1]: files[0], eps[2]: files[1]}
    assert await vi.episode_plan(db, eps[0], files + files, DownloadService(db)) == {}


async def test_release_audit(db_session, test_superuser):
    db = db_session
    a = item()
    r = MediaRelease(
        guid=uuid4(),
        title="Test.Movie.1080p.WEB-DL.AVC",
        media_item_guid=a.guid,
        release_metadata={"resolution": "1080p", "source": "webdl"},
        publish_date=datetime.now(UTC),
    )
    link = MediaReleaseLink(media_release_guid=r.guid, link="test", link_type="torrent")
    db.add_all([a, r, link])
    p = default_profile("MOVIES")
    p.torrent_delay = 30
    p.formats = [
        FormatRule(name="codec", contains="AVC|x264", points=250, required=True)
    ]
    assert evaluate("Other", p)[2] == "required: codec"
    await SettingsService(db).set(
        QualityProfileService.settings_key("movies", favorites=False),
        p.model_dump(mode="json"),
    )
    await db.commit()
    result = await api.detail(a.guid, db, test_superuser)
    entry = result["decisions"][str(r.guid)]
    assert entry["reason"] == "selected"
    assert entry["score"] == entry["base"] + 250
    assert ready_at(r, p) is not None


async def test_safe_group_approval_and_decline(
    db_session, test_user, test_user2, test_superuser
):
    from types import SimpleNamespace

    from streamarr.modules.playback.services.play import resolve_play_action
    from streamarr.modules.users.models.group import Group, UserGroupLink

    db = db_session
    a, b = item(), item()
    group = Group(guid=uuid4(), name="Movies", allowed_libraries=["movies"])
    db.add_all(
        [a, b, group, UserGroupLink(user_id=test_user.guid, group_id=group.guid)]
    )
    await db.commit()
    await SettingsService(db).set("plugin.movies.enable_on_demand_downloads", False)
    await api.save(
        ac.Policy(
            approve_groups=[group.guid], quotas=[ac.Quota(subject=group.guid, movies=2)]
        ),
        db,
        test_superuser,
    )
    assert (
        await resolve_play_action(db, a, a.guid, test_user.guid)
    ).status == "request"
    perms = SimpleNamespace(allowed_libraries=["movies"])
    with patch(
        "streamarr.modules.acquisition.tasks.acquire_request.kiq",
        new_callable=AsyncMock,
    ) as job:
        c = await api.request(a.guid, api.Request(), db, test_user, perms)
        assert c.status == "queued"
        job.assert_awaited_once()
        await api.save(ac.Policy(), db, test_superuser)
        d = await api.request(b.guid, api.Request(), db, test_user, perms)
        assert d.status == "pending"
        with pytest.raises(HTTPException) as e:
            await api.update_request(
                d.guid, api.RequestUpdate(action="approve"), db, test_user, perms
            )
        assert e.value.status_code == 403
        assert not await api.requests(db, test_user2, perms, 0)
        await api.update_request(
            d.guid,
            api.RequestUpdate(action="decline", text="Postponed"),
            db,
            test_superuser,
            None,
        )
        assert d.status == "declined" and d.thread[-1]["text"] == "Postponed"
        job.assert_awaited_once()


async def test_admin_lists_and_import_scope(db_session, test_superuser, tmp_path):
    db = db_session
    a = item(monitored=True, release_date=datetime(2026, 1, 1))
    db.add(a)
    await db.commit()
    result = await api.missing(db, test_superuser, None, 0)
    assert [x["guid"] for x in result] == [a.guid]
    file = tmp_path / "movie.mkv"
    file.write_bytes(b"original")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    link = allowed / "bad.mkv"
    link.symlink_to(file)
    with patch.object(api, "get_allowed_roots", return_value=[allowed]):
        with pytest.raises(HTTPException) as e:
            await api.manual(a.guid, api.Manual(path=str(link)), db, test_superuser)
        assert e.value.status_code == 403
    assert file.read_bytes() == b"original"


async def test_multi_episode_alias_retains_shared_path(db_session, tmp_path):
    from types import SimpleNamespace

    db = db_session
    eps = [item("EPISODES", sequence_number=i) for i in [1, 2]]
    db.add_all(eps)
    await db.commit()
    file = tmp_path / "s01e01-e02.mkv"
    file.write_bytes(b"video")

    async def probe(download_context, files, db):
        db.add(
            MediaFile(
                file_path=str(files[0]),
                media_item_guid=download_context["media_item"].guid,
                duration=7200,
            )
        )
        await db.commit()
        return {"success": True}

    plugin = SimpleNamespace(handle_completed_download=AsyncMock(side_effect=probe))
    r = await vi.import_episodes(
        db, plugin, {"media_item": eps[0]}, dict.fromkeys(eps, file)
    )
    assert len(r["episodes_imported"]) == 2
    plugin.handle_completed_download.assert_awaited_once()
    files = list(await db.scalars(select(MediaFile)))
    assert len(files) == 2 and all(f.file_path == str(file) for f in files)
    assert not await vi.archive(db, files[0]) and file.exists()


async def test_monitor_sweep_protects_manual_imports(db_session):
    from streamarr.infrastructure.observability.monitoring import refresh_manual

    db = db_session
    eligible = item(monitored=True, monitored_source="managed")
    db.add_all(
        [
            eligible,
            item(monitored=True, monitored_source="manual"),
            item(monitored=True, monitored_source="imported"),
        ]
    )
    await db.commit()
    with patch(
        "streamarr.infrastructure.observability.monitoring.enqueue_backfill",
        new_callable=AsyncMock,
    ) as fan:
        await refresh_manual(db)
        fan.assert_awaited_once_with([eligible.guid], None)


async def test_offline_worker_no_release(db_session, test_user):
    from contextlib import asynccontextmanager

    from streamarr.modules.acquisition import tasks as worker
    from streamarr.modules.acquisition.models.media_watch import MediaRequest
    from streamarr.modules.downloads.models.downloader import Downloader

    db = db_session
    a = item()
    case = MediaRequest(
        media_item_guid=a.guid,
        user_guid=test_user.guid,
        status="queued",
    )
    # Reach the missing-release search with a configured transport.
    downloader = Downloader(
        type="usenet_downloader", label="Test", host="http://test.invalid"
    )
    db.add_all([a, case, downloader])
    await db.commit()

    @asynccontextmanager
    async def session():
        yield db

    with (
        patch.object(worker.sessionmanager, "session", session),
        patch(
            "streamarr.modules.acquisition.services.release_search.ReleaseSearchService.search_and_store_releases",
            new_callable=AsyncMock,
        ) as search,
    ):
        await worker.acquire_request(str(case.guid))
        search.assert_awaited_once()
        assert case.status == "waiting"
        await worker.acquire_request(str(case.guid))
        search.assert_awaited_once()


async def test_local_video_import(db_session, test_superuser, tmp_path):
    import json
    import shutil
    import subprocess

    from streamarr.modules.libraries.types import get_plugin_instance
    from streamarr.modules.libraries.types.base import structure_probe_data

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("local FFmpeg unavailable")
    db = db_session
    a = item()
    db.add(a)
    await db.commit()
    file = tmp_path / "test.mkv"
    await asyncio.to_thread(
        subprocess.run,
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=128x72:duration=2",
            "-c:v",
            "ffv1",
            str(file),
        ],
        check=True,
    )
    metadata = json.loads(
        await asyncio.to_thread(
            subprocess.check_output,
            [
                "ffprobe",
                "-v",
                "error",
                "-of",
                "json",
                "-show_format",
                "-show_streams",
                str(file),
            ],
        )
    )
    with (
        patch.object(api, "get_allowed_roots", return_value=[tmp_path]),
        patch.object(
            get_plugin_instance("MOVIES"),
            "probe_media_file",
            return_value=structure_probe_data(metadata),
        ),
        patch(
            "streamarr.infrastructure.messaging.redis_event.get_redis_event_service",
            return_value=AsyncMock(),
        ),
    ):
        await api.manual(a.guid, api.Manual(path=str(file)), db, test_superuser)
        with pytest.raises(HTTPException) as e:
            await api.manual(a.guid, api.Manual(path=str(file)), db, test_superuser)
        assert e.value.status_code == 409
    f = await db.scalar(select(MediaFile))
    assert (
        file.exists()
        and f.file_path == str(file)
        and f.duration == 2
        and f.width == 128
    )
    assert (await api.detail(a.guid, db, test_superuser))["history"]


def test_unrelated_season_pack_rejected():
    from streamarr.modules.acquisition.services.release_matcher import ReleaseMatcher

    assert not ReleaseMatcher.match_episode_release(
        release_title="The.Expanse.S01.1080p.WEB-DL",
        show_title="Breaking Bad",
        season=1,
        episode=5,
    ).is_match


async def test_dispatch_recovers_after_outage(db_session, test_user):
    from streamarr.modules.acquisition.models.media_watch import MediaRequest

    db = db_session
    a = item()
    case = MediaRequest(
        media_item_guid=a.guid,
        user_guid=test_user.guid,
        status="approved",
    )
    db.add_all([a, case])
    with patch(
        "streamarr.modules.acquisition.tasks.acquire_request.kiq",
        side_effect=ConnectionError,
    ):
        await ac.enqueue(db, case)
    await db.refresh(case)
    assert case.status == "approved" and case.dispatch_id is None
    with patch(
        "streamarr.modules.acquisition.tasks.acquire_request.kiq",
        new_callable=AsyncMock,
    ) as send:
        assert await ac.retry_approved(db) == 1
        assert await ac.retry_approved(db) == 0
        send.assert_awaited_once_with(str(case.guid), str(case.dispatch_id))
    assert case.status == "queued" and case.dispatch_id is not None


def test_reject_request_quality_and_mismatched_actions():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        api.Request(quality="4k")
    with pytest.raises(ValidationError):
        api.IssueUpdate(action="approve")
    with pytest.raises(ValidationError):
        api.RequestUpdate(action="resolve")


async def test_split_admin_queues_filter_before_pagination(
    db_session, test_superuser, test_user, test_user2
):
    from types import SimpleNamespace

    from streamarr.modules.acquisition.models.media_watch import (
        MediaIssue,
        MediaRequest,
    )

    media = item()
    request = MediaRequest(
        user_guid=test_user.guid, media_item_guid=media.guid, status="pending"
    )
    issue = MediaIssue(
        user_guid=test_user.guid,
        media_item_guid=media.guid,
        reason="broken_file",
        status="pending",
        updated_at=datetime(2026, 1, 1),
    )
    db_session.add_all([media, request, issue])
    for _ in range(100):
        db_session.add(
            MediaIssue(
                user_guid=test_user2.guid,
                media_item_guid=media.guid,
                reason="subtitles",
                status="pending",
                updated_at=datetime(2026, 1, 2),
            )
        )
    await db_session.commit()
    requests = await api.requests(db_session, test_superuser, None, 0)
    problems = await api.issues(db_session, test_superuser, None, 0)
    next_page = await api.issues(db_session, test_superuser, None, 100)
    assert [r["entry"] for r in requests] == [request]
    assert [r["entry"].reason for r in problems] == ["subtitles"] * 100
    assert [r["entry"] for r in next_page] == [issue]
    permissions = SimpleNamespace(allowed_libraries=["movies"])
    own = await api.requests(db_session, test_user, permissions, 0)
    assert [r["entry"] for r in own] == [request]
    own_problems = await api.issues(db_session, test_user, permissions, 0)
    assert [r["entry"] for r in own_problems] == [issue]
    for guid, update, body in (
        (issue.guid, api.update_request, api.RequestUpdate(action="approve")),
        (request.guid, api.update_issue, api.IssueUpdate(action="resolve")),
    ):
        with pytest.raises(HTTPException) as e:
            await update(guid, body, db_session, test_superuser, None)
        assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        await api.update_issue(
            issue.guid,
            api.IssueUpdate(action="cancel"),
            db_session,
            test_user2,
            permissions,
        )
    assert e.value.status_code == 404
    await api.update_issue(
        issue.guid, api.IssueUpdate(action="resolve"), db_session, test_superuser, None
    )
    assert request.status == "pending" and issue.status == "resolved"


async def test_requests_apply_age_gate_before_pagination(db_session, test_user):
    from types import SimpleNamespace

    from streamarr.modules.acquisition.models.media_watch import MediaRequest

    test_user.parental_max_age = 12
    for i in range(101):
        media = item(min_age=16 if i else 6)
        case = MediaRequest(
            media_item_guid=media.guid,
            user_guid=test_user.guid,
            status="pending",
            updated_at=datetime(2026, 1, 1 if not i else 2),
        )
        db_session.add_all([media, case])
    await db_session.commit()
    rows = await api.requests(
        db_session, test_user, SimpleNamespace(allowed_libraries=["movies"]), 0
    )
    assert len(rows) == 1


async def test_missing_page_only_returns_missing_monitored_media(
    db_session, test_superuser
):
    missing = [item(monitored=True) for _ in range(101)]
    available = item(monitored=True)
    db_session.add_all(
        [
            *missing,
            item(monitored=False),
            available,
            MediaFile(media_item_guid=available.guid, file_path="/test/file.mkv"),
        ]
    )
    await db_session.commit()
    first = await api.missing(db_session, test_superuser, None, 0)
    second = await api.missing(db_session, test_superuser, None, 100)
    assert len(first) == 100 and len(second) == 1
    assert {r["guid"] for r in first + second} == {i.guid for i in missing}


def test_personal_quotas_override_group_and_default_limits():
    user, team, unlimited = uuid4(), uuid4(), uuid4()
    policy = ac.Policy(
        movie_limit=2,
        show_limit=3,
        quotas=[
            ac.Quota(subject=team, movies=8, episodes=20),
            ac.Quota(subject=unlimited),
            ac.Quota(subject=user, movies=1, episodes=9),
        ],
    )
    groups = {team, unlimited}
    assert ac._request_limit(policy, user, groups, "MOVIES") == 1
    assert ac._request_limit(policy, user, groups, "SHOWS") == 9
    assert ac._request_limit(policy, uuid4(), groups, "MOVIES") == 0
    assert ac._request_limit(policy, uuid4(), {team}, "SHOWS") == 20
    assert ac._request_limit(policy, uuid4(), set(), "MOVIES") == 2


async def test_delay_selection_respects_current_blacklist(db_session):
    from streamarr.modules.acquisition.services.auto_download import AutoDownloadService

    movie = item()
    release = MediaRelease(
        guid=uuid4(),
        title="Test.Movie.1080p.WEB-DL.AVC",
        media_item_guid=movie.guid,
        publish_date=datetime.now(UTC),
    )
    torrent, nzb = [
        MediaReleaseLink(media_release_guid=release.guid, link=kind, link_type=kind)
        for kind in ("torrent", "nzb")
    ]
    db_session.add_all([movie, release, torrent, nzb])
    await db_session.flush()
    profile = default_profile("MOVIES")
    profile.torrent_delay = 30
    profile.usenet_delay = 0
    service = AutoDownloadService(db_session)
    assert await service._get_best_link(release, profile) is nzb
    nzb.blacklisted_reason = "failed"
    await db_session.flush()
    assert await service._get_best_link(release, profile) is torrent
    torrent.blacklisted_reason = "failed"
    await db_session.flush()
    assert await service._get_best_link(release, profile) is None
