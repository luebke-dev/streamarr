"""Check the exact JSON example also passed through the Rust broker in its tests."""

import json
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
from jose import jwt

from streamarr.modules.gaming.services import coordinator
from streamarr.modules.gaming.services.coordinator import launch_session
from tests.gaming.fixtures.build_api import PIN, SETUP
from tests.gaming.fixtures.build_api import installation_flow as installation_flow

SETUP_REQUEST = (
    Path(__file__).resolve().parents[4]
    / "services/coordinator/src/runtime/control/fixtures/setup.json"
)


async def test_real_setup_wire_request_uses_job_owner_and_broker_contract(
    flow, monkeypatch
):
    from streamarr.modules.computing.services import runners

    for name in ("Setup.exe", "part1.bin", "part2.bin", "voice-selective-de.bin"):
        (flow.package.folder / name).write_bytes(b"MZfixture")
    await flow.begin()
    await flow.action("stage", plan=SETUP)
    assert await flow.run() == "prepared"
    host = await runners.by_id("default")
    requests = []

    async def remote(request):
        requests.append(request)
        return httpx.Response(200, json={"session_id": "7" * 16, "runner_pin": PIN})

    http = httpx.AsyncClient
    monkeypatch.setattr(
        coordinator.httpx,
        "AsyncClient",
        lambda **kw: http(transport=httpx.MockTransport(remote), **kw),
    )
    monkeypatch.setattr(coordinator, "record_session", AsyncMock())
    choose = AsyncMock(return_value=host)
    monkeypatch.setattr(coordinator, "select_game_host", choose)
    flow.package.start.side_effect = launch_session
    assert await flow.action("start") == "manual"
    choose.assert_awaited_once_with("default")
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST" and request.url.path == "/api/launch"
    body = json.loads(request.content)
    token = jwt.get_unverified_claims(
        request.headers["Authorization"].removeprefix("Bearer ")
    )
    assert token["sub"] == "setup-" + UUID(flow.version["attempt"]).hex
    assert set(token["scope"].split()) == {
        "coordinator:image",
        "coordinator:build:" + flow.version["attempt"],
    }
    contract = json.loads(SETUP_REQUEST.read_text())
    assert body["build"]["attempt"] == flow.version["attempt"]
    assert body["build"]["stamp"] == flow.details["stamp"]
    assert body["app_id"].startswith("guest:") and len(body["app_id"]) == 38
    assert (
        body["docker_image"].rsplit(":", 1)[0]
        == contract["docker_image"].rsplit(":", 1)[0]
    )
    for key in ["attempt", "stamp"]:
        contract["build"][key] = body["build"][key]
    contract.update(app_id=body["app_id"], docker_image=body["docker_image"])
    assert body == contract
