"""The two sign-up paths use independent admin switches and never issue a session."""

import pytest
from httpx import AsyncClient

from streamarr.core.config import settings


@pytest.fixture(autouse=True)
def initial_registration(monkeypatch):
    monkeypatch.setattr(settings.oidc, "open_registration", False)
    monkeypatch.setattr(settings.invites, "enabled", True)


def registration(email):
    return {
        "email": email,
        "first_name": "Alex",
        "last_name": "Test",
        "password": "SamplePassword42!",
    }


@pytest.mark.parametrize("public", [False, True])
@pytest.mark.parametrize("invites", [False, True])
async def test_independent_signup_paths(
    client: AsyncClient, admin_headers, public: bool, invites: bool
):
    token = (await client.post("/api/invites", json={}, headers=admin_headers)).json()[
        "token"
    ]
    result = await client.put(
        "/api/settings/oidc", headers=admin_headers, json={"open_registration": public}
    )
    assert result.status_code == 200
    assert result.json()["open_registration"] is public
    result = await client.put(
        "/api/settings/invites",
        headers=admin_headers,
        json={"invites_enabled": invites},
    )
    assert result.status_code == 200
    assert result.json()["invites_enabled"] is invites
    status = (await client.get("/api/auth/status")).json()
    assert status["open_registration"] is public
    assert status["min_password_length"] == settings.oidc.min_password_length
    assert (
        status["require_password_complexity"]
        is settings.oidc.require_password_complexity
    )

    open_result = await client.post(
        "/api/auth/register/open", json=registration("open@example.org")
    )
    assert open_result.status_code == (200 if public else 403)
    validation = await client.post("/api/invites/validate", json={"token": token})
    assert validation.status_code == (200 if invites else 403)
    direct = await client.post(
        "/api/auth/register",
        json={**registration("invited@example.org"), "invite_token": token},
    )
    assert direct.status_code == (200 if invites else 403)
    for response in (direct, open_result):
        if response.status_code == 200:
            assert response.json()["status"] == "verification_required"
            assert "access_token" not in response.json()
            assert "refresh_token" not in response.cookies


async def test_public_signup_fails_closed(
    client: AsyncClient, user_headers, admin_headers
):
    assert (await client.get("/api/auth/status")).json()["open_registration"] is False
    result = await client.put(
        "/api/settings/oidc", headers=user_headers, json={"open_registration": True}
    )
    assert result.status_code == 403
    result = await client.put(
        "/api/settings/oidc", headers=admin_headers, json={"open_registration": "yes"}
    )
    assert result.status_code == 422
    response = await client.post(
        "/api/auth/register/open", json=registration("closed@example.org")
    )
    assert response.status_code == 403


async def test_open_signup_requires_a_local_password(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings.oidc, "open_registration", True)
    data = registration("local@example.org")
    del data["password"]
    assert (await client.post("/api/auth/register/open", json=data)).status_code == 400


async def test_disabling_signups_takes_effect_without_restart(
    client: AsyncClient, admin_headers
):
    async def set_public(enabled):
        response = await client.put(
            "/api/settings/oidc",
            headers=admin_headers,
            json={"open_registration": enabled},
        )
        assert response.status_code == 200
        assert (await client.get("/api/auth/status")).json()[
            "open_registration"
        ] is enabled

    await set_public(True)
    await set_public(False)
    response = await client.post(
        "/api/auth/register/open", json=registration("late@example.org")
    )
    assert response.status_code == 403
