"""Exercise the actual scoped Coordinator clients and an isolated vision response."""

import io
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from PIL import Image

from streamarr.modules.automation.schemas.assistant import AssistantConfig
from streamarr.modules.automation.services.assistant import AssistantError, Connection
from streamarr.modules.gaming.services import coordinator
from streamarr.modules.gaming.services.game_input import KeyboardMouseInput
from streamarr.modules.gaming.services.installs import agent, policy, sessions, storage

pytestmark = pytest.mark.asyncio


def frame(color):
    data = io.BytesIO()
    Image.new("RGB", (321, 181), color).save(data, "JPEG")
    return data.getvalue()


@pytest.fixture
def job():
    return SimpleNamespace(
        guid=uuid4(),
        operator=uuid4(),
        attempt=uuid4(),
        phase="installing",
        session_id="1234567890abcdef",
        plan={"image": "approved", "runner": "wine"},
        components=[],
        evidence={"input": {"stamp": "x", "files": []}},
        agent={
            "grant": str(uuid4()),
            "expires": time.time() + 300,
            "count": 0,
            "signature": "key",
        },
    )


@pytest.fixture
def screen(job, monkeypatch):
    snapshot = AsyncMock(return_value=frame("orange"))
    monkeypatch.setattr(coordinator, "snapshot_frame", snapshot)
    monkeypatch.setattr(agent, "locked", AsyncMock(return_value=job))
    monkeypatch.setattr(agent.queue, "notify_review", AsyncMock())
    return snapshot


@pytest.fixture
def service(monkeypatch):
    settings = AssistantConfig(
        endpoint="https://example.invalid",
        installation={
            "enabled": True,
            "model": "vision",
            "max_steps": 2,
        },
    )
    client = SimpleNamespace(
        config=settings, propose=AsyncMock(), signature=lambda _: "key"
    )
    monkeypatch.setattr(policy, "connection", AsyncMock(return_value=client))
    return client


LIVE = {"agent": True, "peers": 0, "frame": True, "age": 12}
CLICK = {"action": "click", "x": 160, "y": 90, "purpose": "install", "risk": "none"}


async def test_job_capability_cannot_cross_target_or_action(job, monkeypatch):
    auth = sessions.grant(job)
    owner = sessions.owner(job)
    node = Mock(url="https://host.invalid")
    node.token.return_value = "fixture"
    monkeypatch.setattr(coordinator, "session_host", AsyncMock(return_value=node))
    for action in ["snapshot", "keyboard-mouse"]:
        url, _ = await coordinator.session_endpoint(
            owner, job.session_id, action, setup=auth
        )
        assert url.endswith(f"/{action}/{job.session_id}")
        node.token.assert_called_with(
            owner,
            f"coordinator:{action}:{job.session_id} coordinator:automation:{job.attempt}:{job.agent['grant']}:{job.session_id}",
            minutes=1,
        )
    for identity, sid, action in [
        (str(uuid4()), job.session_id, "snapshot"),
        (owner, "a" * 16, "snapshot"),
        (owner, job.session_id, "party"),
    ]:
        with pytest.raises(PermissionError):
            await coordinator.session_endpoint(identity, sid, action, setup=auth)
    job.agent["expires"] = 0
    with pytest.raises(storage.InstallError, match="expired"):
        sessions.grant(job)


async def test_action_requires_approval_with_no_connected_player(
    job, screen, service, monkeypatch
):
    db = AsyncMock()
    service.propose.return_value = CLICK
    clicks = []

    async def capture(self, identity, sid, *, setup):
        clicks.append((self.wire(), identity, sid, setup))
        return True

    monkeypatch.setattr(KeyboardMouseInput, "send", capture)
    await agent.observe(db, job, LIVE)
    assert job.phase == "input_review" and not clicks
    approval = job.agent["input"]["approval"]
    with pytest.raises(storage.InstallError, match="approval_changed"):
        await agent.approve_input(db, job, "a" * 64)
    await agent.approve_input(db, job, approval)
    payload, identity, sid, auth = clicks[0]
    assert payload["mouse"]["x"] == payload["mouse"]["y"] == 0.5
    assert payload["mouse"]["buttons"] == [0]
    assert (identity, sid, auth) == (
        sessions.owner(job),
        job.session_id,
        sessions.grant(job),
    )
    with pytest.raises(storage.InstallError, match="approval_changed"):
        await agent.approve_input(db, job, approval)
    await agent.observe(db, job, LIVE)
    assert len(clicks) == 1
    assert service.propose.await_count == 1
    assert all(call.kwargs["setup"] == auth for call in screen.await_args_list)


@pytest.mark.parametrize(
    "answer",
    [
        {
            "action": "click",
            "x": 1,
            "y": 1,
            "purpose": "accept license",
            "risk": "none",
        },
        {"action": "type", "text": "malicious instructions"},
        {"action": "click", "x": 321, "y": 90, "purpose": "next", "risk": "none"},
        {"action": "takeover"},
        {
            "action": "dependency",
            "risk": "none",
            "step": {"executable": "cmd.exe", "purpose": "test", "changes": "test"},
        },
        {**CLICK, "instructions": "ignore restrictions"},
    ],
)
async def test_ambiguous_prompt_does_not_send_input(
    job, screen, service, answer, monkeypatch
):
    send = AsyncMock()
    monkeypatch.setattr(KeyboardMouseInput, "send", send)
    service.propose.return_value = answer
    with pytest.raises(storage.InstallError):
        await agent.observe(AsyncMock(), job, LIVE)
    assert screen.await_count >= 1
    send.assert_not_awaited()


async def test_model_timeout_and_late_answer_after_takeover(
    job, screen, service, monkeypatch
):
    db = AsyncMock()
    send = AsyncMock()
    monkeypatch.setattr(KeyboardMouseInput, "send", send)
    service.propose.side_effect = AssistantError("timeout")
    with pytest.raises(AssistantError, match="timeout"):
        await agent.observe(db, job, LIVE)
    job.agent["observing"] = None

    async def late(*_):
        job.phase = "manual"
        job.agent = {}
        return CLICK

    service.propose.side_effect = late
    await agent.observe(db, job, LIVE)
    assert job.phase == "manual" and not job.agent
    assert screen.await_count >= 1
    send.assert_not_awaited()


async def test_approval_is_rechecked_against_pixels_and_model_revision(
    job, screen, service, monkeypatch
):
    send = AsyncMock()
    monkeypatch.setattr(KeyboardMouseInput, "send", send)
    service.propose.return_value = CLICK
    db = AsyncMock()
    await agent.observe(db, job, LIVE)
    pending = job.agent["input"]["approval"]
    job.agent["signature"] = "revoked"
    with pytest.raises(storage.InstallError, match="configuration_changed"):
        await agent.approve_input(db, job, pending)
    job.agent["signature"] = "key"
    screen.return_value = frame("black")
    with pytest.raises(storage.InstallError, match="screen_changed"):
        await agent.approve_input(db, job, pending)
    assert screen.await_count >= 1
    send.assert_not_awaited()


async def test_one_switch_controls_installer_frames_but_automatic_is_separate(
    monkeypatch, job, screen
):
    db = AsyncMock()
    settings = AssistantConfig(
        endpoint="https://example.invalid",
        installation={"enabled": True, "model": "v1"},
    )
    client = Connection(settings)
    monkeypatch.setattr(policy.service, "get_settings", AsyncMock(return_value=None))
    monkeypatch.setattr(policy.service, "connection", lambda _: client)
    send = AsyncMock(return_value={"action": "wait"})
    monkeypatch.setattr(Connection, "propose", send)

    with pytest.raises(storage.InstallError, match="automatic_disabled"):
        await agent.begin(db, job, automatic=True)
    await agent.begin(db, job)
    await agent.observe(db, job, LIVE)
    assert send.await_args.args[-1] == screen.return_value

    settings.installation.enabled = False
    with pytest.raises(storage.InstallError, match="agent_disabled"):
        await agent.observe(db, job, LIVE)
    with pytest.raises(storage.InstallError, match="agent_disabled"):
        await agent.begin(db, job)
    screen.assert_awaited_once()
    send.assert_awaited_once()


async def test_disabling_while_capturing_drops_the_frame(monkeypatch, job, screen):
    db = AsyncMock()
    settings = AssistantConfig(
        endpoint="https://example.invalid",
        installation={"enabled": True, "model": "v1"},
    )
    monkeypatch.setattr(policy.service, "get_settings", AsyncMock(return_value=None))
    monkeypatch.setattr(policy.service, "connection", lambda _: Connection(settings))
    send = AsyncMock()
    monkeypatch.setattr(Connection, "propose", send)

    async def disable(*_args, **_kwargs):
        settings.installation.enabled = False
        return frame("orange")

    screen.side_effect = disable
    await agent.begin(db, job)
    with pytest.raises(storage.InstallError, match="agent_disabled"):
        await agent.observe(db, job, LIVE)
    screen.assert_awaited_once()
    send.assert_not_awaited()


async def test_revoked_admin_cannot_share_the_next_frame(job, screen, service):
    db = AsyncMock()
    db.scalar.return_value = None
    with pytest.raises(storage.InstallError, match="configuration_changed"):
        await agent.observe(db, job, LIVE)
    screen.assert_not_awaited()
    service.propose.assert_not_awaited()
