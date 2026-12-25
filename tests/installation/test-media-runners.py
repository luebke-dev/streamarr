"""Exercise an isolated Compose deployment with a second media runner.

Run via test-media-runners.sh. No credentials or media from a real instance.
"""

import asyncio
import base64
import fcntl
import os
import shutil
import uuid
from pathlib import Path

import httpx
import streamarr.runtime.models  # noqa: F401
from streamarr.core.database import sessionmanager
from streamarr.modules.admin.services.system_monitor import _runner_samples
from streamarr.modules.computing.services import runners
from streamarr.modules.computing.services.computing import ComputingService, job_request
from streamarr.modules.playback.schemas.play_token import PlayTokenCreate
from streamarr.modules.playback.services.tokens import get_play_token_service
from streamarr.modules.transcoding.services.transcode_lifecycle import (
    start_transcode_container,
)
from streamarr.modules.transcoding.services.transcoding_session import (
    get_transcoding_session_service,
)

TEST_FILE = Path("/library/movies/Motion Study (2025)/Motion Study (2025).webm")
ORIGIN = "http://frontend:3000/api/"
HOSTS = "computing/hosts"
RECOVERY = os.environ["CHECK_RECOVERY_ID"]


def check(response, status=200):
    assert response.status_code == status, (
        response.request.method,
        response.request.url.path,
        response.status_code,
    )
    return response


def policy(row, roles):
    keys = ("id", "revision", "name", "gaming_gpu", "video_gpu", "max_transcodes")
    return {k: row[k] for k in keys} | {"roles": roles}


async def test_signals(owner, node_id):
    """A ticket minted for one runner may be accepted only by that origin."""
    from streamarr.modules.gaming.services import coordinator

    sid = uuid.uuid4().hex[:16]
    node = await runners.by_id(node_id)
    await coordinator.record_session(
        user_id=owner, session_id=sid, media_id=str(uuid.uuid4()), runner_id=node_id
    )
    try:
        ticket = node.token(owner, "coordinator:ws", session_id=f"preview:{sid}")
        headers = {
            "Connection": "Upgrade",
            "Upgrade": "websocket",
            "Sec-WebSocket-Version": "13",
            "Sec-WebSocket-Key": base64.b64encode(os.urandom(16)).decode(),
            "Sec-WebSocket-Protocol": "coordinator, " + ticket,
        }
        async with httpx.AsyncClient(base_url=ORIGIN, trust_env=False, timeout=8) as ws:
            path = f"coordinator-ws/{sid}"
            # nginx forbids a replay against a different scope. The expected
            # 404 for this synthetic session comes from Coordinator after auth.
            check(await ws.get(path, headers=headers), 403)
            check(await ws.get(path + "/preview", headers=headers), 404)
            wrong = runners.builtin().token(
                owner, "coordinator:ws", session_id=f"preview:{sid}"
            )
            check(
                await ws.get(
                    path + "/preview",
                    headers=headers | {"Authorization": "Bearer " + wrong},
                ),
                403,
            )
    finally:
        await coordinator.release_session(sid)
    print("Signed websocket handoff and cross-runner rejection OK", flush=True)


async def token_for_job(owner, uid, sid):
    tokens = get_play_token_service()
    token = await tokens.create_token(
        PlayTokenCreate(
            user_guid=owner,
            content_type="movie",
            content_id=uid,
            file_path=str(TEST_FILE),
        )
    )
    assert await tokens.update_session_id(token.token, sid)
    return token.token


async def begin_recovery(api, owner, other):
    """Leave a live CPU encode on the disposable secondary before stopping it."""
    # Fast hosts can finish the short fixture while Compose is shutting down
    # the test client. Make the first segment available early and keep only
    # this secondary encode single-threaded. The recovery uses normal settings.
    check(
        await api.put(
            HOSTS + "/" + other["id"],
            json=policy(other, other["roles"])
            | {
                "video_gpu": "cpu",
                "transcoding": {"thread_count": 1, "hls_segment_duration": 2},
            },
        )
    )
    uid = uuid.uuid4()
    await token_for_job(owner, uid, RECOVERY)
    async with sessionmanager.session() as db:
        job = await start_transcode_container(
            db,
            str(TEST_FILE),
            session_id=RECOVERY,
            video_codec="h264",
            resolution="1280x720",
            user_guid=owner,
            content_type="movie",
            content_id=str(uid),
            preferred_host=other["id"],
        )
    assert job.startswith(f"coordinator:{other['id']}:")
    for _ in range(120):
        if Path(f"/temp/{RECOVERY}_000.ts").exists():
            break
        await asyncio.sleep(0.2)
    assert Path(f"/temp/{RECOVERY}_000.ts").exists()
    assert (await job_request(job))["status"] == "running"


async def verify_recovery(api, owner):
    sessions = get_transcoding_session_service()
    current = await sessions.get_session(RECOVERY)
    assert current and current.user_guid == owner
    # Exercise the actual deployed worker. Calling the monitor from the test
    # would mask a missing startup hook or an incorrect queue configuration.
    for _ in range(240):
        session = await sessions.get_session(RECOVERY)
        if session and session.runner_id != "default" and session.status == "completed":
            raise AssertionError("Fixture finished before the secondary was interrupted")
        if session and session.runner_id == "default":
            state = await job_request(session.container_id)
            if state["status"] in ("failed", "completed"):
                break
        await asyncio.sleep(0.25)
    else:
        raise AssertionError("Interrupted transcode did not recover")
    assert state["status"] == "completed" and session.retry_count == 1
    assert session.started_at == current.started_at
    tokens = get_play_token_service()
    [token] = [
        t for t in await tokens.get_user_tokens(owner) if t.session_id == RECOVERY
    ]
    playback = {"Authorization": "Bearer " + token.token}
    url = f"stream/{RECOVERY}"
    playlist = check(await api.get(url + "/playlist.m3u8", headers=playback)).text
    assert "#EXT-X-ENDLIST" in playlist
    segments = [s for s in playlist.splitlines() if s.endswith(".ts")]
    for name in (segments[0], segments[len(segments) // 2], segments[-1]):
        blob = check(await api.get(f"{url}/{name}", headers=playback))
        assert blob.content[:1] == b"G"
    check(await api.delete(url, headers=playback))
    assert await sessions.get_session(RECOVERY) is None
    assert await tokens.get_token(token.token) is None
    assert not list(Path("/temp").glob(f"{RECOVERY}_*.ts"))
    assert not Path(f"/temp/{RECOVERY}.m3u8").exists()
    print(
        "Interrupted job resumed on the primary with the original session and play token",
        flush=True,
    )


async def test_job(api, owner, node_id, expected_gpu="auto"):
    uid, sid = uuid.uuid4(), uuid.uuid4().hex
    source = str(TEST_FILE)
    # A connection loss does not prove that the writer has stopped. Simulate
    # the previous owner holding a lease through the same shared mount.
    lock = Path("/temp", f".runner-{sid}.lock")
    with lock.open("xb") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        try:
            await runners.dispatch(
                "video",
                "jobs",
                {
                    "session_id": sid,
                    "input_path": source,
                    "hls": {"video_codec": "h264"},
                },
            )
        except runners.Unavailable as exc:
            assert "writer" in str(exc)
        else:
            raise AssertionError("A second writer was admitted")
    lock.unlink()
    async with sessionmanager.session() as db:
        computing = ComputingService(db)
        probe = await computing.probe_media_file(source)
        assert (
            probe
            and len(probe["streams"]) == 2
            and probe["format"]["filename"] == source
        )
        print("Metadata OK", flush=True)
        job = await start_transcode_container(
            db,
            source,
            session_id=sid,
            video_codec="h264",
            resolution="320x180",
            user_guid=owner,
            content_type="movie",
            content_id=str(uid),
        )
        assert job.startswith(f"coordinator:{node_id}:")
        for _ in range(200):
            state = await job_request(job, db=db)
            if state["status"] in ("failed", "completed"):
                break
            await asyncio.sleep(0.2)
        assert state["status"] == "completed", state["status"]
        assert job in {
            j["task_id"]
            for j in await computing.get_tasks_by_label("content_id", str(uid))
        }
        current = await get_transcoding_session_service().get_session(sid)
        assert current and current.runner_id == node_id
        if expected_gpu != "auto":
            assert state["gpu"] == current.gpu == expected_gpu
        print("HLS job and status OK", flush=True)
    token = await token_for_job(owner, uid, sid)
    playback = {"Authorization": "Bearer " + token}
    direct = check(
        await api.get("stream/file", headers=playback | {"Range": "bytes=5-202"}), 206
    )
    with TEST_FILE.open("rb") as f:
        f.seek(5)
        assert direct.content == f.read(198)
    assert (
        direct.headers.get("content-range") == f"bytes 5-202/{TEST_FILE.stat().st_size}"
    )
    assert "x-accel-redirect" not in direct.headers
    check(
        await api.get("stream/file", headers=playback | {"Range": "bytes=999999999-"}),
        416,
    )
    check(
        await api.get("stream/file", headers={"Authorization": "Bearer invalid"}), 401
    )
    check(
        await api.get(
            "http://frontend:3000/_streamarr/media/http/media-secondary:8009/"
            + uuid.uuid4().hex
        ),
        404,
    )
    playlist = check(
        await api.get(f"stream/{sid}/playlist.m3u8", headers=playback)
    ).text
    assert playlist.splitlines().count("#EXT-X-START:TIME-OFFSET=0") == 1
    segment = next(s for s in playlist.splitlines() if s.endswith(".ts"))
    blob = check(await api.get(f"stream/{sid}/{segment}", headers=playback))
    assert (
        blob.content[:1] == b"G" and blob.content == Path("/temp", segment).read_bytes()
    )
    check(await api.get(f"stream/{sid}/other_000.ts", headers=playback), 403)
    assert (await get_transcoding_session_service().terminate_session(sid))["success"]
    await get_play_token_service().delete_token(token)
    print("Playlist, segment, byte ranges, denied and hidden routes OK", flush=True)


async def check_party(host):
    """Two independent accounts on the disposable stack, no real game required."""
    from streamarr.modules.users.schemas.user import UserCreate
    from streamarr.modules.users.services.user import UserService

    # As with the first admin, this local fixture has no mail service.
    password = uuid.uuid4().hex + "Aa1!"
    email = f"viewer-{uuid.uuid4().hex}@example.org"
    async with sessionmanager.session() as db:
        viewer = await UserService(db).create_user(
            UserCreate(first_name="Test", last_name="Viewer", email=email, password=password)
        )
        viewer.email_verified = True
        await db.commit()
    async with httpx.AsyncClient(base_url=ORIGIN, trust_env=False, timeout=15) as guest:
        auth = check(
            await guest.post("auth/local/login", json={"email": email, "password": password})
        ).json()
        guest.headers["Authorization"] = "Bearer " + auth["access_token"]
        party = check(await host.post("parties", json={"name": "Game night"}), 201).json()
        path = "parties/" + party["guid"]
        try:
            assert party["game_mode"] == "single"
            rooms = check(await guest.get("parties")).json()["parties"]
            entry = next(row for row in rooms if row["guid"] == party["guid"])
            assert not entry["is_member"] and "party_code" not in entry
            joined = check(
                await guest.post("parties/join", json={"party_id": party["guid"]})
            ).json()
            assert len(joined["members"]) == 2
            assert all(member["controller"] is None for member in joined["members"])
            mode = {"game_mode": "multi"}
            check(await guest.patch(path, json=mode), 403)
            check(await host.patch(path, json=mode))
            assert check(await guest.get(path)).json()["game_mode"] == "multi"
            check(await guest.delete(path + "/leave"), 204)
            members = check(await host.get(path)).json()["members"]
            # Keep disconnected seats for rejoining, but never count them as playing.
            assert [m["is_host"] for m in members if m["is_connected"]] == [True]
            rejoined = check(
                await guest.post("parties/join", json={"party_code": party["party_code"]})
            ).json()
            assert len(rejoined["members"]) == 2
            assert all(member["is_connected"] for member in rejoined["members"])
        finally:
            check(await host.delete(path), 204)
    print("Two accounts, spectator join, host-only game mode and departure passed", flush=True)


async def main():
    assert not any(shutil.which(x) for x in ("ffmpeg", "ffprobe"))
    assert not Path("/var/run/docker.sock").exists()
    async with httpx.AsyncClient(base_url=ORIGIN, trust_env=False, timeout=18) as api:
        assert (
            check(await api.get("install/status")).json()["site_name"] == "Launch test"
        )
        auth = check(
            await api.post(
                "auth/local/login",
                json={
                    "email": "setup@example.org",
                    "password": Path("/fixture/password").read_text().strip(),
                },
            )
        ).json()
        api.headers["Authorization"] = "Bearer " + auth["access_token"]
        owner = check(await api.get("auth/status")).json()["user"]["guid"]
        before = check(await api.get(HOSTS)).json()
        if os.environ.get("CHECK_OFFLINE_RUNNER") == "1":
            assert len(before) == 2
            primary, secondary = before
            assert (
                primary["id"] == "default"
                and secondary["url"] == "http://media-secondary:8009"
            )
            assert secondary["capabilities"] is None
            samples = {host["id"]: host for host in await _runner_samples()}
            assert samples[primary["id"]]["status"] == "ok"
            assert samples[secondary["id"]]["status"] == "unavailable"
            try:
                await verify_recovery(api, owner)
                await test_job(api, owner, primary["id"])
            finally:
                path = HOSTS + "/" + secondary["id"]
                check(await api.put(path, json=policy(secondary, [])))
                check(await api.delete(path), 204)
            assert len(check(await api.get(HOSTS)).json()) == 1
            print("Offline host skipped and host removal OK", flush=True)
            return
        await check_party(api)
        assert len(before) == 1 and before[0]["id"] == "default"
        assert set(before[0]["capabilities"]["roles"]) == {"files", "video", "analysis"}
        key = Path("/fixture/secondary").read_text().strip()
        address = "http://media-secondary:8009"
        info = {
            "name": "Test runner",
            "url": address,
            "secret": key,
            "roles": ["files", "analysis", "video"],
        }
        check(await api.post(HOSTS, json=info | {"secret": "invalid-key-" * 5}), 422)
        registered = check(await api.post(HOSTS, json=info), 201)
        assert key not in registered.text and "sealed" not in registered.text
        other = registered.json()
        other_url = f"{HOSTS}/{other['id']}"
        print("Authenticated discovery and independent credentials OK", flush=True)
        off = before[0]
        try:
            samples = {host["id"]: host for host in await _runner_samples()}
            assert set(samples) == {off["id"], other["id"]}
            assert all(
                s["status"] == "ok" and s["ram_total"] > 0 for s in samples.values()
            )
            assert all("secret" not in s and "url" not in s for s in samples.values())
            check(await api.delete(HOSTS + "/default"), 409)
            check(await api.delete(other_url), 409)
            check(
                await api.put(
                    other_url,
                    json=policy(other, other["roles"]) | {"video_gpu": "1" * 16},
                ),
                422,
            )
            off = check(
                await api.put(HOSTS + "/default", json=policy(before[0], []))
            ).json()
            check(await api.put(HOSTS + "/default", json=policy(before[0], [])), 409)
            selected = await runners.candidates("video", fresh=True)
            assert [h.id for h in selected] == [other["id"]]
            await test_signals(owner, other["id"])
            if os.environ.get("CHECK_GPU") == "1":
                assert not Path("/dev/dri").exists()
                gpus = other["capabilities"]["devices"]
                assert len(gpus) == 1 and gpus[0]["codecs"]["h264"]["encode"]
                card = gpus[0]["id"]
                await test_job(api, owner, other["id"], card)
                for choice in ("cpu", card):
                    other = check(
                        await api.put(
                            other_url,
                            json=policy(other, other["roles"]) | {"video_gpu": choice},
                        )
                    ).json()
                    await test_job(
                        api, owner, other["id"], None if choice == "cpu" else card
                    )
                print(
                    "Docker GPU discovery, automatic, CPU and pinned H.264 playback OK",
                    flush=True,
                )
            else:
                await test_job(api, owner, other["id"], None)
            await begin_recovery(api, owner, other)
        finally:
            check(
                await api.put(HOSTS + "/default", json=policy(off, before[0]["roles"]))
            )
        print("Host draining and restoration OK", flush=True)


asyncio.run(main())
