"""Bounded HTTPS downloads from the fixed set of runner vendors."""

from __future__ import annotations

import time
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from ..launchers.install import SetupError
from ..launchers.recipes import Installer


class Source(NamedTuple):
    url: str
    redirects: tuple[str, ...] = ()


MAX_PACKAGE = 512 * 1024 * 1024


def _check_url(spec: Installer | Source, url: str) -> None:
    target = urlsplit(url)
    allowed = (urlsplit(spec.url).hostname, *spec.redirects)
    if (
        target.scheme != "https"
        or not target.hostname
        or target.hostname not in allowed
        or target.port not in (443, None)
        or target.username is not None
        or target.fragment
    ):
        raise SetupError("The package redirected to an unexpected address.")


class _VendorRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, spec: Installer | Source):
        self.spec = spec

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(self.spec, newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _attempt(
    spec: Installer | Source, target: Path, limit: int, deadline: float
) -> None:
    _check_url(spec, spec.url)
    # No proxy inherited from a game, no cookies and no user-controlled URLs.
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _VendorRedirect(spec)
    )
    request = urllib.request.Request(
        spec.url, headers={"User-Agent": "Streamarr-Runner/1"}
    )
    with opener.open(request, timeout=30) as reply, target.open("wb") as stream:
        _check_url(spec, reply.geturl())
        try:
            expected = int(reply.headers.get("Content-Length", 0))
        except ValueError as exc:
            raise SetupError("Invalid runner package size.") from exc
        if reply.status != 200 or not 0 <= expected <= limit:
            raise SetupError("Unexpected runner package response.")
        size = 0
        while chunk := reply.read(256 * 1024):
            size += len(chunk)
            if size > limit or time.monotonic() >= deadline:
                raise SetupError("Runner package size or download time limit reached.")
            stream.write(chunk)
        if not size or (expected and size != expected):
            raise HTTPException("Truncated package.")


def download(spec: Installer | Source, target: Path, limit: int = MAX_PACKAGE) -> None:
    """Retry interrupted reads and temporary responses, never a rejected artifact."""
    deadline = time.monotonic() + 900
    for attempt in range(3):
        try:
            _attempt(spec, target, limit, deadline)
            return
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code not in {408, 429, 500, 502, 503, 504}:
                raise SetupError("Runner package unavailable from vendor.") from exc
        except (urllib.error.URLError, HTTPException, TimeoutError, ConnectionError):
            pass
        if attempt < 2 and time.monotonic() < deadline:
            time.sleep(2**attempt)
        else:
            break
    raise SetupError("Runner package download failed. Check the connection and retry.")
