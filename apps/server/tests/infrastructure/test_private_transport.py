from unittest.mock import AsyncMock

import pytest
from fastapi import WebSocket, WebSocketException

from streamarr.core.logging import redact_secrets
from streamarr.modules.notifications.routes.ws import _socket_credential
from streamarr.modules.notifications.services import notification


def _socket(protocols):
    return WebSocket(
        {
            "type": "websocket",
            "subprotocols": protocols,
            "query_string": b"token=unused",
        },
        AsyncMock(),
        AsyncMock(),
    )


def test_only_subprotocol_credential_is_accepted():
    assert _socket_credential(_socket(["streamarr.v1", "auth.sample"])) == "sample"
    for protocols in (
        [],
        ["streamarr.v1"],
        ["streamarr.v1", "auth."],
        ["wrong", "auth.x"],
    ):
        with pytest.raises(WebSocketException):
            _socket_credential(_socket(protocols))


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
