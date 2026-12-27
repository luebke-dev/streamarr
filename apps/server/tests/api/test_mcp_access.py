"""MCP self service uses the same server, active group and account policy as tool calls."""

import uuid

import pytest

from streamarr.modules.users.models.group import Group, UserGroupLink

URL = "/api/api-keys/mcp/me"
SETTINGS = "/api/settings/permissions"


async def test_personal_keys_require_opt_in(client, admin_headers, user_headers):
    for headers in [user_headers, admin_headers]:
        result = await client.get("/api/users/me/permissions", headers=headers)
        assert not result.json()["mcp_enabled"]
        assert (await client.get(URL, headers=headers)).status_code == 403
        assert (
            await client.post(URL, headers=headers, json={"name": "Test"})
        ).status_code == 403
    result = await client.post(
        "/api/api-keys", headers=admin_headers, json={"scope": "mcp", "name": "New"}
    )
    assert result.status_code == 403
    assert (
        await client.put(SETTINGS, headers=user_headers, json={"mcp_enabled": True})
    ).status_code == 403
    assert (await client.get(URL)).status_code == 401


@pytest.mark.usefixtures("mcp_enabled")
async def test_only_own_mcp_keys(
    client, admin_headers, user_headers, test_user, test_superuser
):
    payload = {
        "name": "Assistant",
        "mcp_permissions": ["activity", "control", "activity"],
    }
    for extra in [
        {"scope": "api"},
        {"user_guid": str(test_superuser.guid)},
        {"mcp_permissions": ["admin"]},
        {"name": "  "},
    ]:
        response = await client.post(
            URL, headers=user_headers, json={**payload, **extra}
        )
        assert response.status_code == 422
    result = await client.post(URL, headers=user_headers, json=payload)
    assert result.status_code == 201
    assert result.headers["cache-control"] == "no-store"
    issued = result.json()
    assert issued["user_guid"] == issued["created_by_guid"] == str(test_user.guid)
    assert issued["key"].startswith("pmcp_")
    assert set(issued["mcp_permissions"]) == {"activity", "control"}
    other = await client.post(URL, headers=admin_headers, json={"name": "Other"})
    assert other.status_code == 201
    plain = await client.post(
        "/api/api-keys",
        headers=admin_headers,
        json={"name": "General", "user_guid": str(test_user.guid)},
    )
    assert plain.status_code == 201
    for protected in (other.json(), plain.json()):
        wrong = await client.post(
            f"{URL}/{protected['guid']}/revoke", headers=user_headers
        )
        assert wrong.status_code == 404
        delegated = {"Authorization": "Bearer " + protected["key"]}
        assert (await client.get(URL, headers=delegated)).status_code == 401
        assert (
            await client.post(URL, headers=delegated, json=payload)
        ).status_code == 401
    listing = await client.get(URL, headers=user_headers)
    assert [row["guid"] for row in listing.json()["keys"]] == [issued["guid"]]
    assert issued["key"] not in listing.text
    token = {"Authorization": "Bearer " + issued["key"]}
    assert (
        await client.post(f"{URL}/{issued['guid']}/revoke", headers=user_headers)
    ).status_code == 200
    assert not (await client.get(URL, headers=user_headers)).json()["keys"]
    assert (await client.post("/api/mcp", headers=token, json={})).status_code == 401


async def test_admin_policy_blocks_existing_keys_and_new_grants(
    client, db_session, admin_headers, user_headers, test_user
):
    account = f"/api/users/{test_user.guid}/permission-overrides"
    policy_url = "/api/users/me/permissions"
    for endpoint in [SETTINGS, account]:
        result = await client.put(
            endpoint, headers=admin_headers, json={"mcp_enabled": True}
        )
        assert result.status_code == 200 and result.json()["mcp_enabled"] is True
    key = (
        await client.post(URL, headers=user_headers, json={"name": "Allowed"})
    ).json()
    token = {"Authorization": "Bearer " + key["key"]}
    groups = []
    for name, enabled in [("Open", True), ("Restricted", False)]:
        group = Group(guid=uuid.uuid4(), name=name, mcp_enabled=enabled)
        groups.append(group)
        db_session.add(group)
        db_session.add(
            UserGroupLink(
                guid=uuid.uuid4(), user_id=test_user.guid, group_id=group.guid
            )
        )
    await db_session.commit()

    async def blocked():
        assert not (await client.get(policy_url, headers=user_headers)).json()[
            "mcp_enabled"
        ]
        assert (await client.get(URL, headers=user_headers)).status_code == 403
        assert (
            await client.post("/api/mcp", headers=token, json={})
        ).status_code == 403
        res = await client.post(
            "/api/api-keys",
            headers=admin_headers,
            json={"scope": "mcp", "name": "Admin", "user_guid": str(test_user.guid)},
        )
        assert res.status_code == 403

    await blocked()
    groups[-1].is_active = False
    await db_session.commit()
    assert (await client.get(URL, headers=user_headers)).status_code == 200
    assert (
        await client.put(account, headers=admin_headers, json={"mcp_enabled": False})
    ).status_code == 200
    assert (
        await client.put(account, headers=user_headers, json={"mcp_enabled": True})
    ).status_code == 403
    await blocked()
    assert (
        await client.put(account, headers=admin_headers, json={"mcp_enabled": None})
    ).status_code == 200
    assert (await client.get(URL, headers=user_headers)).status_code == 200
    assert (
        await client.put(SETTINGS, headers=admin_headers, json={"mcp_enabled": False})
    ).status_code == 200
    await blocked()
    listing = (
        await client.get(
            f"/api/api-keys/mcp?user_guid={test_user.guid}", headers=admin_headers
        )
    ).json()
    assert not listing["enabled"] and listing["keys"][0]["guid"] == key["guid"]
    assert (
        await client.post(f"/api/api-keys/{key['guid']}/revoke", headers=admin_headers)
    ).status_code == 200
