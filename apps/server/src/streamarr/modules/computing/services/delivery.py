"""After Streamarr authorization, hand off the file to one Coordinator runner."""

import os
import re
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from streamarr.modules.computing.services import runners

_REQUEST_HEADERS = ("range", "if-range", "if-modified-since", "if-unmodified-since")
_RESPONSE_HEADERS = (
    "content-type",
    "content-length",
    "content-range",
    "content-disposition",
    "last-modified",
    "etag",
    "accept-ranges",
    "cache-control",
    "access-control-expose-headers",
)


async def media_response(
    request: Request,
    path: Path,
    *,
    media_type: str,
    filename: str | None = None,
    inline: bool = False,
    immutable: bool = False,
    preferred: str | None = None,
) -> Response:
    disposition = None
    if filename:
        disposition = (
            ("inline" if inline else "attachment")
            + "; filename*=UTF-8''"
            + quote(filename, safe="")
        )
    try:
        runner, result = await runners.dispatch(
            "files",
            "files",
            {
                "path": str(path),
                "media_type": media_type,
                "disposition": disposition,
                "immutable": immutable,
            },
            preferred=preferred,
            timeout_seconds=4,
        )
        grant = result.json()["grant"]
        if not isinstance(grant, str) or not re.fullmatch(r"[a-f0-9]{32}", grant):
            raise runners.Unavailable("Invalid file grant")
        if os.getenv("STREAMARR_MEDIA_PROXY") == "nginx":
            # Never include the play token or a user-supplied path in the redirect.
            # Only the internal nginx location can redeem this single-use handle.
            origin = urlsplit(await runners.proxy_origin(runner))
            return Response(
                headers={
                    "X-Accel-Redirect": f"/_streamarr/media/{origin.scheme}/{origin.netloc}/{grant}",
                }
            )
        return await _relay(request, runner, grant)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (404, 422):
            raise HTTPException(404, "Media file unavailable") from None
        raise HTTPException(503, "Media runner unavailable") from None
    except (httpx.HTTPError, ValueError, KeyError, runners.Unavailable):
        raise HTTPException(503, "No available host for media delivery") from None


async def _relay(
    request: Request, runner: runners.Host, grant: str
) -> StreamingResponse:
    """Direct API deployments have no nginx. Relay with backpressure, no file access."""
    headers = {k: request.headers[k] for k in _REQUEST_HEADERS if k in request.headers}
    headers["X-Streamarr-Grant"] = grant
    client = httpx.AsyncClient(
        trust_env=False, follow_redirects=False, timeout=httpx.Timeout(45, connect=2)
    )
    try:
        outgoing = client.build_request(
            "GET", runner.url + "/api/media/read", headers=headers
        )
        remote = await client.send(outgoing, stream=True)
    except BaseException:
        await client.aclose()
        raise

    async def content():
        try:
            async for data in remote.aiter_raw():
                yield data
        finally:
            await remote.aclose()
            await client.aclose()

    return StreamingResponse(
        content(),
        status_code=remote.status_code,
        headers={
            k: remote.headers[k] for k in _RESPONSE_HEADERS if k in remote.headers
        },
    )
