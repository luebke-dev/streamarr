"""Regression tests for shared authentication and media boundaries."""

import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from streamarr.core.logging import JSONFormatter, TextFormatter
from streamarr.modules.auth.security.dependencies import get_current_user
from streamarr.modules.auth.security.token_revocation import consume_refresh
from streamarr.modules.auth.services.auth import AuthService
from streamarr.modules.indexers.clients.newznab import Newznab
from streamarr.modules.indexers.clients.torznab import Torznab
from streamarr.modules.libraries.services.library import LibraryService


@pytest.mark.parametrize("formatter", [JSONFormatter(), TextFormatter()])
def test_secrets_redacted_from_access_log_and_exception(formatter):
    try:
        raise RuntimeError("https://example.test/api?apikey=private-value&x=3")
    except RuntimeError:
        import sys

        record = logging.LogRecord(
            "uvicorn.error",
            logging.INFO,
            "",
            1,
            "WebSocket %s",
            ("/api/ws?token=private-value&device_id=phone",),
            sys.exc_info(),
        )
    output = formatter.format(record)
    assert "private-value" not in output
    assert "device_id=phone" in output


@pytest.mark.asyncio
async def test_rotation_has_one_winner():
    uid, token = uuid4(), str(uuid4())
    results = await asyncio.gather(
        *(consume_refresh(uid, token, 1) for _ in range(8)), return_exceptions=True
    )
    assert results.count(None) == 1
    assert (
        sum(isinstance(e, HTTPException) and e.status_code == 401 for e in results) == 7
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("device", ["one", None])
async def test_logout_keeps_other_device_signed_in(
    client, db_session, test_user, device
):
    from streamarr.runtime.api import app

    app.dependency_overrides.pop(get_current_user)
    auth = AuthService(db_session)
    access, first, _ = await auth.complete_device_login(test_user, device, {}, None)
    _, second, _ = await auth.complete_device_login(test_user, "two", {}, None)
    res = await client.post(
        "/api/auth/logout", headers={"Authorization": "Bearer " + access}
    )
    assert res.status_code == 200
    for token, status in [(first, 401), (second, 200)]:
        res = await client.post(
            "/api/auth/refresh", headers={"Authorization": "Bearer " + token}
        )
        assert res.status_code == status


@pytest.mark.asyncio
@pytest.mark.parametrize("plugin", [Newznab, Torznab])
async def test_indexer_caps_and_errors(plugin):
    from unittest.mock import patch

    import httpx

    status = 200

    def respond(_request):
        return httpx.Response(status, json={"categories": {"category": []}})

    config = {"base_url": "https://example.test", "api_key": "test-key-not-for-logs"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        indexer = plugin(**config, client=http)
        with patch("streamarr.modules.indexers.clients.base.assert_safe_url"):
            assert (await indexer.validate_config(config))["valid"]
            status = 401
            result = await indexer.validate_config(config)
            assert not result["valid"]
            assert config["api_key"] not in str(result)
        await indexer.close()
        assert not http.is_closed


@pytest.mark.asyncio
async def test_library_updates_index_after_commit_only():
    service = LibraryService(AsyncMock())
    item = SimpleNamespace(guid=uuid4(), media_type="MOVIES", title="Before")
    service.media.get_by_id = AsyncMock(return_value=item)
    service.media._enqueue_reindex = AsyncMock()
    await service.update_media_item(item.guid, title="Staged", commit=False)
    service.media._enqueue_reindex.assert_not_awaited()
    await service.update_media_item(item.guid, title="After")
    service.media._enqueue_reindex.assert_awaited_once_with(item.guid, item.media_type)


@pytest.mark.asyncio
async def test_rotation_store_outage_is_temporary(monkeypatch):
    from redis.exceptions import RedisError

    store = SimpleNamespace(eval=AsyncMock(side_effect=RedisError()))
    monkeypatch.setattr(
        "streamarr.modules.auth.security.token_revocation.get_redis",
        AsyncMock(return_value=store),
    )
    with pytest.raises(HTTPException) as failure:
        await consume_refresh(uuid4(), str(uuid4()), 123)
    assert failure.value.status_code == 503


@pytest.mark.asyncio
async def test_partial_backup_key_prevents_pruning():
    from streamarr.modules.storage.routes.backups import _delete_missing_rows

    service, errors = AsyncMock(), []
    table = SimpleNamespace(name="items", columns=[])
    deleted = await _delete_missing_rows(
        service, table, [SimpleNamespace(name="id")], [{}], False, errors
    )
    assert deleted == 0 and errors
    service.delete_where.assert_not_awaited()


@pytest.mark.asyncio
async def test_recommendations_debounce_and_partial_failure(monkeypatch):
    from streamarr.modules.recommendations.jobs import recommendations as worker

    emit = AsyncMock(return_value="run")
    redis = SimpleNamespace(set=AsyncMock(side_effect=[True, False]))
    build = AsyncMock(side_effect=[RuntimeError(), None])
    monkeypatch.setattr(worker, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(worker, "record_worker_task_event", emit)
    monkeypatch.setattr(worker, "_rebuild_one", build)
    guid = str(uuid4())
    for _ in range(2):
        await worker.rebuild(
            "rebuild_user_recommendations", profiles=True, lists=True, user_guid=guid
        )
    assert [call.args[1] for call in build.await_args_list] == ["MOVIES", "SHOWS"]
    assert [call.kwargs["status"] for call in emit.await_args_list] == [
        "queued",
        "failed",
    ]


def test_nested_log_context_preserves_json():
    record = logging.makeLogRecord(
        {
            "msg": 'WebSocket "/api/ws?ticket=private-value"',
            "context": [
                {
                    "X-Streamarr-Setup-Key": "private-value",
                    "api_key": "private-value",
                    "count": 42,
                }
            ],
        }
    )
    output = JSONFormatter().format(record)
    assert "private-value" not in output
    assert json.loads(output)["context"] == [
        {"X-Streamarr-Setup-Key": "***", "api_key": "***", "count": 42}
    ]


@pytest.mark.asyncio
async def test_websocket_uses_forwarded_address_and_bound_device(
    monkeypatch, db_session, test_user
):
    from starlette.websockets import WebSocket

    from streamarr.core.config import settings
    from streamarr.modules.auth.security.jwt_handler import jwt_handler
    from streamarr.modules.notifications.routes import ws

    async def sessions():
        yield db_session

    monkeypatch.setattr(ws, "get_db_session", sessions)
    from streamarr.infrastructure.http.client_ip import ProxyPeerMiddleware

    monkeypatch.setattr(settings, "trusted_proxy_count", 1)
    monkeypatch.setattr(settings, "trusted_proxy_ips", "127.0.0.1")
    permissions = SimpleNamespace(
        access_schedule_active=True, remote_access_enabled=False
    )
    monkeypatch.setattr(
        "streamarr.modules.auth.security.dependencies.PermissionService.resolve_user_permissions",
        AsyncMock(return_value=permissions),
    )
    access, _, _ = await AuthService(db_session).complete_device_login(
        test_user, "tablet", {}, None
    )
    payload = jwt_handler.verify_token(access)
    socket = WebSocket(
        {
            "type": "websocket",
            "client": ("127.0.0.1", 1),
            "headers": [(b"x-forwarded-for", b"127.0.0.1, 8.8.8.8")],
        },
        AsyncMock(),
        AsyncMock(),
    )
    await ProxyPeerMiddleware(AsyncMock())(socket.scope, AsyncMock(), AsyncMock())
    with pytest.raises(HTTPException, match="Remote access"):
        await ws._websocket_identity(socket, payload, None)
    permissions.remote_access_enabled = True
    assert await ws._websocket_identity(socket, payload, None) == (False, "tablet")
    with pytest.raises(HTTPException, match="Device mismatch"):
        await ws._websocket_identity(socket, payload, "other")


@pytest.mark.asyncio
async def test_null_identity_does_not_prune_or_insert():
    from streamarr.modules.storage.routes.backups import (
        DatabaseRestoreRequest,
        _restore_tables,
    )

    service = AsyncMock()
    backup = DatabaseRestoreRequest(
        tables={"settings": [{"id": None, "key": "test", "value": "test"}]},
        dry_run=False,
        delete_missing_rows=True,
        delete_missing_tables=["settings"],
        destructive_confirmation="DELETE_MISSING_ROWS",
    )
    result = await _restore_tables(service, backup)
    assert result.skipped_rows == 1 and result.errors
    assert result.deleted_rows == result.restored_rows == 0
    service.fetch_table_rows.assert_not_awaited()
    service.insert_row.assert_not_awaited()
