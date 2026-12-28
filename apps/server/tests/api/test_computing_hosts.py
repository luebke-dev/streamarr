from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.routes import coordinator
from streamarr.modules.settings.services.store import SettingsService
from tests.computing.fixtures import capabilities, gpu, node

URL = "/api/computing/hosts"


@pytest.fixture
def registration():
    return {
        "name": "Second host",
        "url": "https://worker.example.org",
        "secret": uuid4().hex,
    }


async def test_hosts_only_admin(client, user_headers, registration):
    for method, suffix in [
        ("GET", ""),
        ("POST", ""),
        ("PUT", "/default"),
        ("DELETE", "/default"),
    ]:
        body = (
            registration
            if method == "POST"
            else {"id": "default"}
            if method == "PUT"
            else None
        )
        response = await client.request(
            method, URL + suffix, json=body, headers=user_headers
        )
        assert response.status_code == 403
        assert registration["secret"] not in response.text


async def test_verify_before_registering_and_never_serialize_credential(
    client, db_session, admin_headers, registration, monkeypatch
):
    sample = AsyncMock(return_value=None)
    monkeypatch.setattr(runners.Host, "sample", sample)
    for invalid in (
        {"secret": registration["secret"]},
        dict(registration, url="http://localhost"),
        dict(registration, secret="short"),
        dict(registration, other_parameter=True),
    ):
        rejected = await client.post(URL, headers=admin_headers, json=invalid)
        assert rejected.status_code == 422 and invalid["secret"] not in rejected.text
    sample.assert_not_called()
    fail = await client.post(URL, headers=admin_headers, json=registration)
    assert fail.status_code == 422 and registration["secret"] not in fail.text
    assert len(await runners.registry(db_session)) == 1
    sample.return_value = capabilities()
    created = await client.post(URL, headers=admin_headers, json=registration)
    assert created.status_code == 201
    assert not created.json()["roles"] and not created.json()["builtin"]
    assert (
        await client.post(URL, headers=admin_headers, json=registration)
    ).status_code == 409
    listed = await client.get(URL, headers=admin_headers)
    assert listed.status_code == 200 and "no-store" in listed.headers["cache-control"]
    assert [i["builtin"] for i in listed.json()] == [True, False]
    for response in (created, listed):
        assert registration["secret"] not in response.text
        assert "sealed" not in response.text and "secret" not in response.text
    assert registration["secret"] not in str(
        await SettingsService(db_session).get(runners.STORAGE_KEY)
    )
    target = await runners.by_id(created.json()["id"], db_session)
    assert target.secret == registration["secret"]


async def test_per_host_revision_role_and_gpu_validation(
    client, admin_headers, monkeypatch
):
    video = gpu("b", roles=["video"])
    game = gpu("c", roles=["gaming"])
    sample = AsyncMock(return_value=capabilities(devices=[video, game]))
    monkeypatch.setattr(runners.Host, "sample", sample)
    url = URL + "/default"
    body = {
        "id": "default",
        "roles": ["video", "gaming"],
        "video_gpu": video.id,
        "gaming_gpu": game.id,
        "max_transcodes": 3,
    }
    for invalid in [
        {"video_gpu": game.id},
        {"gaming_gpu": video.id},
        {"id": uuid4().hex},
        {"max_transcodes": -1},
        {"roles": ["video", "video"]},
        {"video_gpu": "/dev/dri/renderD128"},
    ]:
        assert (
            await client.put(url, headers=admin_headers, json=body | invalid)
        ).status_code == 422
    saved = await client.put(url, headers=admin_headers, json=body)
    assert saved.status_code == 200 and saved.json()["revision"] == 1
    assert (
        saved.json()["gaming_gpu"] == game.id and saved.json()["video_gpu"] == video.id
    )
    assert (await client.put(url, headers=admin_headers, json=body)).status_code == 409
    sample.return_value = None
    body["revision"] = 1
    assert (
        await client.put(
            url, headers=admin_headers, json=body | {"roles": ["analysis"]}
        )
    ).status_code == 409
    assert (
        await client.put(url, headers=admin_headers, json=body | {"roles": []})
    ).status_code == 200
    assert (await client.delete(url, headers=admin_headers)).status_code == 409


async def test_drain_before_delete(client, admin_headers, registration, monkeypatch):
    sample = AsyncMock(return_value=capabilities())
    monkeypatch.setattr(runners.Host, "sample", sample)
    created = await client.post(
        URL, headers=admin_headers, json={**registration, "roles": ["video"]}
    )
    ident = created.json()["id"]
    url = URL + "/" + ident
    assert (await client.delete(url, headers=admin_headers)).status_code == 409
    sample.return_value = capabilities(transcodes=1)
    assert (
        await client.put(url, headers=admin_headers, json={"id": ident, "roles": []})
    ).status_code == 200
    assert (await client.delete(url, headers=admin_headers)).status_code == 409
    sample.return_value = capabilities()
    assert (await client.delete(url, headers=admin_headers)).status_code == 204
    assert (await client.delete(url, headers=admin_headers)).status_code == 404


async def test_transcoding_is_revisioned_per_host_and_can_return_to_defaults(
    client, db_session, admin_headers, monkeypatch, registration
):
    sample = AsyncMock(return_value=capabilities())
    monkeypatch.setattr(runners.Host, "sample", sample)
    remote = await client.post(URL, headers=admin_headers, json=registration)
    ident = remote.json()["id"]
    url = f"{URL}/{ident}"
    policy = {
        "id": ident,
        "roles": ["video"],
        "video_gpu": "cpu",
        "max_transcodes": 2,
        "transcoding": {
            "thread_count": 0,
            "hls_segment_duration": 3,
            "default_crf": 18,
            "ffmpeg_image": "lscr.io/linuxserver/ffmpeg:7.1",
            "allowed_video_codecs": ["h264", "h265"],
            "allowed_audio_codecs": ["aac"],
            "max_resolution": "1440p",
        },
    }
    saved = await client.put(url, headers=admin_headers, json=policy)
    assert saved.status_code == 200
    assert saved.json()["transcoding"] == policy["transcoding"]
    assert (
        await client.put(url, headers=admin_headers, json=policy)
    ).status_code == 409
    hosts = await runners.hosts(db_session)
    assert hosts[0].policy.transcoding.max_resolution is None
    assert hosts[1].policy.transcoding.thread_count == 0
    assert hosts[1].policy.transcoding.max_resolution == "1440p"
    assert hosts[1].secret == registration["secret"]
    assert registration["secret"] not in saved.text
    sample.return_value = None
    reset = await client.put(
        url, headers=admin_headers, json=policy | {"revision": 1, "transcoding": {}}
    )
    assert reset.status_code == 200 and reset.json()["max_transcodes"] == 2
    assert all(value is None for value in reset.json()["transcoding"].values())
    assert (await runners.hosts(db_session))[1].policy.transcoding.thread_count is None


async def test_phone_channel_requires_a_dedicated_grant(client, monkeypatch):
    active = node("b", roles=[])
    sid, owner = uuid4().hex[:16], str(uuid4())
    record = {"user_id": owner, "runner_id": active.id}
    monkeypatch.setattr(
        coordinator, "get_session_record", AsyncMock(return_value=record)
    )
    monkeypatch.setattr(runners, "by_id", AsyncMock(return_value=active))
    for subject, scope, channel in [
        (owner, "coordinator:ws", "/pad"),
        (owner, "coordinator:ws coordinator:guest", "/pad"),
        (owner, "coordinator:ws coordinator:pad", ""),
        (owner, "coordinator:ws coordinator:ask", "/preview"),
        (owner, "coordinator:ws coordinator:ask coordinator:pad", "/pad"),
        ("not-a-lobby", "coordinator:ws coordinator:ask", "/pad"),
    ]:
        bound = f"{channel[1:]}:{sid}" if channel else sid
        token = active.token(subject, scope, session_id=bound)
        response = await client.get(
            "/api/coordinator/signal-target",
            headers={
                "x-streamarr-signal-path": f"/api/coordinator-ws/{sid}{channel}",
                "sec-websocket-protocol": "coordinator, " + token,
            },
        )
        assert response.status_code == 403
        assert "x-streamarr-runner" not in response.headers


@pytest.mark.parametrize("preview", [False, True])
async def test_websocket_routing_requires_owner_runner_and_scoped_session_ticket(
    client, monkeypatch, preview
):
    active = node("b", roles=[])
    sid = uuid4().hex[:16]
    record = {"user_id": "me", "runner_id": active.id}
    by_id = AsyncMock(return_value=active)
    monkeypatch.setattr(
        coordinator, "get_session_record", AsyncMock(return_value=record)
    )
    monkeypatch.setattr(runners, "by_id", by_id)
    route = "/api/coordinator-ws/" + sid + ("/preview" if preview else "")
    target = "/api/coordinator/signal-target"
    bound = "preview:" + sid if preview else sid
    token = active.token("me", "coordinator:ws", session_id=bound)
    path = {"x-streamarr-signal-path": route}
    if preview:
        remote = path | {"x-streamarr-remote": "1"}
        direct = await client.get(
            target, headers=remote | {"authorization": "Bearer " + token}
        )
        assert direct.status_code == 403
        link_token = active.token(
            "me", "coordinator:ws", session_id=bound, preview={"via_link": True}
        )
        link = await client.get(
            target, headers=remote | {"authorization": "Bearer " + link_token}
        )
        assert link.status_code == 204
    for invalid in [
        "",
        active.token("me", "coordinator:ws", session_id="other"),
        active.token("someone", "coordinator:ws", session_id=bound),
        active.token("me", "coordinator:media", session_id=bound),
        active.token("me", "coordinator:ws", session_id=bound, minutes=-5),
        active.token(
            "me", "coordinator:ws", session_id=sid if preview else "preview:" + sid
        ),
        token + "altered",
    ]:
        denied = await client.get(
            target, headers={**path, "authorization": "Bearer " + invalid}
        )
        assert denied.status_code == 403 and "x-streamarr-runner" not in denied.headers
    for extra in [
        {"authorization": "Bearer " + token},
        {"sec-websocket-protocol": "coordinator, " + token},
    ]:
        ok = await client.get(target, headers=path | extra)
        assert ok.status_code == 204 and ok.headers["x-streamarr-runner"] == active.url
        assert not ok.content
    by_id.assert_awaited_with(active.id)


async def test_fixed_valve_sandbox_is_operator_gated_and_independently_revocable(
    client, admin_headers, user_headers, monkeypatch
):
    caps = capabilities()
    sample = AsyncMock(return_value=caps)
    monkeypatch.setattr(runners.Host, "sample", sample)
    url = URL + "/default"
    body = {"id": "default", "roles": ["gaming"], "steam_apparmor": True}
    assert (await client.put(url, headers=user_headers, json=body)).status_code == 403
    assert (await client.put(url, headers=admin_headers, json=body)).status_code == 409
    caps.valve_apparmor = True
    assert (
        await client.put(url, headers=admin_headers, json=body | {"apparmor": "custom"})
    ).status_code == 422
    caps.runtime = "kubernetes"
    assert (await client.put(url, headers=admin_headers, json=body)).status_code == 409
    caps.runtime = "docker"
    saved = await client.put(url, headers=admin_headers, json=body)
    assert saved.status_code == 200 and saved.json()["steam_apparmor"]
    assert not saved.json()["proton_apparmor"]
    body.update(revision=1, proton_apparmor=True, steam_apparmor=False)
    saved = await client.put(url, headers=admin_headers, json=body)
    assert saved.status_code == 200 and saved.json()["proton_apparmor"]
    assert not saved.json()["steam_apparmor"]
    sample.return_value = None
    body.update(revision=2, proton_apparmor=False)
    assert (await client.put(url, headers=admin_headers, json=body)).status_code == 200


def test_valve_profile_is_only_attached_to_the_selected_workload():
    from streamarr.modules.gaming.services.coordinator import _valve_apparmor

    steam = {"STREAMARR_LAUNCHER": "steam", "STREAMARR_LAUNCHER_BINDING": str(uuid4())}
    proton = {"STREAMARR_GE_PROTON": "1"}
    policy = runners.Policy(id="default", steam_apparmor=True)
    assert _valve_apparmor(policy, steam, "profile")
    assert not _valve_apparmor(policy, proton, "game")
    assert not _valve_apparmor(policy, steam, f"guest:{uuid4().hex}")
    policy.steam_apparmor, policy.proton_apparmor = False, True
    assert _valve_apparmor(policy, proton, "game")
    assert not _valve_apparmor(policy, steam | proton, "profile")
    assert not _valve_apparmor(
        policy, steam | proton | {"STREAMARR_LAUNCHER": "other"}, "profile"
    )
