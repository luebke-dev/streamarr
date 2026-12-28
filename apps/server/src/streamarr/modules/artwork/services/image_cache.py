"""Disk-backed cache for original poster/backdrop images.

The proxy, warmup and overlay renderer share provider artwork by URL and
transform. For other originals the renderer stores raw bytes under
``<cache_root>/originals/<media_guid>.<ext>`` and serve them from disk
on subsequent renders.

The cache root is configurable via the ``overlays.cache_dir`` setting
(default ``data/image_cache``); the same root also stores rendered
overlay outputs under ``overlays/<media_guid>/<source_hash>.jpg``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import mimetypes
import re
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit
from weakref import WeakValueDictionary

import httpx
from fastapi import HTTPException

from streamarr.infrastructure.cache.control import (
    artwork_cache_enabled,
    artwork_cache_root,
)
from streamarr.infrastructure.http.http import (
    get_pinned_async_client,
    make_async_client,
)
from streamarr.infrastructure.http.net import UnsafeUrlError, safe_get
from streamarr.infrastructure.observability.metrics import record_artwork_cache_event
from streamarr.shared.retry import http_with_retries

logger = logging.getLogger(__name__)


_DEFAULT_CACHE_ROOT = Path("data/image_cache")
_MAX_BYTES: Final[int] = 8 * 1024 * 1024  # 8 MB — generous for high-res posters
_CONTENT_TYPE_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/avif": ".avif",
}


# Hosts whose artwork the proxy endpoint is allowed to fetch (SSRF guard).
ARTWORK_PROXY_HOSTS = {
    "coverartarchive.org",
    "image.tmdb.org",
    "images.igdb.com",
    "shared.fastly.steamstatic.com",
    "blz-contentstack-images.akamaized.net",
    "covers.openlibrary.org",
    "i.scdn.co",
}


TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p"


def provider_artwork_url(value: object, size: str) -> str | None:
    """Resolve provider references without sending local paths to the CDN."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.startswith(("https://", "http://")):
        return value
    # TMDB stores only the image filename. Never treat a server path,
    # network-path reference, or query string as a provider image.
    if re.fullmatch(r"/[A-Za-z0-9_-]{1,256}\.(?:jpe?g|png|webp|avif)", value, re.I):
        return f"{TMDB_IMAGE_BASE}/{size}{value}"
    return None


def is_provider_artwork(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme in {"http", "https"} and parts.hostname in ARTWORK_PROXY_HOSTS


def artwork_cache_key(source_url: str, transform_params: dict[str, object]) -> str:
    payload = json.dumps(
        {"url": source_url, "transform": transform_params},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


_ARTWORK_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/avif": "avif",
    "image/gif": "gif",
}


def _artwork_extension(media_type: str) -> str:
    return _ARTWORK_EXTENSIONS.get(media_type, "img")


def cached_artwork(cache_key: str) -> Path | None:
    # Bounded lookups even when the shared cache contains hundreds of thousands of files.
    root = artwork_cache_root(create=True)
    for extension in (*_ARTWORK_EXTENSIONS.values(), "img"):
        path = root / f"{cache_key}.{extension}"
        if path.is_file():
            return path
    return None


def artwork_cache_path(cache_key: str, media_type: str) -> Path:
    extension = _artwork_extension(media_type)
    return (artwork_cache_root(create=True) / f"{cache_key}.{extension}").resolve()


# Warmup and incoming requests share a lock only while this variant is in flight.
_artwork_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def artwork_lock(key: str) -> asyncio.Lock:
    return _artwork_locks.setdefault(key, asyncio.Lock())


def write_artwork_cache_file(cache_path: Path, content: bytes) -> None:
    """Atomically persist proxied artwork bytes to the on-disk cache."""
    # Separate worker processes may still race. Publish only complete files.
    tmp_path = cache_path.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        tmp_path.write_bytes(content)
        tmp_path.replace(cache_path)
    finally:
        tmp_path.unlink(missing_ok=True)


class ImageCacheError(Exception):
    """Raised when an original cannot be fetched or cached."""


class ImageCacheService:
    """Maintain on-disk copies of original media images.

    Concurrency: callers may race to fetch the same media GUID. We
    serialize per-GUID with an in-memory asyncio lock so the resulting
    cache file is atomic and we don't waste bandwidth re-downloading.
    """

    def __init__(
        self,
        *,
        cache_root: str | Path | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.cache_root = Path(cache_root or _DEFAULT_CACHE_ROOT)
        self.originals_dir = self.cache_root / "originals"
        self.overlays_dir = self.cache_root / "overlays"
        self.http_client = http_client or make_async_client()
        self._owns_client = http_client is None
        self._locks: dict[str, asyncio.Lock] = {}

    async def close(self) -> None:
        if self._owns_client:
            await self.http_client.aclose()

    # ------------------------------------------------------------------
    # Originals
    # ------------------------------------------------------------------

    def _lock_for(self, guid: uuid.UUID) -> asyncio.Lock:
        key = str(guid)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def find_original(self, media_guid: uuid.UUID) -> Path | None:
        """Return the cached file path for ``media_guid`` if present."""
        for ext in (".jpg", ".png", ".webp", ".avif"):
            candidate = self.originals_dir / f"{media_guid}{ext}"
            if candidate.exists():
                return candidate
        return None

    async def get_original(self, media_guid: uuid.UUID, source_url: str | None) -> Path:
        """Return a disk path containing the original bytes.

        Downloads ``source_url`` on first access. Raises
        :class:`ImageCacheError` when no URL is given and nothing is
        cached yet.
        """
        # A poster and a backdrop share a media GUID, but never a provider URL.
        if source_url and artwork_cache_enabled() and is_provider_artwork(source_url):
            key = artwork_cache_key(source_url, {})
            async with artwork_lock(key):
                path = cached_artwork(key)
                if path is not None:
                    if path.stat().st_size > _MAX_BYTES:
                        raise ImageCacheError(
                            "Cached original exceeds the rendering limit"
                        )
                    return path
                return await self._download(media_guid, source_url, shared_key=key)

        cached = self.find_original(media_guid)
        if cached is not None:
            return cached
        if not source_url:
            raise ImageCacheError(
                f"No source URL and no cached original for {media_guid}"
            )

        async with self._lock_for(media_guid):
            cached = self.find_original(media_guid)
            if cached is not None:
                return cached
            return await self._download(media_guid, source_url)

    async def _download(
        self, media_guid: uuid.UUID, source_url: str, *, shared_key: str | None = None
    ) -> Path:
        async def do_request() -> httpx.Response:
            # block_private=True mirrors the media router's _fetch_remote_image:
            # poster/backdrop URLs are user-influenced, so refuse RFC1918 /
            # private-network targets, not just loopback/link-local/reserved.
            return await safe_get(
                source_url, client=self.http_client, block_private=True
            )

        try:
            response = await http_with_retries(
                do_request, max_retries=4, base_delay=1.0, log_label="image-cache"
            )
        except UnsafeUrlError as exc:
            raise ImageCacheError(
                f"Refusing to fetch unsafe image URL {source_url}: {exc}"
            )
        if response is None:
            raise ImageCacheError(f"Image fetch exhausted retries: {source_url}")
        if response.status_code >= 400:
            raise ImageCacheError(
                f"Image fetch {source_url} returned {response.status_code}"
            )
        if len(response.content) > _MAX_BYTES:
            raise ImageCacheError(f"Image at {source_url} exceeds {_MAX_BYTES} bytes")

        content_type = (
            (response.headers.get("content-type", "") or "").split(";", 1)[0].lower()
        )
        if shared_key is not None:
            if content_type not in _ARTWORK_EXTENSIONS:
                raise ImageCacheError("Unsupported provider artwork type")
            target = artwork_cache_path(shared_key, content_type)
            await asyncio.to_thread(write_artwork_cache_file, target, response.content)
            return target

        ext = _CONTENT_TYPE_EXT.get(content_type)
        if ext is None:
            guess_ext, _ = mimetypes.guess_extension(content_type), None
            ext = guess_ext if guess_ext in {".jpg", ".png", ".webp"} else ".jpg"

        self.originals_dir.mkdir(parents=True, exist_ok=True)
        target = self.originals_dir / f"{media_guid}{ext}"
        await asyncio.to_thread(write_artwork_cache_file, target, response.content)
        logger.debug("image-cache stored %s (%d bytes)", target, len(response.content))
        return target

    # ------------------------------------------------------------------
    # Overlay outputs
    # ------------------------------------------------------------------

    def overlay_path(
        self, media_guid: uuid.UUID, source_hash: str, ext: str = ".jpg"
    ) -> Path:
        """Compute the on-disk path for a rendered overlay output."""
        return self.overlays_dir / str(media_guid) / f"{source_hash}{ext}"

    async def write_overlay(
        self,
        media_guid: uuid.UUID,
        source_hash: str,
        data: bytes,
        ext: str = ".jpg",
    ) -> Path:
        """Persist rendered ``data`` for ``media_guid``."""
        target = self.overlay_path(media_guid, source_hash, ext)
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = target.with_suffix(target.suffix + ".part")
        await asyncio.to_thread(staging.write_bytes, data)
        await asyncio.to_thread(staging.replace, target)
        return target

    async def prune_overlays_for_item(
        self, media_guid: uuid.UUID, keep_hashes: set[str]
    ) -> int:
        """Remove cached overlay outputs that are no longer current."""
        directory = self.overlays_dir / str(media_guid)
        if not directory.exists():
            return 0

        def _prune() -> int:
            removed = 0
            for entry in directory.iterdir():
                if not entry.is_file():
                    continue
                if entry.stem in keep_hashes:
                    continue
                try:
                    entry.unlink()
                    removed += 1
                except FileNotFoundError:
                    pass
            return removed

        return await asyncio.to_thread(_prune)


_MAX_REMOTE_IMAGE_BYTES = 15 * 1024 * 1024


async def fetch_remote_image(source_url: str) -> tuple[bytes, str]:
    # One pooled client per remote host: a page of 60 posters otherwise pays a
    # fresh TCP+TLS handshake for every single image.
    host = urlsplit(source_url).hostname
    client = await get_pinned_async_client(host) if host else None
    try:
        response = await safe_get(
            source_url, client=client, timeout=10.0, block_private=True
        )
    except UnsafeUrlError:
        raise HTTPException(status_code=422, detail="Only HTTP(S) images can be proxied")
    if response.status_code >= 400:
        raise HTTPException(
            status_code=502,
            detail=f"Remote image returned status {response.status_code}",
        )

    content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
    if not content_type.startswith("image/"):
        raise HTTPException(status_code=415, detail="Remote URL did not return an image")
    if len(response.content) > _MAX_REMOTE_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Remote image is too large")
    return response.content, content_type


async def warm_artwork_cache_urls(urls: Sequence[str], limit: int = 40) -> int:
    """Best-effort background warmup for exact remote artwork variants.

    Returns how many variants were actually fetched (already-cached URLs and
    failures are skipped), so callers can log a useful number.
    """
    if not artwork_cache_enabled():
        return 0

    warmed = 0
    seen: set[str] = set()
    for url in urls:
        if warmed >= limit:
            return warmed
        if not url or url in seen:
            continue
        seen.add(url)

        try:
            if not is_provider_artwork(url):
                continue
            cache_key = artwork_cache_key(url, {})
            async with artwork_lock(cache_key):
                if cached_artwork(cache_key) is not None:
                    continue

                content, media_type = await fetch_remote_image(url)
                cache_path = artwork_cache_path(cache_key, media_type)
                await asyncio.to_thread(write_artwork_cache_file, cache_path, content)
                record_artwork_cache_event("warmup", urlsplit(url).hostname)
                warmed += 1
        except Exception as exc:
            record_artwork_cache_event("warmup_failed", urlsplit(url).hostname)
            logger.debug("Failed to warm artwork cache for %s: %s", url, exc)
    return warmed
