from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from streamarr.modules.downloads.clients.torrent_downloader import TorrentDownloader
from streamarr.modules.downloads.clients.usenet_downloader import UsenetDownloader
from streamarr.modules.downloads.clients.ytdlp_downloader import YtdlpDownloader


@pytest.mark.parametrize("client_class", [TorrentDownloader, UsenetDownloader])
@pytest.mark.asyncio
async def test_internal_download_transport(client_class, monkeypatch):
    client = AsyncMock()
    factory = "streamarr.modules.downloads.clients.base.make_async_client"
    monkeypatch.setattr(factory, lambda *, verify, **kw: client if verify else None)
    plugin = client_class("https://example.test/")
    request = httpx.Request("POST", "https://example.test/jobs")
    client.request.return_value = httpx.Response(
        200, json={"id": "test"}, request=request
    )
    assert await plugin._request("POST", "/jobs", json={"name": "item"}) == {
        "id": "test"
    }
    client.request.assert_awaited_once_with(
        method="POST", url=str(request.url), json={"name": "item"}, params=None
    )
    client.request.return_value = httpx.Response(503, request=request)
    with pytest.raises(httpx.HTTPStatusError):
        await plugin._request("GET", "/jobs")
    await plugin.close()
    client.aclose.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("client_class", "job", "expected"),
    [
        (
            UsenetDownloader,
            {"status": "paused", "speed_bps": 17},
            {"status": "Paused", "path": "/usenet-downloads", "speed_bps": 17},
        ),
        (
            TorrentDownloader,
            {
                "status": "seeding",
                "destination": "/downloads/a",
                "download_speed": 5,
                "peers_connected": 4,
            },
            {
                "status": "Seeding",
                "path": "/torrent-downloads/a",
                "speed_bps": 5,
                "peers_connected": 4,
            },
        ),
    ],
)
async def test_job_mapping(client_class, job, expected, monkeypatch):
    monkeypatch.delenv("DOWNLOADER_MOUNT_MAP", raising=False)
    monkeypatch.setenv("STREAMARR_COMPOSE", "true")
    plugin = client_class("https://example.test")
    try:
        plugin._request = AsyncMock(return_value=[{"id": "job", **job}])
        (row,) = await plugin.get_downloads()
        plugin._request.assert_awaited_once_with(
            "GET", "/api/jobs", params={"active_only": "true"}
        )
        assert row["external_id"] == "job"
        assert expected.items() <= row.items()
    finally:
        await plugin.close()


@pytest.mark.parametrize(
    ("metrics", "expected"),
    [
        (
            {
                "phase": "extracting",
                "processed_bytes": 40,
                "total_bytes": 80,
                "path": "hidden",
            },
            {
                "phase": "extracting",
                "processed_bytes": 40,
                "total_bytes": 80,
                "progress": 50,
            },
        ),
        (
            {"phase": "extracting", "processed_bytes": 4, "total_bytes": 3},
            {"phase": "extracting", "progress": None},
        ),
        (
            {"phase": "verifying", "progress": float("nan")},
            {"phase": "verifying", "progress": None},
        ),
        (
            {"phase": "repairing", "progress": 36.5},
            {"phase": "repairing", "progress": 36.5},
        ),
        ({"phase": "waiting", "path": "hidden"}, {"phase": "waiting"}),
        ({"phase": "unknown"}, None),
        ({"phase": []}, None),
        ("invalid", None),
    ],
)
@pytest.mark.asyncio
async def test_live_processing_exposes_only_known_metrics(metrics, expected):
    plugin = UsenetDownloader("https://example.test")
    try:
        job = {"id": str(uuid4()), "status": "downloading", "processing": metrics}
        plugin._request = AsyncMock(return_value=job)
        assert await plugin.get_processing(job["id"]) == expected
        plugin._request.assert_awaited_once_with("GET", f"/api/jobs/{job['id']}")
        assert await plugin.get_processing(str(uuid4())) is None
        with pytest.raises(ValueError):
            await plugin.get_processing("../control")
        assert plugin._request.await_count == 2
        assert "processing" not in plugin._download({**job, "status": "completed"})
    finally:
        await plugin.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "client_class", [TorrentDownloader, UsenetDownloader, YtdlpDownloader]
)
async def test_job_controls_require_matching_confirmation(client_class):
    plugin = (
        client_class()
        if client_class is YtdlpDownloader
        else client_class("https://example.test")
    )
    job_id = str(uuid4())
    try:
        plugin._request = AsyncMock()
        for method, action, expected in (
            (plugin.pause_download, "pause", "paused"),
            (plugin.resume_job, "resume", "queued"),
            (plugin.resume_job, "resume", "downloading"),
        ):
            plugin._request.return_value = {"id": job_id, "status": expected}
            assert await method(job_id) == plugin._request.return_value
            plugin._request.assert_awaited_with("POST", f"/api/jobs/{job_id}/{action}")
            for invalid in (
                None,
                {"id": job_id, "status": "completed"},
                {"id": job_id, "status": "queued" if action == "pause" else "paused"},
                {"id": str(uuid4()), "status": expected},
            ):
                plugin._request.return_value = invalid
                with pytest.raises(ValueError):
                    await method(job_id)
        plugin._request.reset_mock()
        with pytest.raises(ValueError):
            await plugin.pause_download("../control")
        plugin._request.assert_not_called()
        assert plugin._map_status("paused") == "Paused"
    finally:
        await plugin.close()
