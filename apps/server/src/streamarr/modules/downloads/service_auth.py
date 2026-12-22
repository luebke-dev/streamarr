"""Short-lived signatures shared with services/downloaders/common/src/auth.rs."""

import base64
import hmac
import time
from collections.abc import Generator

import httpx
from fastapi import HTTPException, Request, status

from streamarr.core.config import settings

HEADER = "X-Streamarr-Signature"
_MAX_AGE_SECONDS = 300


def _signature(service: str, timestamp: int, scope: str, body: bytes) -> str:
    secret = settings.downloader_webhook_secret
    if not secret.strip():
        raise ValueError(
            "DOWNLOADER_WEBHOOK_SECRET is required for internal downloaders"
        )
    mac = hmac.new(secret.encode(), digestmod="sha256")
    mac.update(f"streamarr-v1\n{service}\n{timestamp}\n{scope}\n".encode())
    mac.update(body)
    tag = base64.urlsafe_b64encode(mac.digest()).rstrip(b"=").decode("ascii")
    return f"{timestamp}.{tag}"


class DownloaderAuth(httpx.Auth):
    """Sign the final bytes serialized by HTTPX, never a reconstructed JSON body."""

    requires_request_body = True

    def __init__(self, service: str) -> None:
        self.service = service

    def auth_flow(
        self, request: httpx.Request
    ) -> Generator[httpx.Request, httpx.Response]:
        target = request.url.raw_path.decode("ascii")
        scope = f"api\n{request.method}\n{target}"
        request.headers[HEADER] = _signature(
            self.service, int(time.time()), scope, request.content
        )
        yield request


async def verify_webhook(request: Request, service: str) -> None:
    if not settings.downloader_webhook_secret.strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Downloader authentication is not configured",
        )
    values = request.headers.getlist(HEADER)
    value = values[0] if len(values) == 1 else ""
    ts, _, tag = value.partition(".")
    if value.isascii() and 0 < len(ts) <= 12 and ts.isdecimal() and len(tag) == 43:
        timestamp = int(ts)
        if abs(int(time.time()) - timestamp) <= _MAX_AGE_SECONDS:
            expected = _signature(service, timestamp, "webhook", await request.body())
            if hmac.compare_digest(value, expected):
                return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing or invalid downloader signature",
    )
