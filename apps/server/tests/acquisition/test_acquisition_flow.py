"""Exercise acquisition with generated media, a loopback indexer and local NNTP."""

import asyncio
import base64
import json
import os
import shutil
import socket
import socketserver
import subprocess
import time
import zipfile
import zlib
from contextlib import asynccontextmanager, contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from urllib.parse import urlsplit
from urllib.request import urlopen
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from streamarr.api import dependencies as deps
from streamarr.modules.acquisition.routes import acquisition
from streamarr.modules.acquisition.tasks import acquire_request
from streamarr.modules.downloads import service_auth
from streamarr.modules.downloads import tasks as worker
from streamarr.modules.downloads.clients.usenet_downloader import UsenetDownloader
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.routes import webhooks
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.libraries.types import get_plugin_instance
from streamarr.modules.libraries.types.base import structure_probe_data
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.settings.services.store import SettingsService


def article(payload, name):
    # Encode one local NNTP article, including CRC and escaping.
    data = bytearray(f"=ybegin line=128 size={len(payload)} name={name}\r\n".encode())
    for i in range(0, len(payload), 64):
        for byte in payload[i : i + 64]:
            v = (byte + 42) % 256
            if v in (0, 9, 10, 13, 32, 46, 61):
                data.append(61)
                v = (v + 64) % 256
            data.append(v)
        data.extend(b"\r\n")
    data.extend(
        f"=yend size={len(payload)} crc32={zlib.crc32(payload):08x}\r\n.\r\n".encode()
    )
    return bytes(data)


@contextmanager
def native_downloader(src, dest, transfers, base):
    binary = (
        Path(
            os.getenv(
                "CARGO_TARGET_DIR",
                Path(__file__).resolve().parents[4]
                / "services/downloaders/usenet/target",
            )
        )
        / "debug/usenet-downloader"
    )
    if not binary.is_file():
        pytest.skip(
            "Build services/downloaders/usenet with cargo build --locked to run native NNTP integration"
        )
    encoded = article(src.read_bytes(), dest.name)

    class NNTP(socketserver.StreamRequestHandler):
        def handle(self):
            self.wfile.write(b"200 fixture ready\r\n")
            while line := self.rfile.readline():
                command = line.split()[0].upper()
                if command == b"BODY":
                    transfers.append(dest)
                    self.wfile.write(b"222 1 <video@test> body\r\n" + encoded)
                elif command == b"AUTHINFO":
                    self.wfile.write(
                        b"381 Password\r\n" if b"USER" in line else b"281 Accepted\r\n"
                    )
                elif command == b"GROUP":
                    self.wfile.write(b"211 1 1 1 test\r\n")
                elif command == b"STAT":
                    self.wfile.write(b"223 1 <video@test>\r\n")
                else:
                    return

    root = src.parent
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), NNTP) as news:
        news.daemon_threads = True
        t = Thread(target=news.serve_forever, daemon=True)
        t.start()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        host = f"http://127.0.0.1:{port}"
        env = {
            "WEBHOOK_URL": base + "/api/webhooks/usenet",
            "WEBHOOK_SECRET": "loopback-secret",
            "SERVER_HOST": "127.0.0.1",
            "SERVER_PORT": str(port),
            "USENET_HOST": "127.0.0.1",
            "USENET_PORT": str(news.server_address[1]),
            "USENET_TLS": "false",
            "USENET_CONNECTIONS": "1",
            "USENET_USERNAME": "local",
            "USENET_PASSWORD": "test",
            "DATABASE_PATH": str(root / "test.db"),
            "DOWNLOAD_DIR": str(dest.parent),
            "DOWNLOAD_TEMP_DIR": str(root / "tmp"),
            "PATH": os.environ["PATH"],
        }
        with subprocess.Popen([binary], cwd=root, env=env) as proc:
            try:
                for _ in range(100):
                    assert proc.poll() is None
                    try:
                        with urlopen(host + "/api/health", timeout=1):
                            break
                    except OSError:
                        time.sleep(0.05)
                else:
                    pytest.fail("Rust downloader did not start")
                yield host
            finally:
                proc.terminate()
                news.shutdown()
                t.join()


def use_inline_nzb(monkeypatch, fixture_url, src, dest, title=None):
    """Keep the native downloader's public HTTPS policy intact in local tests."""
    head = f'<head><meta type="name">{title}</meta></head>' if title else ""
    nzb = (
        '<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">'
        f"{head}"
        f'<file poster="test" date="{int(time.time())}" '
        f'subject="&quot;{dest.name}&quot; yEnc (1/1)">'
        "<groups><group>test</group></groups><segments>"
        f'<segment bytes="{src.stat().st_size}" number="1">video@test</segment>'
        "</segments></file></nzb>"
    )
    create_job = UsenetDownloader._create_job

    async def submit_fixture(self, payload, options):
        # Replace only the generated indexer link, before the real client signs
        # and submits the job. Keep its ID, priority and the full NNTP transfer.
        url = payload.pop("nzb_url")
        assert url == fixture_url
        payload["nzb_content"] = base64.b64encode(nzb.encode()).decode("ascii")
        return await create_job(self, payload, options)

    monkeypatch.setattr(UsenetDownloader, "_create_job", submit_fixture)


@pytest.fixture
def local_transfer(tmp_path, scenario, monkeypatch):
    monkeypatch.setattr(
        service_auth.settings, "downloader_webhook_secret", "loopback-secret"
    )
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg required")
    audio = scenario == "music"
    native = scenario in ("native", "music", "archive")
    src = tmp_path / ("source.flac" if audio else "source.mkv")
    source = (
        [
            "sine=frequency=440:duration=1",
            "-metadata",
            "artist=Test Artist",
            "-metadata",
            "album=Test Album",
            "-metadata",
            "title=Test Song",
            "-metadata",
            "track=1",
        ]
        if audio
        else ["testsrc2=size=1280x720:duration=1", "-c:v", "mpeg4"]
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", *source, str(src)], check=True
    )
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    dest = incoming / ("01 - Test Song.flac" if audio else "Test.Movie.720p.WEB-DL.mkv")
    wire_src, wire_dest, title = src, dest, None
    if scenario == "archive":
        if not shutil.which("7z"):
            pytest.skip("7z required for archive integration")
        title = dest.stem
        dest = incoming / (uuid4().hex + ".mkv")
        wire_src = tmp_path / "source.zip"
        wire_dest = dest.with_suffix(".zip")
        with zipfile.ZipFile(wire_src, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(src, dest.name)
    transfers = []
    rejected = []
    callbacks = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path)
            if audio and path.path == "/api":
                from urllib.parse import parse_qs

                fields = parse_qs(path.query)
                if (
                    fields.get("t"),
                    fields.get("artist"),
                    fields.get("album"),
                    fields.get("cat"),
                ) != (["music"], ["Test Artist"], ["Test Album"], ["3040"]):
                    self.send_error(400)
                    return
                self.reply(
                    json.dumps(
                        {
                            "channel": {
                                "item": {
                                    "title": "Test Artist - Test Album [FLAC]",
                                    "size": src.stat().st_size,
                                    "link": base + "/fixture",
                                }
                            }
                        }
                    ).encode()
                )
                return
            if path.path != "/fixture" or native:
                self.send_error(404)
                return
            self.reply(src.read_bytes())

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            request = json.loads(raw)
            if self.path == "/api/webhooks/usenet":
                assert not self.headers.get("X-Webhook-Secret")
                callbacks.append((self.headers.get(service_auth.HEADER), raw))
                self.reply(b"{}")
                return
            if (
                self.path != "/api/jobs"
                or request.get("nzb_url") != base + "/fixture"
                or rejected
            ):
                self.send_error(503)
                return
            with urlopen(base + "/fixture", timeout=5) as response:
                dest.write_bytes(response.read())
            transfers.append(dest)
            self.reply(
                json.dumps(
                    {
                        "id": request["job_id"],
                        "status": "queued",
                        "name": request["name"],
                    }
                ).encode()
            )

        def reply(self, data):
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        base = f"http://127.0.0.1:{server.server_port}"
        if native:
            use_inline_nzb(monkeypatch, base + "/fixture", wire_src, wire_dest, title)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with (
                native_downloader(wire_src, wire_dest, transfers, base)
                if native
                else nullcontext(base) as host
            ):
                yield base, src, dest, transfers, rejected, host, callbacks
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("scenario", ["native"])
async def test_native_rejects_loopback_descriptors(local_transfer):
    base, _, _, transfers, _, host, callbacks = local_transfer
    async with httpx.AsyncClient(
        base_url=host, auth=service_auth.DownloaderAuth("usenet"), trust_env=False
    ) as client:
        for origin in (base, base.replace("http://", "https://")):
            response = await client.post(
                "/api/jobs",
                json={"name": "Blocked", "nzb_url": origin + "/fixture"},
            )
            assert response.status_code == 400
            assert response.json()["descriptor_error"] == "invalid_url"
            assert origin not in response.text
        assert (await client.get("/api/jobs")).json() == []
    assert not transfers and not callbacks


async def signed_completion(callbacks, scenario, release, src):
    for _ in range(50):
        if callbacks:
            break
        await asyncio.sleep(0.05)
    ((signature, raw),) = callbacks
    assert signature and "loopback-secret" not in signature
    if scenario == "archive":
        assert json.loads(raw)["archive"] == {
            "title": release.title,
            "size": src.stat().st_size,
        }
    else:
        assert "archive" not in json.loads(raw)
    return signature, raw


@pytest.mark.parametrize(
    "scenario", ["direct", "retry", "expired", "native", "archive"]
)
async def test_request_download_import(
    scenario, db_session, test_user, test_superuser, monkeypatch, local_transfer
):
    from unittest.mock import AsyncMock

    db = db_session
    base, src, dest, transfers, rejected, host, callbacks = local_transfer
    if scenario in ("retry", "expired"):
        rejected.append(True)
    movie = MediaItem(guid=uuid4(), media_type=MediaType.MOVIES, title="Test Movie")
    release = MediaRelease(
        guid=uuid4(),
        media_item_guid=movie.guid,
        title="Test.Movie.720p.WEB-DL",
        release_metadata={"resolution": "720p", "source": "webdl"},
    )
    link = MediaReleaseLink(
        media_release_guid=release.guid, link_type="nzb", link=base + "/fixture"
    )
    downloader = Downloader(
        guid=uuid4(), host=host, type="usenet_downloader", api_key="", label="Loopback"
    )
    db.add_all([movie, release, link, downloader])
    await db.commit()
    app = FastAPI()
    app.include_router(acquisition.router, prefix="/api/acquisition")
    app.include_router(webhooks.router, prefix="/api/webhooks")
    monkeypatch.setenv(
        "DOWNLOADER_MOUNT_MAP",
        json.dumps({"usenet": [str(dest.parent), str(dest.parent)]}),
    )
    actor = test_user
    app.dependency_overrides[deps.get_db_session] = lambda: db
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    app.dependency_overrides[deps.get_user_permissions] = lambda: SimpleNamespace(
        allowed_libraries=["movies"]
    )

    @asynccontextmanager
    async def session():
        yield db

    async def probe(path):
        return structure_probe_data(
            json.loads(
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
                        path,
                    ],
                )
            )
        )

    monkeypatch.setattr(worker.sessionmanager, "session", session)
    monkeypatch.setattr(get_plugin_instance("MOVIES"), "probe_media_file", probe)
    monkeypatch.setattr(
        "streamarr.infrastructure.messaging.redis_event.get_redis_event_service",
        lambda: AsyncMock(),
    )
    queue = []
    for task in (acquire_request, worker.add_download):

        async def submit(*args, job=task):
            queue.append((job, args))

        monkeypatch.setattr(task, "kiq", submit)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test/api/acquisition/"
    ) as c:
        url = f"item/{movie.guid}/requests"
        assert (await c.post(url, json={})).status_code == 409
        await SettingsService(db).set("plugin.movies.enable_on_demand_downloads", False)
        assert (await c.post(url, json={"quality": "hd"})).status_code == 422
        response = await c.post(url, json={"text": "Please add this title."})
        assert response.status_code == 200, response.text
        case = response.json()
        assert case["status"] == "pending" and not queue
        action = "requests/" + case["guid"]
        assert (await c.post(action, json={"action": "approve"})).status_code == 403
        actor = test_superuser
        assert (await c.post(action, json={"action": "approve"})).json()[
            "status"
        ] == "queued"
        assert len(queue) == 1
        for expected in [acquire_request, worker.add_download]:
            job, args = queue.pop(0)
            assert job is expected
            await job(*args)
        if rejected:
            assert not transfers
            pending = (await db.scalars(select(Download))).one()
            assert pending.status == DownloadStatus.PENDING and pending.error_reason
            pending.created_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(
                minutes=12 if scenario == "retry" else 390
            )
            await db.commit()
            rejected.clear()
            result = await worker.retry_stuck_downloads()
            if scenario == "expired":
                assert result["failed"] == 1 and not queue
                assert (await c.get("requests")).json()[0]["entry"][
                    "status"
                ] == "waiting"
                return
            assert result["retried"] == 1
            job, args = queue.pop(0)
            await job(*args)
            assert pending.error_reason is None
            assert pending.external_id == str(pending.guid)
        download = (await db.scalars(select(Download))).one()
        assert download.status == DownloadStatus.QUEUED
        assert not queue
        if scenario in ("native", "archive"):
            async with httpx.AsyncClient(
                auth=service_auth.DownloaderAuth("usenet")
            ) as native:
                for _ in range(200):
                    job = (
                        await native.get(host + "/api/jobs/" + download.external_id)
                    ).json()
                    if job["status"] in ("failed", "completed"):
                        break
                    await asyncio.sleep(0.1)
            assert job["status"] == "completed", job
            (dest,) = dest.parent.rglob(dest.name)
        assert len(transfers) == 1 and src.read_bytes() == dest.read_bytes()
        service = DownloadService(db)
        if scenario in ("native", "archive"):
            signature, raw = await signed_completion(callbacks, scenario, release, src)
            submit_import = AsyncMock()
            monkeypatch.setattr(worker.handle_completed_download, "kiq", submit_import)

            async def post_callback():
                response = await c.post(
                    "http://test/api/webhooks/usenet",
                    content=raw,
                    headers={
                        service_auth.HEADER: signature,
                        "Content-Type": "application/json",
                    },
                )
                assert response.status_code == 200, response.text
                return response.json()

            assert (await post_callback())["action"] == "import_queued"
            assert (await post_callback())["reason"] == "already_completed"
            submit_import.assert_awaited_once()
            original = submit_import.await_args.args
            # A temporary mount outage keeps the original trusted file list.
            with monkeypatch.context() as storage:
                storage.setattr(
                    "streamarr.modules.downloads.services.import_files.wait_for_mount",
                    AsyncMock(return_value=False),
                )
                await worker.handle_completed_download(*original)
            assert download.status == DownloadStatus.COMPLETED
            assert download.import_receipt["files"] == original[2]
            await worker.resume_imports(db, worker.handle_completed_download)
            submit_import.assert_awaited_once()
            download.import_due_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(
                seconds=1
            )
            await db.commit()
            await worker.resume_imports(db, worker.handle_completed_download)
            assert submit_import.await_count == 2
            assert submit_import.await_args.args == original
            await worker.handle_completed_download(*submit_import.await_args.args)
            assert download.status == DownloadStatus.IMPORTED
            assert download.import_due_at is None and download.import_receipt is None
            assert (await post_callback())["ignored"]
            assert submit_import.await_count == 2
        else:
            result = await service.handle_completed_download(
                download.external_id, str(dest.parent)
            )
            assert result["success"], result
        assert (
            await service.handle_completed_download(
                download.external_id, str(dest.parent)
            )
        )["already_imported"]
        assert (await db.scalars(select(MediaFile))).one().height == 720
        actor = test_user
        state = (await c.get("requests")).json()[0]["entry"]
        assert state["status"] == "available", state
        from streamarr.modules.downloads.services.downloader import DownloaderService
        from streamarr.modules.playback.services.play import resolve_play_action

        assert (
            await resolve_play_action(db, movie, movie.guid, actor.guid)
        ).status == "ready"
        assert "api_key" not in (await DownloaderService(db).get_all())[0].model_dump()
        await asyncio.to_thread(
            subprocess.run,
            ["ffmpeg", "-v", "error", "-xerror", "-i", str(dest), "-f", "null", "-"],
            check=True,
        )


@pytest.mark.usefixtures("media_runner")
@pytest.mark.parametrize("scenario", ["music"])
async def test_music_play_search_download_import(
    scenario, db_session, test_user, monkeypatch, local_transfer
):
    """First play, release search, second play, real NNTP, import, ready to listen."""
    assert scenario == "music"
    from unittest.mock import AsyncMock

    from streamarr.modules.acquisition.tasks import (
        auto_download_media_item,
        search_media_item_releases,
    )
    from streamarr.modules.indexers.models.indexer import Indexer, IndexerCategory
    from streamarr.modules.playback.services.availability import check_availability
    from streamarr.modules.playback.services.play import resolve_play_action

    db = db_session
    base, src, dest, transfers, _, host, callbacks = local_transfer
    artist = MediaItem(media_type=MediaType.ARTISTS, title="Test Artist")
    album = MediaItem(media_type=MediaType.ALBUMS, title="Test Album", parent=artist)
    song = MediaItem(
        media_type=MediaType.SONGS, title="Test Song", parent=album, sequence_number=1
    )
    indexer = Indexer(
        guid=uuid4(),
        type="newznab",
        label="Audio",
        host=base,
        api_key="fixture",
        categories=[
            IndexerCategory(
                guid=uuid4(),
                category_type="music",
                label="FLAC",
                newznab_category_id=3040,
            )
        ],
    )
    downloader = Downloader(
        guid=uuid4(), host=host, type="usenet_downloader", api_key="", label="Loopback"
    )
    db.add_all([song, indexer, downloader])
    await db.commit()

    @asynccontextmanager
    async def session():
        yield db

    async def loopback_only(url):
        assert url == base + "/api"

    monkeypatch.setattr(
        "streamarr.modules.indexers.clients.base.assert_safe_url", loopback_only
    )
    monkeypatch.setattr(worker.sessionmanager, "session", session)
    monkeypatch.setattr(
        "streamarr.infrastructure.messaging.redis_event.get_redis_event_service",
        lambda: AsyncMock(),
    )
    monkeypatch.setattr(
        "streamarr.modules.libraries.services.music_collection.children_changed",
        AsyncMock(),
    )
    tasks = (
        search_media_item_releases,
        auto_download_media_item,
        worker.add_music_download,
    )
    for task in tasks:
        monkeypatch.setattr(task, "kiq", AsyncMock())

    async def run(task):
        task.kiq.assert_awaited_once()
        await task(*task.kiq.await_args.args, **task.kiq.await_args.kwargs)

    first = await resolve_play_action(db, song, song.guid, test_user.guid)
    assert first.status == "searching"
    await run(search_media_item_releases)
    assert not transfers
    state = await check_availability(db, song, test_user.guid)
    assert state.status == "downloadable"
    second = await resolve_play_action(db, song, song.guid, test_user.guid)
    assert second.status == "downloading"
    auto_download_media_item.kiq.assert_not_awaited()
    await run(worker.add_music_download)
    download = (await db.scalars(select(Download))).one()
    assert download.status == DownloadStatus.QUEUED
    for _ in range(160):
        if callbacks:
            break
        await asyncio.sleep(0.05)
    assert len(callbacks) == 1 and len(transfers) == 1
    signature, raw = callbacks[0]
    timestamp = int(signature.split(".", 1)[0])
    assert signature == service_auth._signature("usenet", timestamp, "webhook", raw)
    (output,) = dest.parent.rglob(dest.name)
    assert output.read_bytes() == src.read_bytes()
    result = await DownloadService(db).handle_completed_download(
        download.external_id, str(output.parent)
    )
    assert result["success"], result
    assert result["tracks_imported"] == [str(song.guid)]
    row = (await db.scalars(select(MediaFile))).one()
    assert (
        row.media_item_guid == song.guid and row.codec == "flac" and row.duration == 1
    )
    assert row.quality == "lossless"
    assert (
        await resolve_play_action(db, song, song.guid, test_user.guid)
    ).status == "ready"

    # Check that a browser can seek in the exact file transferred by the
    # downloader. A ready response alone does not establish that it is readable.
    from streamarr.modules.playback.routes import stream
    from streamarr.modules.playback.schemas.play_token import PlayTokenCreate

    app = FastAPI()
    app.include_router(stream.router)
    monkeypatch.setattr(stream, "_ALLOWED_MEDIA_ROOTS", (output.parent,))
    token = await stream.get_play_token_service().create_token(
        PlayTokenCreate(
            user_guid=test_user.guid,
            content_type="music",
            content_id=song.guid,
            file_path=row.file_path,
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as browser:
        response = await browser.get(
            "/audio/file",
            params={"token": token.token},
            headers={"Range": "bytes=0-63"},
        )
        assert response.status_code == 206
        assert response.content == src.read_bytes()[:64]
        assert response.headers["content-type"] == "audio/flac"
        assert (await browser.get("/audio/file")).status_code == 401


def test_native_priority_and_compose_paths(monkeypatch):
    import yaml

    from streamarr.modules.downloads.routes.webhooks import map_download_path
    from streamarr.modules.downloads.services.downloader import DownloaderService

    native = SimpleNamespace(type="usenet_downloader")
    others = [
        SimpleNamespace(type=t) for t in ("sabnzbd", "torrent_downloader", "deluge")
    ]
    assert DownloaderService.compatible_clients([*others, native], "nzb") == [native]
    assert not DownloaderService.compatible_clients(others[1:], "nzb")
    monkeypatch.delenv("DOWNLOADER_MOUNT_MAP", raising=False)
    monkeypatch.setenv("STREAMARR_COMPOSE", "true")
    path = map_download_path("usenet", "/downloads/movie/video.mkv")
    assert path == "/usenet-downloads/movie/video.mkv"
    manifest = (
        Path(__file__).resolve().parents[4] / "deployment/docker/docker-compose.yml"
    )
    services = yaml.safe_load(manifest.read_text())["services"]
    for service in ("backend", "worker", "coordinator"):
        assert any(
            "/usenet/downloads:/usenet-downloads:" in mount
            for mount in services[service]["volumes"]
        )
    monkeypatch.delenv("STREAMARR_COMPOSE")
    assert map_download_path("usenet", "/downloads/movie") == "/downloads/movie"
