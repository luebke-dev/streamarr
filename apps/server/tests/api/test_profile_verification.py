"""Email changes use a single-use challenge instead of trusting a submitted profile."""

from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest

from streamarr.modules.auth.services.auth import email_service


@pytest.fixture
def deliveries(monkeypatch):
    sender = AsyncMock(return_value=True)
    monkeypatch.setattr(email_service, "send_email", sender)
    return sender


def _challenge(deliveries):
    message = deliveries.await_args.kwargs
    url = urlsplit(message["context"]["verify_url"])
    assert not url.query
    return parse_qs(url.fragment)["token"][0]


async def test_profile_email_only_changes_after_latest_confirmation(
    client,
    db_session,
    test_user,
    user_headers,
    deliveries,
):
    url = f"/api/users/{test_user.guid}"
    original = test_user.email
    challenges = []
    for address in ("one@example.org", "two@example.org"):
        response = await client.put(url, json={"email": address}, headers=user_headers)
        assert response.status_code == 200
        assert response.json()["email"] == original
        assert deliveries.await_args.kwargs["to_email"] == address
        challenges.append(_challenge(deliveries))

    verify = "/api/auth/verify-email"
    assert (await client.post(verify, json={"token": challenges[0]})).status_code == 400
    assert (await client.post(verify, json={"token": challenges[1]})).status_code == 200
    await db_session.refresh(test_user)
    assert test_user.email == "two@example.org"
    assert test_user.email_verified
    assert test_user.pending_email_change_id is None
    assert test_user.token_valid_after
    assert (await client.post(verify, json={"token": challenges[1]})).status_code == 400


async def test_undeliverable_email_leaves_existing_profile_intact(
    client,
    db_session,
    test_user,
    user_headers,
    deliveries,
):
    deliveries.return_value = False
    original = test_user.email
    response = await client.put(
        f"/api/users/{test_user.guid}",
        json={"email": "new@example.org"},
        headers=user_headers,
    )
    assert response.status_code == 503
    await db_session.refresh(test_user)
    assert test_user.email == original
    assert test_user.pending_email_change_id is None
