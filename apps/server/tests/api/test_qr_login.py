import hashlib
import secrets
from unittest.mock import AsyncMock

import httpx
import pytest

from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.auth.security.token_revocation import revoke_user_refresh_tokens
from streamarr.modules.link.services import cloud

APPROVE = "/api/auth/qr/approve"
EXCHANGE = "/api/auth/qr/exchange"
PENDING = "/api/auth/qr/pending"


@pytest.fixture(autouse=True)
def link(monkeypatch, tmp_path):
    monkeypatch.setenv("STREAMARR_CLOUD_DIR", str(tmp_path))
    cloud.key(create=True)
    request = AsyncMock(return_value={"connected": True, "reserved": True})
    monkeypatch.setattr(cloud, "request", request)
    return request


async def grant(client, headers):
    verifier = secrets.token_hex(32)
    challenge = hashlib.sha256(verifier.encode()).hexdigest()
    result = await client.post(
        APPROVE,
        json={"challenge": challenge, "slot": secrets.token_hex(32)},
        headers=headers,
    )
    assert result.status_code == 200
    assert set(result.json()) == {"grant"}
    return {**result.json(), "verifier": verifier, "device_id": "receiver"}


@pytest.mark.asyncio
async def test_unregistered_installation_never_approves(client, user_headers, link):
    body = {"challenge": "a" * 64, "slot": "b" * 64}
    (cloud.directory() / "identity").unlink()
    status = await client.get("/api/auth/status")
    assert status.json()["qr_login_enabled"] is False
    assert (
        await client.post(APPROVE, json=body, headers=user_headers)
    ).status_code == 403
    link.assert_not_called()
    assert cloud.key() is None

    cloud.key(create=True)
    link.return_value = {"connected": False}
    assert (await client.get("/api/auth/status")).json()["qr_login_enabled"] is False
    link.side_effect = httpx.HTTPStatusError(
        "unregistered",
        request=httpx.Request("POST", "https://link.test"),
        response=httpx.Response(403),
    )
    assert (
        await client.post(APPROVE, json=body, headers=user_headers)
    ).status_code == 403
    assert link.call_args.args[1:] == (
        "qr-reserve",
        cloud.encode(bytes.fromhex(body["slot"])),
    )


@pytest.mark.asyncio
async def test_qr_revoked_after_approval_even_with_cached_hint(
    client, user_headers, link
):
    for _ in range(2):
        assert (await client.get("/api/auth/status")).json()["qr_login_enabled"] is True
    link.assert_awaited_once()
    data = await grant(client, user_headers)
    link.return_value = {"connected": False}
    result = await client.post(PENDING, json={"verifier": data["verifier"]})
    assert result.status_code == 403
    assert (await client.post(EXCHANGE, json=data)).status_code == 403
    link.return_value = {"connected": True}
    assert (await client.post(EXCHANGE, json=data)).status_code == 401


@pytest.mark.asyncio
async def test_registration_bound_to_same_server(client, user_headers):
    data = await grant(client, user_headers)
    (cloud.directory() / "identity").unlink()
    cloud.key(create=True)
    assert (await client.post(EXCHANGE, json=data)).status_code == 401


@pytest.mark.asyncio
async def test_link_outage_disables_only_qr(client, user_headers, link):
    link.side_effect = httpx.ConnectError("offline")
    status = await client.get("/api/auth/status", headers=user_headers)
    assert status.status_code == 200
    assert status.json()["authenticated"] is True
    assert status.json()["qr_login_enabled"] is False
    body = {"challenge": "a" * 64, "slot": "b" * 64}
    assert (
        await client.post(APPROVE, json=body, headers=user_headers)
    ).status_code == 503


@pytest.mark.asyncio
@pytest.mark.parametrize("oidc", [False, True])
async def test_qr_session(client, test_user, user_headers, db_session, oidc):
    if oidc:
        test_user.oidc_sub = "example-oidc"
        await db_session.commit()
    data = await grant(client, user_headers)
    wrong = await client.post(EXCHANGE, json={**data, "verifier": "0" * 64})
    assert wrong.status_code == 401
    result = await client.post(EXCHANGE, json=data)
    assert result.status_code == 200
    payload = jwt_handler.verify_token(result.json()["access_token"])
    assert payload["sub"] == str(test_user.guid)
    assert payload["device_id"] == "receiver"
    assert (await client.post(EXCHANGE, json=data)).status_code == 401


@pytest.mark.asyncio
async def test_qr_requires_session_and_respects_logout(client, user_headers, test_user):
    assert (
        await client.post(APPROVE, json={"challenge": "a" * 64, "slot": "b" * 64})
    ).status_code == 401
    data = await grant(client, user_headers)
    await revoke_user_refresh_tokens(test_user.guid)
    assert (await client.post(EXCHANGE, json=data)).status_code == 401


@pytest.mark.asyncio
async def test_removal_revokes_device_and_pending_grants(
    client, user_headers, test_user, db_session
):
    from streamarr.modules.devices.services.device import DeviceService

    data = await grant(client, user_headers)
    response = await client.post(EXCHANGE, json=data)
    headers = {"Authorization": "Bearer " + response.json()["access_token"]}
    pending = await grant(client, headers)
    service = DeviceService(db_session)
    device = await service.get_by_device_id(test_user.guid, "receiver")
    await service.deactivate_device(device.guid)
    assert (await client.post(EXCHANGE, json=pending)).status_code == 401
    from streamarr.modules.auth.security.dependencies import _resolve_user_from_token

    await service.get_or_create_device(test_user.guid, "receiver")
    old = response.json()["access_token"]
    assert await _resolve_user_from_token(old, "access", db_session) == (None, None)


@pytest.mark.asyncio
async def test_refresh_preserves_device_generation(client, test_user, db_session):
    from streamarr.modules.auth.services.auth import AuthService
    from streamarr.modules.devices.services.device import DeviceService

    service = DeviceService(db_session)
    device = await service.get_or_create_device(test_user.guid, "browser")
    epoch = str(device.session_id)
    _, refresh, _ = AuthService(db_session)._create_token_pair(
        test_user, "browser", epoch
    )
    result = await client.post(
        "/api/auth/refresh", headers={"Authorization": f"Bearer {refresh}"}
    )
    assert result.status_code == 200
    for name in ("refresh_token", "access_token"):
        claims = jwt_handler.verify_token(result.json()[name])
        assert claims["device_session"] == epoch
        assert claims["device_id"] == "browser"
    await service.deactivate_device(device.guid)
    headers = {"Authorization": "Bearer " + result.json()["refresh_token"]}
    assert (await client.post("/api/auth/refresh", headers=headers)).status_code == 401


@pytest.mark.asyncio
async def test_local_pairing_requires_private_proof_and_consumes_same_grant(
    client, user_headers
):
    pending = "/api/auth/qr/pending"
    data = await grant(client, user_headers)
    proof = {"verifier": data["verifier"]}
    challenge = hashlib.sha256(data["verifier"].encode()).hexdigest()
    other = await client.post(pending, json={"verifier": challenge})
    assert other.json() == {"grant": None}
    for _ in range(2):
        result = await client.post(pending, json=proof)
        assert result.headers["cache-control"] == "no-store"
        assert result.json() == {"grant": data["grant"]}
    assert (await client.post(EXCHANGE, json=data)).status_code == 200
    assert (await client.post(pending, json=proof)).json() == {"grant": None}
    assert (await client.post(EXCHANGE, json=data)).status_code == 401
