"""Reconcile the admin queue without imports, resubmissions or state writes."""

from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from streamarr.modules.downloads.clients import UsenetDownloader
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download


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
        job_id = path.rsplit("/", 1)[-1]
        return {
            "id": job_id,
            "status": "completed" if job_id in completed else "failed",
            "error": "ABORT: 2 segment(s) missing in the release (private-url)",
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
    assert request.await_count == 23
    assert {c.args[1] for c in request.await_args_list if c.args[1] != "/api/jobs"} == {
        f"/api/jobs/{row.external_id}" for row in stale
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
    missing, mismatch, offline, changed = [job.external_id for job in unknown]
    lookups = []

    async def read(self, method, path, **_kwargs):
        assert method == "GET"
        if path == "/api/jobs":
            return []
        lookups.append(path)
        key = path.rsplit("/", 1)[-1]
        if self.base_url == second.host:
            return {"id": key, "status": "cancelled"}
        if key == missing:
            raise refused(404)
        if key == offline:
            raise TimeoutError
        if key == changed:
            return {"id": key, "status": "paused"}
        return {"id": str(uuid4()) if key == mismatch else key, "status": "completed"}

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
