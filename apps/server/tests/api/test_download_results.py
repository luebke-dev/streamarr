"""Reconcile the admin queue without imports, resubmissions or state writes."""

import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from streamarr.modules.downloads.clients import UsenetDownloader
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.services.queue_results import transfer_outcomes


def downloader():
    return Downloader(
        guid=uuid4(),
        type="usenet_downloader",
        label="Usenet",
        host="http://usenet.invalid",
    )


def transfer(service, status="queued", external_id=None):
    return Download(
        guid=uuid4(),
        downloader_id=service.guid,
        title="Same release",
        type="movie",
        status=status,
        external_id=external_id or str(uuid4()),
        speed_bps=333,
        progress=25,
    )


def refused(status):
    req = httpx.Request("POST", "http://usenet.invalid")
    return httpx.HTTPStatusError(
        "Private reason", request=req, response=httpx.Response(status, request=req)
    )


async def test_history_checks_only_missing_transfers_and_never_acts_on_them(
    client, admin_headers, db_session, monkeypatch
):
    service = downloader()
    stale = [transfer(service) for _ in range(21)]
    live, paused = transfer(service), transfer(service, "Paused")
    imported, pending = transfer(service, "Imported"), transfer(service, "pending")
    jobs = [*stale, live, paused, imported, pending]
    db_session.add_all([service, *jobs])
    await db_session.commit()
    completed = {row.external_id for row in stale[:5]}
    active = [
        {"id": live.external_id, "status": "queued"},
        {"id": paused.external_id, "status": "paused"},
    ]

    async def read(method, path, *, params=None):
        assert method == "GET"
        if path == "/api/jobs":
            assert params == {"active_only": "true"}
            return active
        assert path == "/api/status/jobs"
        return {
            job_id: "completed" if job_id in completed else "missing_segments"
            for job_id in params["ids"].split(",")
        }

    request = AsyncMock(side_effect=read)
    monkeypatch.setattr(UsenetDownloader, "_request", request)
    for _ in range(2):
        response = await client.get("/api/downloads", headers=admin_headers)
        assert response.status_code == 200 and "private-url" not in response.text
        rows = {r["guid"]: r for r in response.json()}
        for entry in stale:
            row = rows[str(entry.guid)]
            success = entry.external_id in completed
            assert row["downloader_result"] == (
                "completed" if success else "missing_segments"
            )
            assert row["status"] == ("Completed" if success else "Failed")
            assert row["progress"] == (100 if success else None)
            assert row["speed_bps"] == 0 and row["status_phase"] is None
            assert row["error_reason"] is None and not row["can_retry_submission"]
        for entry in (live, paused, imported, pending):
            assert rows[str(entry.guid)]["status"] == entry.status
    assert request.await_count == 3
    batch = request.await_args_list[1]
    assert batch.args == ("GET", "/api/status/jobs")
    assert set(batch.kwargs["params"]["ids"].split(",")) == {
        row.external_id for row in stale
    }
    active.append({"id": stale[0].external_id, "status": "queued"})
    refreshed = await client.get("/api/downloads", headers=admin_headers)
    assert (
        next(r for r in refreshed.json() if r["guid"] == str(stale[0].guid))["status"]
        == "queued"
    )
    for entry in stale:
        await db_session.refresh(entry)
        assert (entry.status, entry.progress, entry.import_receipt) == (
            "queued",
            25,
            None,
        )


async def test_results_are_scoped_to_the_downloader_and_must_match_exactly(
    client, admin_headers, db_session, monkeypatch
):
    first, second = downloader(), downloader()
    second.host = "http://other.invalid"
    done = transfer(first)
    other = transfer(second, "Paused", done.external_id)
    invalid = transfer(first, external_id="../control")
    unknown = [transfer(first) for _ in range(4)]
    db_session.add_all([first, second, done, other, invalid, *unknown])
    await db_session.commit()
    _, _, offline, changed = [job.external_id for job in unknown]
    lookups = []

    async def read(self, method, path, *, params):
        assert method == "GET"
        if path == "/api/jobs":
            return []
        assert path == "/api/status/jobs"
        lookups.extend(params["ids"].split(","))
        if self.base_url == second.host:
            return {other.external_id: "cancelled"}
        return {
            done.external_id: "completed",
            str(uuid4()): "completed",
            changed: "paused",
            offline: "unexpected private error",
        }

    monkeypatch.setattr(UsenetDownloader, "_request", read)
    response = await client.get("/api/downloads", headers=admin_headers)
    rows = {r["guid"]: r for r in response.json()}
    assert rows[str(done.guid)]["status"] == "Completed"
    assert rows[str(other.guid)]["status"] == "Cancelled"
    assert not any("control" in path for path in lookups)
    for entry in (invalid, *unknown):
        assert rows[str(entry.guid)]["status"] == "queued"
        assert rows[str(entry.guid)]["downloader_result"] is None


@pytest.mark.parametrize(
    ("action", "saved", "answers", "code"),
    [
        ("pause", "queued", [404, "completed"], 409),
        ("resume", "Paused", ["completed"], 409),
        ("pause", "queued", ["failed"], 409),
        ("resume", "Paused", ["cancelled"], 409),
        ("pause", "Imported", [], 409),
        ("pause", "queued", [404, "paused"], 502),
        ("resume", "Paused", [404, 404], 502),
        ("pause", "queued", [503], 502),
        ("resume", "Paused", ["downloading"], 200),
        ("pause", "queued", ["paused"], 200),
    ],
)
async def test_control_only_accepts_a_direct_acknowledgement(
    client, admin_headers, db_session, monkeypatch, action, saved, answers, code
):
    service = downloader()
    job = transfer(service, saved)
    db_session.add_all([service, job])
    await db_session.commit()
    request = AsyncMock(
        side_effect=[
            refused(v)
            if isinstance(v, int)
            else {"id": job.external_id, "status": v, "error": "private-url"}
            for v in answers
        ]
    )
    monkeypatch.setattr(UsenetDownloader, "_request", request)
    response = await client.post(
        f"/api/downloads/{job.guid}/{action}", headers=admin_headers
    )
    assert response.status_code == code and "private-url" not in response.text
    if code == 409:
        assert response.json()["detail"] == {
            "code": "download_finished",
            "status": answers[-1] if answers else "imported",
        }
    assert request.await_count == len(answers)
    if answers:
        assert request.await_args_list[0].args == (
            "POST",
            f"/api/jobs/{job.external_id}/{action}",
        )
    if len(answers) == 2:
        assert request.await_args_list[1].args == (
            "GET",
            f"/api/jobs/{job.external_id}",
        )
    await db_session.refresh(job)
    assert job.status == (answers[-1].capitalize() if code == 200 else saved)


async def test_queue_pages_share_the_live_snapshot_and_only_fetch_the_visible_history(
    client, admin_headers, db_session, monkeypatch, test_user
):
    service = downloader()
    old = [transfer(service, "Imported") for _ in range(50)]
    queued = transfer(service)
    paused = transfer(service, "Paused")
    stale = [transfer(service) for _ in range(21)]
    live = transfer(service)
    old[0].title = "Archive 100%_needle"
    old[0].user_guid = test_user.guid
    db_session.add_all([service, *old, *stale, queued, paused, live])
    await db_session.commit()
    snapshots, batches = [], []
    jobs = [
        {
            "id": live.external_id,
            "status": "downloading",
            "progress": 92,
            "speed_bps": 8000,
        },
        {"id": paused.external_id, "status": "paused"},
        {"id": queued.external_id, "status": "queued"},
    ]

    async def read(method, path, *, params=None):
        assert method == "GET"
        if path == "/api/control":
            return {"paused": False}
        if path == "/api/jobs":
            snapshots.append(params)
            return jobs
        assert path == "/api/status/jobs"
        batches.append(params["ids"].split(","))
        return dict.fromkeys(batches[-1], "missing_segments")

    monkeypatch.setattr(UsenetDownloader, "_request", AsyncMock(side_effect=read))

    async def page(**params):
        resp = await client.get(
            "/api/downloads/queue", headers=admin_headers, params=params
        )
        assert resp.status_code == 200, resp.text[:180]
        return resp.json()

    first = await page()
    assert first["total"] == 74 and len(first["items"]) == 24
    assert first["groups"] == {
        "all": 74,
        "active": 1,
        "queued": 1,
        "paused": 1,
        "completed": 50,
        "failed": 21,
    }
    assert [row["guid"] for row in first["items"][:3]] == [
        str(entry.guid) for entry in (live, queued, paused)
    ]
    assert snapshots == [{"active_only": "true"}]
    assert len(batches) == 1 and set(batches[0]) == {row.external_id for row in stale}
    assert "jobs" not in first["overview"]
    assert first["items"][0]["live"]["progress"] == 92
    assert first["items"][0]["group"] == "active"
    revision = first["overview"]["revision"]
    jobs[0]["progress"] = 96
    delta = await page(known_revision=revision)
    assert "items" not in delta and len(delta["updates"]) == 1
    assert delta["updates"][0]["progress"] == 96
    jobs[0]["status"] = "paused"
    changed = await page(known_revision=revision)
    assert changed["groups"]["paused"] == 2 and "updates" not in changed
    jobs[0]["status"] = "downloading"
    second = await page(page=2)
    assert not {r["guid"] for r in first["items"]} & {
        r["guid"] for r in second["items"]
    }
    failed = await page(group="failed", per_page=5, page=5)
    assert failed["total"] == 21 and len(failed["items"]) == 1
    assert failed["items"][0]["downloader_result"] == "missing_segments"
    for query in ("100%_needle", test_user.first_name):
        matching = await page(search=query, order_by="label")
        assert matching["total"] == 1
        assert matching["items"][0]["guid"] == str(old[0].guid)
    assert (await page(search="100%needle"))["total"] == 0
    for sort in (
        "created_at",
        "downloader_name",
        "total_bytes",
        "speed_bps",
        "progress",
    ):
        result = await page(per_page=1, order_by=sort, order_desc=True)
        assert len(result["items"]) == 1
        if sort in ("speed_bps", "progress"):
            assert result["items"][0]["guid"] == str(live.guid)
    assert len(batches) == 1
    jobs.append({"id": stale[0].external_id, "status": "queued"})
    refreshed = await page(group="queued")
    assert refreshed["total"] == 2 and refreshed["groups"]["failed"] == 20
    await db_session.refresh(stale[1])
    assert stale[1].status == "queued" and stale[1].import_receipt is None


async def test_account_downloads_scope_paging_counters_and_result_checks(
    client, db_session, admin_headers, test_user, monkeypatch
):
    service = downloader()
    others = [transfer(service) for _ in range(12)]
    saved = [transfer(service, "Imported") for _ in range(10)]
    active, stale = transfer(service), transfer(service)
    for job in [active, stale, *saved]:
        job.user_guid = test_user.guid
    db_session.add_all([service, *saved, *others, active, stale])
    await db_session.commit()
    batches = []

    async def read(method, path, *, params=None):
        assert method == "GET"
        if path == "/api/control":
            return {"paused": False}
        if path == "/api/jobs":
            return [
                {"id": active.external_id, "status": "downloading", "progress": 85},
                {"id": others[0].external_id, "status": "downloading", "progress": 95},
            ]
        assert path == "/api/status/jobs"
        batches.extend(params["ids"].split(","))
        return {stale.external_id: "failed"}

    monkeypatch.setattr(UsenetDownloader, "_request", AsyncMock(side_effect=read))
    url = "/api/downloads/queue"
    params = {"user_guid": str(test_user.guid), "per_page": 10, "order_by": "status"}
    response = await client.get(url, params=params, headers=admin_headers)
    assert response.status_code == 200
    first = response.json()
    assert first["total"] == 12 and first["groups"]["all"] == 12
    assert first["groups"]["failed"] == first["groups"]["active"] == 1
    assert first["overview"] == {}
    assert len(first["items"]) == 10
    assert first["items"][0]["guid"] == str(active.guid)
    assert first["items"][1]["guid"] == str(stale.guid)
    params["page"] = 2
    second = (await client.get(url, params=params, headers=admin_headers)).json()
    assert len(second["items"]) == 2
    assert {row["guid"] for row in first["items"] + second["items"]} == {
        str(job.guid) for job in [active, stale, *saved]
    }
    assert batches == [stale.external_id]


async def test_queue_page_requires_admin_and_bounds_parameters(
    client, user_headers, admin_headers
):
    url = "/api/downloads/queue"
    assert (await client.get(url, headers=user_headers)).status_code == 403
    for query in (
        "page=0",
        "per_page=101",
        "order_by=invalid",
        "group=secret",
        "user_guid=invalid",
    ):
        assert (
            await client.get(f"{url}?{query}", headers=admin_headers)
        ).status_code == 422


async def test_batch_checks_are_coalesced_bounded_and_clear_reappearing_jobs(
    monkeypatch,
):
    service = downloader()
    ids = {str(uuid4()) for _ in range(260)}
    batches = []

    async def lookup(method, path, *, params):
        assert (method, path) == ("GET", "/api/status/jobs")
        batches.append(params["ids"].split(","))
        await asyncio.sleep(0)
        return dict.fromkeys(batches[-1], "completed")

    monkeypatch.setattr(UsenetDownloader, "_request", AsyncMock(side_effect=lookup))
    a, b = await asyncio.gather(
        *(transfer_outcomes(service, ids, set()) for _ in range(2))
    )
    assert a == b == dict.fromkeys(ids, "completed")
    assert [len(batch) for batch in batches] == [128, 128, 4]
    assert not await transfer_outcomes(service, ids, ids)
    assert await transfer_outcomes(service, ids, set()) == a
    assert len(batches) == 6


@pytest.mark.parametrize("reply", [refused(404), httpx.ReadTimeout("test"), ["bad"]])
async def test_batch_outages_are_neither_success_nor_negative_cache_hits(
    monkeypatch, reply
):
    service = downloader()
    key = str(uuid4())
    lookup = AsyncMock(side_effect=[reply, {key: "failed"}])
    monkeypatch.setattr(UsenetDownloader, "_request", lookup)
    assert not await transfer_outcomes(service, {key}, set())
    assert await transfer_outcomes(service, {key}, set()) == {key: "failed"}


async def test_page_only_matches_the_same_service_and_unique_titles_without_an_id(
    client, admin_headers, db_session, monkeypatch
):
    a, b = downloader(), downloader()
    b.host = "http://other.invalid"
    same_a = transfer(a)
    same_b = transfer(b, external_id=same_a.external_id)
    settled = transfer(a, "Imported", external_id=same_a.external_id)
    unmatched = transfer(a)
    by_name, ambiguous = transfer(a), transfer(a)
    by_name.external_id = ambiguous.external_id = None
    by_name.title = "Named job"
    db_session.add_all([a, b, same_a, same_b, settled, unmatched, by_name, ambiguous])
    await db_session.commit()

    async def read(self, method, path, *, params=None):
        assert method == "GET"
        if path == "/api/control":
            return {"paused": False}
        if path == "/api/status/jobs":
            return {}
        assert path == "/api/jobs" and params == {"active_only": "true"}

        def item(key, name, pct):
            return {"id": key, "name": name, "status": "downloading", "progress": pct}

        if self.base_url == b.host:
            return [item(same_b.external_id, same_b.title, 30)]
        return [
            item(same_a.external_id, same_a.title, 20),
            item(str(uuid4()), same_a.title, 60),
            item(str(uuid4()), by_name.title, 88),
        ]

    monkeypatch.setattr(UsenetDownloader, "_request", read)
    resp = await client.get("/api/downloads/queue", headers=admin_headers)
    assert resp.status_code == 200
    rows = {r["guid"]: r["live"] for r in resp.json()["items"]}
    assert [rows[str(row.guid)]["progress"] for row in (same_a, same_b, by_name)] == [
        20,
        30,
        88,
    ]
    assert all(rows[str(row.guid)] is None for row in (unmatched, settled, ambiguous))
