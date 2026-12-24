"""Profile image handling stays on the authenticated account update path."""

import base64
from io import BytesIO

import pytest
from PIL import Image, PngImagePlugin

from streamarr.modules.auth.services.auth import AuthService

pytestmark = pytest.mark.asyncio


def _png(size=(192, 192)):
    content = BytesIO()
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Comment", "private-EXIF-comment")
    Image.new("RGB", size, "#1c7bd1").save(content, format="PNG", pnginfo=metadata)
    return base64.b64encode(content.getvalue()).decode("ascii")


async def test_profile_picture_round_trip(client, test_user, user_headers):
    url = f"/api/users/{test_user.guid}"
    reply = await client.put(
        url, json={"avatar": _png(), "first_name": "Ada"}, headers=user_headers
    )
    assert reply.status_code == 200
    picture = reply.json()["picture"]
    assert picture.startswith("data:image/webp;base64,")
    decoded = base64.b64decode(picture.split(",")[1], validate=True)
    assert len(decoded) <= 16 * 1024
    assert b"private-EXIF-comment" not in decoded
    with Image.open(BytesIO(decoded)) as saved:
        assert saved.size == (128, 128)
        assert saved.format == "WEBP"
        assert not saved.getexif()
    reply = await client.put(url, json={"last_name": "Example"}, headers=user_headers)
    assert reply.json()["picture"] == picture
    state = await client.get("/api/auth/me", headers=user_headers)
    assert state.json()["picture"] == picture
    removed = await client.put(url, json={"avatar": None}, headers=user_headers)
    assert removed.status_code == 200
    assert removed.json()["picture"] is None


@pytest.mark.parametrize(
    "invalid",
    [
        "https://example.org/avatar.png",
        "",
        "a" * 262145,
        _png((513, 15)),
        base64.b64encode(b"<svg></svg>").decode("ascii"),
        _png()[:72],
    ],
)
async def test_reject_invalid_profile_picture_without_updating_user(
    client, test_user, user_headers, invalid
):
    url = f"/api/users/{test_user.guid}"
    original = test_user.first_name
    reply = await client.put(
        url, json={"avatar": invalid, "first_name": "NotSaved"}, headers=user_headers
    )
    assert reply.status_code == 422
    me = (await client.get("/api/auth/me", headers=user_headers)).json()
    assert me["first_name"] == original
    assert not me.get("picture")


async def test_picture_is_owner_only(client, test_user, admin_headers):
    url = f"/api/users/{test_user.guid}"
    for avatar in (_png(), None):
        denied = await client.put(url, json={"avatar": avatar}, headers=admin_headers)
        assert denied.status_code == 403
    assert (await client.put(url, json={"avatar": _png()})).status_code == 401


async def test_oidc_preserves_local_picture_and_explicit_initials(
    client, test_user, user_headers, db_session
):
    test_user.oidc_sub = "example-oidc-subject"
    await db_session.commit()
    url = f"/api/users/{test_user.guid}"
    auth = AuthService(db_session)
    claims = {"picture": "https://identity.example.org/one.jpg"}
    await auth._update_user_from_oidc(test_user, claims)
    assert test_user.picture == claims["picture"]
    for avatar in (_png(), None):
        saved = await client.put(url, json={"avatar": avatar}, headers=user_headers)
        assert saved.status_code == 200
        await db_session.refresh(test_user)
        await auth._update_user_from_oidc(test_user, claims)
        assert test_user.picture == saved.json()["picture"]
        assert test_user.picture != claims["picture"]
