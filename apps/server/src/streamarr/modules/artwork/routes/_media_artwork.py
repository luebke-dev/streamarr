"""Artwork proxy/cache helpers extracted from the media router.

Pure functions (env flags, cache keys/paths, the proxy host allowlist, image
transform-query building) with no request/router dependencies. Kept out of the
large ``api/v1/media.py`` so that module carries endpoints, not cache plumbing.
"""

from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from fastapi import HTTPException

from streamarr.infrastructure.cache.control import (
    artwork_cache_enabled as _artwork_cache_enabled,  # noqa: F401 - re-export
)
from streamarr.modules.artwork.services.artwork_storage import artwork_storage_root
from streamarr.modules.artwork.services.image_cache import (
    ARTWORK_PROXY_HOSTS as _ARTWORK_PROXY_HOSTS,
)
from streamarr.modules.artwork.services.image_cache import (
    artwork_cache_key as _artwork_cache_key,  # noqa: F401 - re-export
)
from streamarr.modules.artwork.services.image_cache import (
    is_provider_artwork,
)

_ARTWORK_CACHE_CONTROL = "public, max-age=31536000, immutable"


def _append_image_transform_query(source_url: str, params: dict[str, int | str]) -> str:
    if not params:
        return source_url

    parts = urlsplit(source_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update({key: str(value) for key, value in params.items()})
    return urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path,
            urlencode(query),
            parts.fragment,
        )
    )


def _validate_artwork_proxy_url(source_url: str) -> None:
    parts = urlsplit(source_url)
    if parts.scheme not in {"http", "https"}:
        raise HTTPException(
            status_code=422, detail="Only HTTP(S) artwork can be proxied"
        )
    if parts.hostname is None or parts.hostname.lower() not in _ARTWORK_PROXY_HOSTS:
        raise HTTPException(status_code=422, detail="Artwork host is not allowed")


def artwork_cache_url(source_url: str) -> str:
    """Return the local cache-proxy URL for ``source_url``, else it unchanged.

    Used as the redirect target when a pre-rendered overlay is not available
    yet: pointing the browser at the provider CDN directly would bypass the
    on-disk cache entirely and re-download the image over the internet on
    every page view. The URL is intentionally relative so it stays on
    whatever origin the request arrived on.
    """
    if not is_provider_artwork(source_url):
        return source_url
    return f"/api/media/images/proxy?url={quote(source_url, safe='')}"


def _artwork_headers(cache_key: str, cache_status: str) -> dict[str, str]:
    return {
        "Cache-Control": _ARTWORK_CACHE_CONTROL,
        "ETag": f'"{cache_key}"',
        "X-Streamarr-Artwork-Cache": cache_status,
    }


def _artwork_storage_root() -> Path:
    return artwork_storage_root()
