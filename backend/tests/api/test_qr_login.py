import hashlib
import secrets

import pytest

from streamarr.auth.jwt_handler import jwt_handler
from streamarr.auth.token_revocation import revoke_user_refresh_tokens

APPROVE = "/api/auth/qr/approve"
EXCHANGE = "/api/auth/qr/exchange"


async def grant(client, headers):
    verifier = secrets.token_hex(32)
    challenge = hashlib.sha256(verifier.encode()).hexdigest()
    result = await client.post(APPROVE, json={"challenge": challenge}, headers=headers)
    assert result.status_code == 200
    assert set(result.json()) == {"grant"}
    return {**result.json(), "verifier": verifier, "device_id": "receiver"}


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
    assert (await client.post(APPROVE, json={"challenge": "a" * 64})).status_code == 401
    data = await grant(client, user_headers)
    await revoke_user_refresh_tokens(test_user.guid)
    assert (await client.post(EXCHANGE, json=data)).status_code == 401
