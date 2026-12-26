"""Remote MCP sessions exercise the same API keys, users and libraries as the web app."""

import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from streamarr.core.config import settings
from streamarr.modules.auth.security.dependencies import _resolve_user_from_api_key
from streamarr.modules.mcp.routes.mcp_server import mcp_lifespan
from streamarr.runtime.api import app

from .test_media_api import _create_library, _create_media_item

pytestmark = pytest.mark.usefixtures("mcp_enabled")


async def test_remote_session(
    client, db_session, admin_headers, test_superuser, monkeypatch
):
    monkeypatch.setattr(settings, "app_url", "https://test")
    library = await _create_library(db_session)
    item = await _create_media_item(
        db_session, title="Spring", library_guid=library.guid
    )
    result = await client.post(
        "/api/api-keys",
        headers=admin_headers,
        json={"scope": "mcp", "name": "Test assistant"},
    )
    assert result.status_code == 201
    token = result.json()
    assert token["key"].startswith("pmcp_")
    url = f"/api/api-keys/mcp?user_guid={test_superuser.guid}"
    listing = await client.get(url, headers=admin_headers)
    assert listing.json()["endpoint"] == "https://test/api/mcp"
    assert listing.json()["keys"][0]["guid"] == token["guid"]
    assert token["key"] not in listing.text
    assert await _resolve_user_from_api_key(token["key"], db_session) is None
    auth = {"Authorization": "Bearer " + token["key"]}
    async with mcp_lifespan(app):
        assert (await client.post("/api/mcp")).status_code == 401
        assert (await client.post("/api/mcp", headers=admin_headers)).status_code == 401
        blocked = await client.post(
            "/api/mcp", headers={**auth, "Origin": "https://other.invalid"}, json={}
        )
        assert blocked.status_code == 403
        client.headers.update(auth)
        async with (
            streamable_http_client("https://test/api/mcp", http_client=client) as (
                read,
                write,
                _,
            ),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert {tool.name for tool in tools} == {
                "search_library",
                "local_titles",
                "media_details",
            }
            assert all(tool.annotations.readOnlyHint for tool in tools)
            found = await session.call_tool("search_library", {"query": "Spring"})
            assert not found.isError, found
            assert found.structuredContent["items"][0]["guid"] == str(item.guid)
            details = await session.call_tool("media_details", {"guid": str(item.guid)})
            assert not details.isError, details
            assert details.structuredContent["url"] == f"https://test/media/{item.guid}"
            assert "files" not in details.structuredContent
            local = await session.call_tool("local_titles", {})
            assert local.structuredContent["items"] == []
            assert (await session.call_tool("local_titles", {"limit": 1000})).isError
        revoked = await client.post(
            f"/api/api-keys/{token['guid']}/revoke", headers=admin_headers
        )
        assert revoked.status_code == 200
        assert (await client.get(url, headers=admin_headers)).json()["keys"] == []
        assert (await client.post("/api/mcp", headers=auth)).status_code == 401


async def test_mcp_respects_account_age_limit(
    client, db_session, admin_headers, test_user, user_headers, monkeypatch
):
    monkeypatch.setattr(settings, "app_url", "https://test")
    test_user.parental_max_age = 10
    library = await _create_library(db_session)
    item = await _create_media_item(
        db_session, title="Restricted", min_age=18, library_guid=library.guid
    )
    await _create_media_item(
        db_session, title="Spring", min_age=0, library_guid=library.guid
    )
    payload = {"name": "Child", "scope": "mcp", "user_guid": str(test_user.guid)}
    assert (
        await client.post("/api/api-keys", headers=user_headers, json=payload)
    ).status_code == 403
    response = await client.post("/api/api-keys", headers=admin_headers, json=payload)
    client.headers.update({"Authorization": "Bearer " + response.json()["key"]})
    async with (
        mcp_lifespan(app),
        streamable_http_client("https://test/api/mcp", http_client=client) as (
            read,
            write,
            _,
        ),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        denied = await session.call_tool("media_details", {"guid": str(item.guid)})
        assert denied.isError and "Restricted" not in str(denied)
        found = await session.call_tool("search_library", {"query": "Restricted"})
        assert found.structuredContent["total"] == 0
        allowed = await session.call_tool("search_library", {"query": "Spring"})
        assert allowed.structuredContent["total"] == 1
