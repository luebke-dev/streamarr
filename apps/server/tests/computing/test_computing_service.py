"""Host policy, job coordination and safe failure across multiple machines."""

import asyncio
import hashlib
import uuid
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from jose import jwt
from pydantic import ValidationError

from streamarr.modules.computing.services import computing, job_client, runners
from streamarr.modules.transcoding.formats import TranscodingDisallowedError
from streamarr.modules.transcoding.jobs.playback import TranscodeMonitorWorker
from streamarr.modules.transcoding.schemas.transcoding import TranscodingSession
from streamarr.modules.transcoding.services import transcoding_session as sessions
from tests.computing.fixtures import capabilities, gpu, node


@pytest.mark.asyncio
async def test_default_is_available_without_configuration(monkeypatch):
    monkeypatch.setattr(runners.SettingsService, "get", AsyncMock(return_value=[]))
    monkeypatch.setattr(runners.SettingsService, "get_many", AsyncMock(return_value={}))
    (primary,) = await runners.hosts(object())
    assert primary.id == runners.PRIMARY
    assert tuple(primary.policy.roles) == runners.ROLES
    assert primary.policy.video_gpu == primary.policy.gaming_gpu == "auto"


@pytest.mark.parametrize(
    "value",
    [
        "http://localhost",
        "http://user:token@private",
        "https://example.org/other",
        "https://node?key=a",
        "https://node#test",
        "http://127.0.0.1",
        "http://169.254.1.1",
        "http://example.org",
        "http://2130706433",
        "http://node:0",
        "ftp://node",
        "http://node:70000",
    ],
)
def test_control_endpoints_accept_no_paths_credentials_or_public_plaintext(value):
    with pytest.raises(ValueError):
        runners.endpoint(value)


@pytest.mark.parametrize(
    "name",
    [
        "http://coordinator:8009",
        "http://worker.internal:8009",
        "https://vpn.example.org",
    ],
)
def test_endpoint_normalization(name):
    assert runners.endpoint(name.upper() + "/") == name


@pytest.mark.parametrize(
    "bad",
    [
        {"video_gpu": "/dev/dri/renderD128"},
        {"gaming_gpu": "all"},
        {"max_transcodes": -1},
        {"max_transcodes": True},
        {"roles": ["gaming", "gaming"]},
        {"roles": ["jobs"]},
        {"roles": ["files"], "secret": "extra"},
        {"name": "bad\nname"},
    ],
)
def test_policy_is_scoped_and_typed(bad):
    with pytest.raises(ValidationError):
        runners.Policy(id="default", **bad)


@pytest.mark.parametrize(
    "values",
    [
        {"thread_count": -1},
        {"thread_count": 129},
        {"thread_count": False},
        {"hls_segment_duration": 1},
        {"hls_segment_duration": 61},
        {"default_crf": 52},
        {"default_crf": -1},
        {"max_resolution": "1920x1080"},
        {"allowed_video_codecs": []},
        {"allowed_video_codecs": ["unknown"]},
        {"allowed_audio_codecs": ["aac", "aac"]},
        {"ffmpeg_image": "lscr.io/linuxserver/ffmpeg-foreign:latest"},
        {"ffmpeg_image": "lscr.io/linuxserver/ffmpeg:bad..tag"},
        {"ffmpeg_image": "lscr.io/linuxserver/ffmpeg@sha256:123"},
        {"extra_flags": "extra"},
    ],
)
def test_invalid_transcoding_policy(values):
    with pytest.raises(ValidationError):
        node(transcoding=values)


def test_secrets_and_tickets_are_bound_to_node_and_scope():
    node_id = uuid.uuid4().hex
    url = "https://runner.example.org"
    secret = uuid.uuid4().hex
    stored = runners.Stored(
        id=node_id, url=url, sealed=runners.seal(node_id, url, secret)
    )
    host = runners.host(stored)
    assert secret not in repr(host) + repr(stored) + stored.model_dump_json()
    assert host.secret == secret
    claims = jwt.get_unverified_claims(
        host.token("owner", "coordinator:ws", session_id="abc")
    )
    assert (
        claims["sub"] == "owner"
        and claims["scope"] == "coordinator:ws"
        and claims["sid"] == "abc"
    )
    assert claims["exp"] - claims["iat"] == 120
    for changes in ({"url": "https://other.example.org"}, {"id": uuid.uuid4().hex}):
        with pytest.raises(runners.Unavailable):
            runners.host(stored.model_copy(update=changes)).headers()


@pytest.mark.asyncio
async def test_eligible_hosts_skip_offline_drained_and_unadvertised_roles(runner_pool):
    runner_pool(node(), None)
    runner_pool(node("a", roles=[]), capabilities())
    runner_pool(node("b"), capabilities(roles=["analysis"]))
    runner_pool(node("c", roles=["gaming"]), capabilities())
    active = runner_pool(node("d", roles=["files"]), capabilities())
    assert await runners.candidates("files") == [active]
    assert not await runners.candidates("video")


@pytest.mark.asyncio
async def test_separate_pins_allow_different_cards_for_games_and_video(runner_pool):
    video = gpu("b", roles=["video"])
    gaming = gpu("a", roles=["gaming"])
    primary = runner_pool(
        node(gaming_gpu=gaming.id, video_gpu=video.id),
        capabilities(devices=[gaming, video], transcodes=1),
    )
    cpu = runner_pool(node("b", video_gpu="cpu", gaming_gpu="cpu"), capabilities())
    assert await runners.candidates("gaming") == [primary, cpu]
    assert await runners.candidates("video", codec="h264") == [primary, cpu]
    assert await runners.candidates("video", codec="av1") == [cpu]
    runner_pool(primary, capabilities(devices=[gaming]))
    assert await runners.candidates("video", codec="h264") == [cpu]
    assert await runners.candidates("gaming") == [primary, cpu]
    assert primary in await runners.candidates("video", codec="copy")


@pytest.mark.asyncio
async def test_capacity_load_preference_and_rotation(runner_pool):
    busy = runner_pool(node(max_transcodes=1), capabilities(transcodes=1, games=2))
    first = runner_pool(node("a"), capabilities())
    other = runner_pool(node("b"), capabilities(transcodes=2))
    assert await runners.candidates("video", preferred=busy.id) == [first, other]
    assert await runners.candidates("video", preferred=other.id) == [other, first]
    assert busy not in await runners.candidates("gaming")
    ordered = [(await runners.candidates("files"))[0].id for _ in range(3)]
    assert len(set(ordered)) == 3


def http_error(status):
    response = httpx.Response(
        status, request=httpx.Request("POST", "http://runner/api/media/jobs")
    )
    return httpx.HTTPStatusError(
        "rejected", request=response.request, response=response
    )


@pytest.mark.parametrize(
    "error", [httpx.ConnectTimeout("down"), http_error(429), http_error(503)]
)
@pytest.mark.asyncio
async def test_rejection_before_start_can_be_reassigned(
    runner_pool, monkeypatch, error
):
    a = runner_pool(node(), capabilities())
    b = runner_pool(node("b", video_gpu="cpu", max_transcodes=3), capabilities())
    request = AsyncMock(side_effect=[error, httpx.Response(201)])
    monkeypatch.setattr(runners.Host, "request", request)
    body = {"session_id": "film"}
    host, _ = await runners.dispatch("video", "jobs", body, preferred=a.id)
    assert host is b
    assert request.await_args.kwargs["json"] == {**body, "gpu": "cpu", "limit": 3}
    assert body == {"session_id": "film"}


@pytest.mark.asyncio
async def test_tuning_is_isolated_across_retries(runner_pool, monkeypatch):
    image = "lscr.io/linuxserver/ffmpeg:7"
    first = runner_pool(
        node(transcoding={"thread_count": 0, "default_crf": 0, "ffmpeg_image": image}),
        capabilities(),
    )
    standby = runner_pool(
        node("b", transcoding={"hls_segment_duration": 2}), capabilities()
    )
    request = AsyncMock(side_effect=[http_error(429), httpx.Response(201)])
    monkeypatch.setattr(runners.Host, "request", request)
    hls = {"thread_count": 10, "hls_time": 6, "default_crf": 21}
    default_image = "lscr.io/linuxserver/ffmpeg:latest"
    body = {"image": default_image, "hls": hls.copy()}
    host, _ = await runners.dispatch("video", "jobs", body, preferred=first.id)
    assert host is standby
    a, b = [call.kwargs["json"] for call in request.await_args_list]
    assert a["hls"] == hls | {"thread_count": 0, "default_crf": 0}
    assert a["image"] == image
    assert b["hls"] == hls | {"hls_time": 2}
    assert b["image"] == default_image
    assert body == {"image": default_image, "hls": hls}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("video", "audio", "output", "source", "accepted"),
    [
        ("hevc", "aac", "1920x1080", (3840, 2160), True),
        ("hevc", "copy", "1080p", None, True),
        ("hevc", "aac", None, (1080, 1920), True),
        ("hevc", "aac", None, (3840, 2160), False),
        ("hevc", "aac", None, None, False),
        ("hevc", "aac", "2560x1080", None, False),
        ("hevc", "aac", "1440p", (1920, 1080), False),
        ("hevc", "aac", "bad", (1920, 1080), False),
        ("av1", "aac", "1280x720", None, False),
        ("hevc", "opus", "1280x720", None, False),
        ("copy", "aac", None, (3840, 2160), True),
        ("copy", "mp3", None, None, False),
    ],
)
async def test_preferred_host_respects_real_encoder_output(
    runner_pool, monkeypatch, video, audio, output, source, accepted
):
    preferred = runner_pool(
        node(
            transcoding={
                "allowed_video_codecs": ["h265"],
                "allowed_audio_codecs": ["aac"],
                "max_resolution": "1080p",
            }
        ),
        capabilities(),
    )
    alternate = runner_pool(node("b"), capabilities())
    request = AsyncMock(return_value=httpx.Response(201))
    monkeypatch.setattr(runners.Host, "request", request)
    hls = {"video_codec": video, "audio_codec": audio, "resolution": output}
    host, _ = await runners.dispatch(
        "video",
        "jobs",
        {"hls": hls},
        preferred=preferred.id,
        codec=video,
        source_size=source,
    )
    assert host is (preferred if accepted else alternate)
    request.assert_awaited_once()
    assert request.await_args.kwargs["json"]["hls"] == hls


@pytest.mark.asyncio
async def test_no_matching_runner_never_submits_or_affects_file_delivery(
    runner_pool, monkeypatch
):
    host = runner_pool(
        node(transcoding={"allowed_video_codecs": ["av1"]}), capabilities()
    )
    request = AsyncMock(return_value=httpx.Response(200))
    monkeypatch.setattr(runners.Host, "request", request)
    assert not await runners.candidates("video", codec="hevc")
    with pytest.raises(runners.Unavailable):
        await runners.dispatch("video", "jobs", {"hls": {"video_codec": "h264"}})
    request.assert_not_called()
    assert (await runners.dispatch("files", "files", {}))[0] is host
    assert request.await_args.kwargs["json"] == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [httpx.ReadTimeout("unknown"), http_error(409), httpx.WriteError("uncertain")],
)
async def test_timed_out_launch_or_busy_lease_is_never_replayed(
    runner_pool, monkeypatch, error
):
    runner_pool(node(), capabilities())
    runner_pool(node("b"), capabilities())
    request = AsyncMock(side_effect=error)
    monkeypatch.setattr(runners.Host, "request", request)
    with pytest.raises(runners.Unavailable):
        await runners.dispatch("video", "jobs", {})
    request.assert_awaited_once()


@pytest.mark.asyncio
async def test_inventory_query_includes_draining_and_distinguishes_unavailable(
    runner_pool, monkeypatch
):
    owner = runner_pool(node(roles=[]), capabilities())
    missing = runner_pool(node("b"), None)
    job = uuid.uuid4().hex

    async def request(self, method, path, **_options):
        if self.id == missing.id:
            raise httpx.ConnectError("offline")
        assert (method, path) == ("GET", "jobs")
        return httpx.Response(
            200,
            json=[
                {"task_id": job, "status": "running", "labels": {"content_id": "film"}}
            ],
        )

    monkeypatch.setattr(runners.Host, "request", request)
    rows, offline = await job_client.collect_jobs()
    assert offline == {missing.id}
    assert rows[0]["task_id"] == f"coordinator:{owner.id}:{job}"
    service = computing.ComputingService(object())
    assert not await service.get_tasks_by_label("content_id", "other")
    assert await service.get_tasks_by_label("content_id", "film") == rows
    with pytest.raises(runners.Unavailable):
        await service.terminate_task("coordinator:default:../bad")


@pytest.fixture
def launch_spec():
    return {
        "input_path": "/library/movie.mkv",
        "session_id": uuid.uuid4().hex,
        "content_id": str(uuid.uuid4()),
        "content_title": "Movie",
        "content_type": "movie",
        "user_guid": str(uuid.uuid4()),
        "user_name": "private",
        "video_codec": "h265",
        "audio_codec": "aac",
        "hls_time": 4,
        "video_bitrate": "5M",
        "audio_bitrate": "128k",
        "audio_stream_index": 2,
        "subtitle_stream_index": 1,
        "start_position": 10.5,
        "resolution": "1280x720",
        "burn_subtitles": True,
        "hdr_source": True,
        "dolby_vision_profile": 5,
    }


@pytest.mark.asyncio
async def test_recovery_checks_original_dimensions_and_reapplies_the_new_hosts_policy(
    runner_pool, monkeypatch, launch_spec
):
    a = runner_pool(
        node(transcoding={"thread_count": 4, "max_resolution": "1080p"}), capabilities()
    )
    b = runner_pool(
        node("b", transcoding={"default_crf": 18, "max_resolution": "4k"}),
        capabilities(),
    )
    monkeypatch.setattr(
        computing,
        "read_transcoding_settings",
        AsyncMock(return_value={"thread_count": 8, "default_crf": 24}),
    )
    request = AsyncMock(
        side_effect=[
            httpx.Response(201, json={"task_id": uuid.uuid4().hex}) for _ in range(2)
        ]
    )
    monkeypatch.setattr(runners.Host, "request", request)
    record = AsyncMock()
    with patch.object(sessions, "get_transcoding_session_service", return_value=record):
        async with computing.ComputingService(object()) as worker:
            await worker.start_transcoding(
                **(
                    launch_spec
                    | {
                        "resolution": None,
                        "video_bitrate": None,
                        "source_size": (1920, 1080),
                        "preferred_host": a.id,
                    }
                )
            )
        session = TranscodingSession.model_validate(
            record.create_session.await_args.args[0].model_dump(mode="json")
        )
        assert session.runner_id == a.id
        assert session.source_size == (1920, 1080)
        assert session.dolby_vision_profile == 5
        a.policy.transcoding.max_resolution = "720p"
        await TranscodeMonitorWorker._restart_fn(object())(session)
    assert record.create_session.await_args.args[0].runner_id == b.id
    before, after = [call.kwargs["json"]["hls"] for call in request.await_args_list]
    assert before["dolby_vision_profile"] == after["dolby_vision_profile"] == 5
    assert before["thread_count"] == 4 and before["default_crf"] == 24
    assert after["thread_count"] == 8 and after["default_crf"] == 18
    assert "source_size" not in after


@pytest.mark.asyncio
async def test_subtitle_burn_cannot_expand_server_codec_permissions(
    monkeypatch, launch_spec
):
    monkeypatch.setattr(
        computing,
        "read_transcoding_settings",
        AsyncMock(return_value={"allowed_video_codecs": ["h265"]}),
    )
    dispatch = AsyncMock()
    monkeypatch.setattr(runners, "dispatch", dispatch)
    async with computing.ComputingService(object()) as worker:
        with pytest.raises(TranscodingDisallowedError):
            await worker.start_transcoding(**(launch_spec | {"video_codec": "copy"}))
    dispatch.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_hls_uses_stable_job_address_and_rolls_back_untracked_launch(
    runner_pool, monkeypatch, launch_spec, fail
):
    device = gpu()
    host = runner_pool(node("b", video_gpu=device.id), capabilities(devices=[device]))
    task = uuid.uuid4().hex
    ref = f"coordinator:{host.id}:{task}"
    monkeypatch.setattr(
        computing,
        "read_transcoding_settings",
        AsyncMock(return_value={"thread_count": 3}),
    )
    monkeypatch.setattr(runners, "by_id", AsyncMock(return_value=host))
    request = AsyncMock(
        side_effect=[
            httpx.Response(201, json={"task_id": task, "gpu": device.id}),
            httpx.Response(204),
        ]
    )
    monkeypatch.setattr(runners.Host, "request", request)
    record = AsyncMock()
    with patch.object(sessions, "get_transcoding_session_service", return_value=record):
        async with computing.ComputingService(object()) as worker:
            if fail:
                record.create_session.side_effect = RuntimeError("Redis unavailable")
                with pytest.raises(RuntimeError, match="Redis"):
                    await worker.start_transcoding(**launch_spec)
                assert request.await_args.args == ("DELETE", f"jobs/{task}")
            else:
                assert await worker.start_transcoding(**launch_spec) == ref
                request.assert_awaited_once()
    spec = request.await_args_list[0].kwargs["json"]
    assert spec["hls"]["video_codec"] == "hevc" and spec["gpu"] == device.id
    assert (
        spec["hls"]["audio_stream_index"] == 2
        and spec["hls"]["subtitle_stream_index"] == 1
    )
    assert spec["hls"]["hdr_source"] and spec["hls"]["burn_subtitles"]
    assert spec["hls"]["dolby_vision_profile"] == 5
    assert (
        not {"user_guid", "user_name", "content_title", "command", "volumes", "output"}
        & spec.keys()
    )
    info = record.create_session.await_args.args[0]
    assert (
        info.container_id == ref and info.runner_id == host.id and info.gpu == device.id
    )


@pytest.mark.asyncio
async def test_sprite_generation_respects_shared_cache_and_busy_lease(
    monkeypatch, tmp_path
):
    source = tmp_path / "film.mkv"
    source.write_bytes(b"sample")
    service = computing.ComputingService(object())
    request = AsyncMock(side_effect=http_error(409))
    monkeypatch.setattr(runners, "dispatch", request)
    with patch(
        "streamarr.modules.playback.services.trickplay.is_complete", return_value=False
    ):
        assert await service.start_trickplay_generation(str(source), "s1") is None
        assert request.await_args.args[:2] == ("analysis", "jobs")
    with (
        patch(
            "streamarr.modules.playback.services.trickplay.is_complete",
            return_value=True,
        ),
        patch("streamarr.modules.playback.services.trickplay.mark_used") as touch,
    ):
        assert await service.start_trickplay_generation(str(source), "s2") is None
        touch.assert_called_once()
    request.assert_awaited_once()


@pytest.mark.asyncio
async def test_docker_gateway_is_resolved_for_nginx(monkeypatch):
    proxy = runners.Host(
        runners.Policy(id="default"), "http://host.docker.internal:8009", "test"
    )
    monkeypatch.setattr(runners.socket, "gethostbyname", lambda _: "172.17.0.1")
    assert await runners.proxy_origin(proxy) == "http://172.17.0.1:8009"
    ordinary = node("a")
    assert await runners.proxy_origin(ordinary) == ordinary.url

    def missing(_name):
        raise OSError("no such host")

    monkeypatch.setattr(runners.socket, "gethostbyname", missing)
    with pytest.raises(runners.Unavailable):
        await runners.proxy_origin(proxy)


@pytest.mark.asyncio
async def test_old_gpu_assignments_are_kept_on_their_host(monkeypatch):
    card = gpu("f", vendor="NVIDIA")
    card.aliases = [hashlib.sha256(b"legacy/nvidia:2").hexdigest()[:16]]
    inv = capabilities(devices=[card])
    assert "aliases" not in inv.model_dump()["devices"][0]
    monkeypatch.setattr(runners.Host, "sample", AsyncMock(return_value=inv))
    monkeypatch.setattr(runners.SettingsService, "get", AsyncMock(return_value=[]))
    old = {
        "transcoding.hardware_acceleration_device": "nvidia:2",
        "coordinator.render_node": "gpu:" + "b" * 16,
    }
    monkeypatch.setattr(
        runners.SettingsService, "get_many", AsyncMock(return_value=old)
    )
    (primary,) = await runners.hosts(object())
    assert primary.policy.video_gpu == card.id
    assert primary.policy.gaming_gpu == "b" * 16
    old["transcoding.hardware_acceleration_device"] = "nvidia:3"
    (primary,) = await runners.hosts(object())
    assert primary.gpu("video", inv, "h264") is None
    old["transcoding.hardware_acceleration"] = False
    (primary,) = await runners.hosts(object())
    assert primary.policy.video_gpu == "cpu"


@pytest.mark.asyncio
async def test_concurrent_discovery_and_offline_cooldown(monkeypatch):
    item = node("d")
    ok = httpx.Response(200, json=capabilities().model_dump())
    query = AsyncMock(side_effect=[httpx.ConnectTimeout("offline"), ok])
    monkeypatch.setattr(runners.Host, "request", query)
    assert not any(await asyncio.gather(*(item.sample(fresh=True) for _ in range(10))))
    assert await item.sample() is None
    query.assert_awaited_once()
    assert await item.sample(fresh=True)
    assert await item.sample()
    assert query.await_count == 2


@pytest.mark.asyncio
async def test_recovery_skips_second_timeout_but_refreshes_a_healthy_owner(monkeypatch):
    owner = node("e", max_transcodes=1)
    standby = node("f")
    monkeypatch.setattr(runners, "_samples", {})
    monkeypatch.setattr(runners, "_unavailable", {})
    monkeypatch.setattr(runners, "hosts", AsyncMock(return_value=[owner, standby]))
    checked = []
    occupied = False

    async def inventory(self, method, path, **_kwargs):
        assert method == "GET"
        if path == "jobs":
            assert self.id == owner.id
            raise httpx.ReadTimeout("runner disconnected")
        assert path == "capabilities"
        checked.append(self.id)
        caps = capabilities(transcodes=int(occupied and self.id == owner.id))
        return httpx.Response(200, json=caps.model_dump())

    monkeypatch.setattr(runners.Host, "request", inventory)
    assert await job_client.collect_jobs(owners={owner.id}) == ([], {owner.id})
    assert await runners.candidates("video", preferred=owner.id, fresh=True) == [
        standby
    ]
    assert checked == [standby.id]

    # The admin refresh succeeds. A stale snapshot still advertises a free
    # slot, but the next job must re-check the real capacity on both hosts.
    assert await owner.sample(fresh=True)
    occupied = True
    checked.clear()
    assert await runners.candidates("video", preferred=owner.id, fresh=True) == [
        standby
    ]
    assert sorted(checked) == [owner.id, standby.id]


@pytest.mark.asyncio
async def test_file_grants_do_not_wait_for_an_unresponsive_runner(
    runner_pool, monkeypatch
):
    slow = runner_pool(node("b"), capabilities())
    ready = runner_pool(node(), capabilities())
    waiting = asyncio.Event()
    dismissed = asyncio.Event()

    async def lookup(self, **_kwargs):
        if self is slow:
            waiting.set()
            try:
                await asyncio.Event().wait()
            finally:
                dismissed.set()
        await waiting.wait()
        return capabilities()

    monkeypatch.setattr(runners.Host, "sample", lookup)
    request = AsyncMock(return_value=httpx.Response(200))
    monkeypatch.setattr(runners.Host, "request", request)
    async with asyncio.timeout(1):
        chosen, _ = await runners.dispatch("files", "files", {"path": "/library/x.mkv"})
    assert chosen == ready and dismissed.is_set()
    request.assert_awaited_once()


@pytest.mark.asyncio
async def test_missing_file_retries_only_after_the_first_grant_fails(
    runner_pool, monkeypatch
):
    first = runner_pool(node(), capabilities())
    second = runner_pool(node("b"), capabilities())
    retry = asyncio.Event()
    calls = []

    async def lookup(self, **_kwargs):
        if self is second:
            await retry.wait()
        return capabilities()

    async def grant(self, *_args, **_kwargs):
        calls.append(self.id)
        if self is first:
            retry.set()
            raise http_error(404)
        return httpx.Response(200)

    monkeypatch.setattr(runners.Host, "sample", lookup)
    monkeypatch.setattr(runners.Host, "request", grant)
    async with asyncio.timeout(1):
        chosen, _ = await runners.dispatch("files", "files", {"path": "/library/x.mkv"})
    assert chosen == second and calls == [first.id, second.id]
