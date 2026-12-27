from unittest.mock import AsyncMock

import pytest
from fastapi import WebSocket, WebSocketException

from streamarr.core.logging import redact_secrets
from streamarr.modules.integrations.services.tokens import ACCESS_PREFIX
from streamarr.modules.notifications.routes.ws import _socket_credential
from streamarr.modules.notifications.services import notification


def _socket(protocols, authorization: str | None = None):
    return WebSocket(
        {
            "type": "websocket",
            "headers": [(b"authorization", authorization.encode())]
            if authorization
            else [],
            "subprotocols": protocols,
            "query_string": b"token=unused",
        },
        AsyncMock(),
        AsyncMock(),
    )


def test_device_socket_requires_subprotocol_and_ignores_url_token():
    assert _socket_credential(_socket(["streamarr.v1", "auth.sample"])) == "sample"
    for protocols in (
        [],
        ["streamarr.v1"],
        ["streamarr.v1", "auth."],
        ["wrong", "auth.x"],
    ):
        with pytest.raises(WebSocketException):
            _socket_credential(_socket(protocols))


def test_bearer_header_is_reserved_for_connected_apps():
    access = ACCESS_PREFIX + "sample"
    assert _socket_credential(_socket([], f"Bearer {access}")) == access
    for header in ("Bearer sample", f"Basic {access}", "Bearer "):
        with pytest.raises(WebSocketException):
            _socket_credential(_socket([], header))


@pytest.mark.parametrize(
    "message",
    [
        "sent to https://hooks.slack.com/services/example/private-value",
        "sent to https://discord.com/api/v10/webhooks/example/private-value",
        "http://example.test/webhook/private-value",
        "Sec-WebSocket-Protocol: streamarr.v1, auth.eyJprivate-value",
    ],
)
def test_webhook_and_websocket_values_stay_out_of_logs(message):
    assert "private-value" not in redact_secrets(message)


@pytest.mark.asyncio
async def test_webhook_failures_contain_no_target(monkeypatch, caplog):
    url = "https://example.test/private-value"
    monkeypatch.setattr(
        notification, "assert_safe_url", AsyncMock(side_effect=ValueError(url))
    )
    provider = {"id": "test-provider", "config": {"url": url}}
    failed = await notification.NotificationDispatchService(
        AsyncMock()
    )._dispatch_webhook(provider, "example", {})
    assert failed["status"] == "failed"
    assert "private-value" not in str(failed)
    assert "private-value" not in caplog.text
