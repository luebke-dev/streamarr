"""Exercise the real acquisition and delivery paths without external transfers."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select, update

from streamarr.modules.acquisition.routes import acquisition as api
from streamarr.modules.acquisition.schemas.scoring import FormatRule
from streamarr.modules.acquisition.services import acquisition as ac
from streamarr.modules.acquisition.services import issue_actions as actions
from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
from streamarr.modules.acquisition.services.quality_profile import (
    QualityProfileService,
    default_profile,
)
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.gaming.services import game_push
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.notifications.models.notification import Notification
from streamarr.modules.settings.models.setting import Setting
from streamarr.modules.settings.services.store import SettingsService

BASE = "/api/acquisition"
PUSH = "/api/coordinator/sessions/push"


@pytest.fixture
def isolated(monkeypatch):
    process = AsyncMock()
    enqueue = AsyncMock()
    monkeypatch.setattr(
        "streamarr.modules.acquisition.tasks.process_issue.kiq", process
    )
    monkeypatch.setattr(
        "streamarr.modules.acquisition.services.auto_download.dispatch_download",
        enqueue,
    )
    monkeypatch.setattr(
        "streamarr.modules.acquisition.services.release_search.ReleaseSearchService.search_and_store_releases",
        AsyncMock(),
    )
    monkeypatch.setattr(game_push, "_wake_media", AsyncMock())
    return process, enqueue


async def _video(db, *, known=True):
    movie = MediaItem(
        guid=uuid4(), media_type=MediaType.MOVIES, title="Fixture", min_age=6
    )
    db.add(movie)
    rows = []
    for name in (
        "Fixture.2025.1080p.WEB-DL.AVC",
        "Fixture 2025 1080p WEB DL AVC",
        "Fixture.2025.1080p.WEB-DL.HEVC",
    ):
        row = MediaRelease(
            guid=uuid4(),
            title=name,
            media_item_guid=movie.guid,
            release_metadata={"resolution": "1080p", "source": "webdl"},
            publish_date=datetime.now(UTC) - timedelta(days=2),
        )
        rows.append(row)
        db.add_all(
            [
                row,
                MediaReleaseLink(
                    media_release_guid=row.guid,
                    link="test-" + str(row.guid),
                    link_type="nzb",
                ),
            ]
        )
    db.add(
        MediaFile(
            media_item_guid=movie.guid,
            file_path="/fixture/original.mkv",
            source_release_guid=rows[0].guid if known else None,
        )
    )
    db.add(
        Downloader(
            guid=uuid4(),
            host="http://localhost:3000",
            api_key="test-key",
            type="usenet_downloader",
            label="Fixture",
            ssl=False,
            verify_ssl=True,
        )
    )
    await db.commit()
    return movie, rows


async def _set_action(db, admin, action):
    await api.save_issue_settings(
        actions.IssuePolicy(actions={"broken_file": action}), db, admin
    )


async def test_issue_policy_and_personal_lists(
    client, db_session, admin_headers, user_headers, isolated
):
    movie, _ = await _video(db_session)
    url = BASE + "/issue-policy"
    assert (await client.get(url, headers=user_headers)).status_code == 403
    original = (await client.get(url, headers=admin_headers)).json()["actions"]
    assert len(original) == 7 and set(original.values()) == {"manual"}
    update = {"actions": {"bad_audio": "search", "wrong_content": "download"}}
    assert (await client.put(url, headers=user_headers, json=update)).status_code == 403
    for invalid in [{"other": "delete"}, {"unknown": "search"}]:
        assert (
            await client.put(url, headers=admin_headers, json={"actions": invalid})
        ).status_code == 422
    saved = await client.put(url, headers=admin_headers, json=update)
    assert saved.json()["actions"] == {**original, **update["actions"]}
    assert (
        await client.get(BASE + "/missing", headers=user_headers)
    ).status_code == 403
    for path in ("cases", "overview/upgrades", "overview/calendar"):
        assert (
            await client.get(f"{BASE}/{path}", headers=admin_headers)
        ).status_code == 404
    for role in (user_headers, admin_headers):
        response = await client.post(
            f"{BASE}/item/{movie.guid}/issues",
            headers=role,
            json={"reason": "subtitles"},
        )
        assert response.status_code == 200, response.text
        assert "quality" not in response.json()
        assert "dispatch_id" not in response.json()
    assert len((await client.get(BASE + "/issues", headers=admin_headers)).json()) == 2
    for role in (user_headers, admin_headers):
        assert (
            len((await client.get(BASE + "/issues?mine=true", headers=role)).json())
            == 1
        )
    assert (
        len(
            (await client.get(BASE + "/issues?mine=false", headers=user_headers)).json()
        )
        == 1
    )
    assert (await client.get(BASE + "/requests", headers=admin_headers)).json() == []
    isolated[0].assert_not_awaited()


@pytest.mark.parametrize("action", ["manual", "search", "download"])
async def test_automation_excludes_same_release_and_keeps_original(
    action, db_session, test_superuser, test_user, isolated
):
    db = db_session
    movie, releases = await _video(db)
    await _set_action(db, test_superuser, action)
    issue = await ac.submit_issue(db, test_user, movie, "broken_file", "one")
    assert await ac.submit_issue(db, test_user, movie, "broken_file", "one") is issue
    schedule, enqueue = isolated
    if action == "manual":
        schedule.assert_not_awaited()
        assert issue.automation_state is None
        return
    schedule.assert_awaited_once_with(str(issue.guid))
    assert not list(
        await db.scalars(select(Notification).filter_by(user_id=test_superuser.guid))
    )
    await actions.run(db, issue.guid)
    await actions.run(db, issue.guid)
    await db.refresh(issue)
    assert issue.candidate_guid == releases[2].guid, issue.automation_state
    admin_rows = await api.issues(db, test_superuser, None, 0)
    assert admin_rows[0]["candidate"] == releases[2].title
    jobs = list(await db.scalars(select(Download)))
    if action == "search":
        assert issue.automation_state == "found"
        assert not jobs
        enqueue.assert_not_awaited()
    else:
        enqueue.assert_awaited_once()
        assert len(jobs) == 1 and jobs[0].guid == issue.download_guid
        assert not jobs[0].is_upgrade and jobs[0].replaces_media_file_guid is None
        assert issue.automation_state == "downloading"
        jobs[0].status = DownloadStatus.IMPORTED
        await db.commit()
        await actions.reconcile(db)
        await actions.reconcile(db)
        assert issue.automation_state == "imported"
    assert issue.status == "pending"
    assert (
        len(
            list(
                await db.scalars(
                    select(Notification).filter_by(user_id=test_superuser.guid)
                )
            )
        )
        == 1
    )
    assert all(not release.blacklisted_reason for release in releases)
    assert (await db.scalar(select(MediaFile))).file_path == "/fixture/original.mkv"


@pytest.mark.parametrize(
    "outcome",
    [
        "disabled",
        "cache_miss",
        "cancelled",
        "resolved",
        "unknown_source",
        "no_match",
        "crash",
        "restart",
        "delayed",
    ],
)
async def test_interrupted_automation_fails_closed(
    outcome, db_session, test_user, test_superuser, monkeypatch, isolated
):
    db = db_session
    movie, _ = await _video(db, known=outcome != "unknown_source")
    await _set_action(db, test_superuser, "download")
    issue = await ac.submit_issue(db, test_user, movie, "broken_file", "")
    if outcome == "delayed":
        monkeypatch.setattr(
            "streamarr.modules.acquisition.services.release_rules.ready_at",
            lambda *a, **k: datetime.now(UTC) + timedelta(days=1),
        )
    if outcome == "no_match":
        profile = default_profile("MOVIES")
        profile.formats = [
            FormatRule(name="custom", contains="MUST_MATCH", points=250, required=True)
        ]
        await SettingsService(db).set(
            QualityProfileService.settings_key("movies", favorites=False),
            profile.model_dump(mode="json"),
        )
    if outcome == "restart":
        issue.automation_state = "working"
        issue.updated_at = datetime.now(UTC) - timedelta(minutes=10)
        await db.commit()
        await actions.reconcile(db)
    plan = AutoDownloadService.plan_release

    async def interrupt(self, *args, **kwargs):
        if outcome == "crash":
            raise RuntimeError("no response")
        result = await plan(self, *args, **kwargs)
        if outcome == "disabled":
            await _set_action(db, test_superuser, "manual")
        if outcome == "cache_miss":
            # Another process disabled the action but the worker missed the broadcast.
            await db.execute(
                update(Setting).filter_by(key=actions.KEY).values(value={})
            )
            await db.commit()
        if outcome == "resolved":
            await ac.transition(db, issue, movie, test_superuser.guid, "resolve", "")
        if outcome == "cancelled":
            await ac.transition(db, issue, movie, test_user.guid, "cancel", "")
        return result

    monkeypatch.setattr(AutoDownloadService, "plan_release", interrupt)
    await actions.run(db, issue.guid)
    await db.refresh(issue)
    if outcome in ("cancelled", "resolved"):
        assert issue.status == outcome
        assert issue.automation_state is None
    else:
        assert issue.automation_state == {
            "disabled": "manual",
            "cache_miss": "manual",
            "delayed": "failed",
            "crash": "failed",
            "restart": "failed",
        }.get(outcome, outcome)
    isolated[1].assert_not_awaited()
    assert await db.scalar(select(Download.guid)) is None
    await db.refresh(movie)
    assert movie.deferred_until is None


async def test_four_review_topics_are_private_and_consumed_once(
    db_session,
    admin_headers,
    user_headers,
    client,
    test_superuser,
    test_user,
    test_user2,
    isolated,
    monkeypatch,
):
    db = db_session
    ws = AsyncMock()
    monkeypatch.setattr(
        "streamarr.modules.acquisition.services.review_alerts.inbox_changed", ws
    )
    admin_device = await game_push.register(
        str(test_superuser.guid), str(uuid4()), None, media=True
    )
    own_device = await game_push.register(
        str(test_user.guid), str(uuid4()), None, media=True
    )
    other_device = await game_push.register(
        str(test_user2.guid), str(uuid4()), None, media=True
    )
    url = PUSH + "/media?local_device=fixture"

    async def snapshot(token):
        response = await client.get(url, headers={"Authorization": "Push " + token})
        assert response.status_code == 200, response.text
        return response.json().get("reviews", [])

    movie = MediaItem(
        guid=uuid4(), media_type=MediaType.MOVIES, title="Fixture", min_age=6
    )
    db.add(movie)
    await db.commit()
    await SettingsService(db).set("plugin.movies.enable_on_demand_downloads", False)
    for section, body in [
        ("requests", {"text": "do not leak"}),
        ("issues", {"reason": "bad_audio", "details": "private note"}),
    ]:
        url_create = f"{BASE}/item/{movie.guid}/{section}"
        created = await client.post(url_create, headers=user_headers, json=body)
        assert created.status_code == 200, created.text
        guid = created.json()["guid"]
        assert (await client.post(url_create, headers=user_headers, json=body)).json()[
            "guid"
        ] == guid
        admin, personal = await snapshot(admin_device), await snapshot(own_device)
        assert [x["topic"] for x in admin] == ["admin_" + section]
        assert [x["topic"] for x in personal] == [section]
        assert admin[0]["id"] != personal[0]["id"]
        assert admin[0]["body"] == "Fixture"
        assert not await snapshot(other_device)
        assert not await snapshot(admin_device)
        assert not await snapshot(own_device)
        answered = await client.post(
            f"{BASE}/{section}/{guid}",
            headers=admin_headers,
            json={"action": "comment", "text": "done"},
        )
        assert answered.status_code == 200, answered.text
        assert [x["topic"] for x in await snapshot(own_device)] == [section]
        assert not await snapshot(admin_device)
    assert ws.await_count == 6 and game_push._wake_media.await_count == 6
    isolated[0].assert_not_awaited()

    # A queued admin wake is not an entitlement. The personal channel still works.
    await ac.submit_issue(db, test_user, movie, "broken_file", "")
    await ac.transition(
        db,
        await ac.submit_issue(db, test_superuser, movie, "broken_file", ""),
        movie,
        test_superuser.guid,
        "cancel",
        "",
    )
    test_superuser.is_superuser = False
    await db.commit()
    assert [x["topic"] for x in await snapshot(admin_device)] == ["issues"]


async def test_auto_approval_only_notifies_requester(
    db_session, test_superuser, monkeypatch, isolated
):
    db = db_session
    movie = MediaItem(
        guid=uuid4(), media_type=MediaType.MOVIES, title="Example", min_age=6
    )
    db.add(movie)
    await db.commit()
    await SettingsService(db).set("plugin.movies.enable_on_demand_downloads", False)
    enqueue = AsyncMock()
    monkeypatch.setattr(
        "streamarr.modules.acquisition.tasks.acquire_request.kiq", enqueue
    )
    request = await ac.submit_request(db, test_superuser, movie, "")
    assert request.status == "queued"
    enqueue.assert_awaited_once()
    isolated[0].assert_not_awaited()
    notices = (await db.scalars(select(Notification))).all()
    assert [(n.user_id, n.extra_data) for n in notices] == [
        (test_superuser.guid, '{"review": "requests"}')
    ]
