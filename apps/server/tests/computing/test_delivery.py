from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from starlette.requests import Request

from streamarr.modules.computing.services import delivery, runners
from tests.computing.fixtures import node


def request():
    return Request(
        {
            "type": "http",
            "method": "GET",
            "headers": [
                (b"authorization", b"secret"),
                (b"cookie", b"private"),
                (b"range", b"bytes=2-5"),
            ],
        }
    )


@pytest.mark.asyncio
async def test_internal_redirect_contains_only_validated_origin_and_grant(monkeypatch):
    grant = uuid4().hex
    target = node("b")
    dispatch = AsyncMock(
        return_value=(target, httpx.Response(200, json={"grant": grant}))
    )
    monkeypatch.setattr(runners, "dispatch", dispatch)
    monkeypatch.setenv("STREAMARR_MEDIA_PROXY", "nginx")
    response = await delivery.media_response(
        request(),
        Path("/library/movie.mkv"),
        media_type="video/x-matroska",
        filename="Å.mkv",
    )
    assert (
        response.headers["x-accel-redirect"]
        == f"/_streamarr/media/http/node-b:8009/{grant}"
    )
    assert response.body == b""
    dispatch.return_value = (target, httpx.Response(200, json={"grant": "a/../../etc"}))
    with pytest.raises(delivery.HTTPException) as exc:
        await delivery.media_response(
            request(), Path("/library/movie.mkv"), media_type="video/x-matroska"
        )
    assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_api_only_relay_forwards_range_not_user_credentials(monkeypatch):
    grant = uuid4().hex
    target = node("b")
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                206,
                stream=httpx.ByteStream(b"abcd"),
                headers={"content-range": "bytes 2-5/10", "set-cookie": "wrong"},
            )
        )
    )
    seen = []
    client.event_hooks["request"].append(
        AsyncMock(side_effect=lambda req: seen.append(req))
    )
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client)
    result = await delivery._relay(request(), target, grant)
    assert (
        result.status_code == 206 and result.headers["content-range"] == "bytes 2-5/10"
    )
    assert "set-cookie" not in result.headers
    (outgoing,) = seen
    assert (
        outgoing.headers["range"] == "bytes=2-5"
        and outgoing.headers["x-streamarr-grant"] == grant
    )
    assert "authorization" not in outgoing.headers and "cookie" not in outgoing.headers
    assert b"".join([data async for data in result.body_iterator]) == b"abcd"
    assert client.is_closed
