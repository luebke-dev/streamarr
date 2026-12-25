"""Public ListenBrainz rankings. This provider never submits listening history."""

import asyncio
import re
from typing import Any

import httpx

from streamarr.infrastructure.http.http import make_async_client
from streamarr.integrations.musicbrainz.provider import valid_mbid
from streamarr.modules.metadata.providers.base import MetadataBase
from streamarr.modules.metadata.providers.response_cache import CatalogCache

_ROOT = "https://api.listenbrainz.org/1"
_CACHE = CatalogCache(max_bytes=2 * 1024 * 1024, seconds=6 * 3600)
_BACKOFF = CatalogCache(max_bytes=64 * 1024, seconds=60)


def _recordings(rows: list, artist_id: str) -> list[dict]:
    """Take only first-billed appearances, retaining the external rank."""
    by_recording: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        artists = row.get("artist_mbids")
        if not isinstance(artists, list) or not artists or artists[0] != artist_id:
            continue
        mbid = valid_mbid(row.get("recording_mbid"))
        listens = row.get("total_listen_count")
        title = row.get("recording_name")
        if (
            not mbid
            or not isinstance(listens, int)
            or listens <= 0
            or not isinstance(title, str)
            or not title.strip()
        ):
            continue
        by_recording.setdefault(
            mbid,
            {
                "id": mbid,
                "title": title,
                "listens": listens,
                "duration_ms": row.get("length"),
                "album": row.get("release_name"),
            },
        )
    return sorted(by_recording.values(), key=lambda row: -row["listens"])


def _radio_artists(grouped: dict, seed: str) -> list[str]:
    """Use only the public artist IDs from LB Radio. No remote playback URLs."""
    artists = []
    for key, rows in grouped.items():
        mbid = valid_mbid(key)
        if (
            mbid
            and mbid != seed
            and isinstance(rows, list)
            and any(
                isinstance(row, dict) and row.get("similar_artist_mbid") == mbid
                for row in rows
            )
        ):
            artists.append(mbid)
    return artists[:30]


class ListenBrainz(MetadataBase):
    def __init__(
        self, user_token: str | None = None, *, client: httpx.AsyncClient | None = None
    ):
        self._token = user_token.strip() if isinstance(user_token, str) else ""
        self._client = client

    def get_name(self) -> str:
        return "ListenBrainz"

    def get_config_schema(self) -> dict[str, Any]:
        return {
            "user_token": {
                "type": "password",
                "label": "ListenBrainz user token",
                "required": True,
                "write_only": True,
                "hint": "Clear the field and save to remove the token.",
                "info_text": "Get your token in ListenBrainz settings. Only public artist IDs are sent.",
                "info_link": "https://listenbrainz.org/settings/",
            }
        }

    async def _get(self, path: str) -> Any:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,256}", self._token):
            return None
        if self._client is None:
            self._client = make_async_client()
        try:
            async with asyncio.timeout(3):
                response = await self._client.get(
                    f"{_ROOT}/{path}",
                    headers={
                        "Authorization": f"Token {self._token}",
                        "User-Agent": "Streamarr/1.0 (https://github.com/luebke-dev/streamarr)",
                        "Accept": "application/json",
                    },
                    follow_redirects=False,
                )
                response.raise_for_status()
                return response.json()
        except (TimeoutError, httpx.HTTPError, ValueError):
            return None

    async def validate_config(self, config: dict[str, Any]) -> dict[str, Any]:
        result = await self._get("validate-token")
        if isinstance(result, dict) and result.get("valid") is True:
            return {"valid": True, "errors": []}
        return {"valid": False, "errors": ["ListenBrainz could not verify this token."]}

    async def get_details(self, media_id: str | int, **kwargs) -> dict[str, Any]:
        artist_id = valid_mbid(media_id)
        if not self._token or not artist_id:
            return {}
        radio = kwargs.get("radio") is True
        key = _CACHE.key("radio" if radio else "top-recordings", {"artist": artist_id})
        if cached := _CACHE.get(key):
            return cached
        if _BACKOFF.get(key):
            return {}
        path = (
            f"lb-radio/artist/{artist_id}?mode=medium&max_similar_artists=30"
            "&max_recordings_per_artist=2&pop_begin=0&pop_end=100"
            if radio
            else f"popularity/top-recordings-for-artist/{artist_id}"
        )
        rows = await self._get(path)
        if radio and isinstance(rows, dict):
            result: dict[str, Any] = {"artists": _radio_artists(rows, artist_id)}
        elif not radio and isinstance(rows, list):
            result = {"recordings": _recordings(rows, artist_id)}
        else:
            _BACKOFF.put(key, {"failed": True})
            return {}
        _CACHE.put(key, result)
        return result

    async def search(self, query: str, **kwargs) -> list[dict[str, Any]]:
        # ListenBrainz ranks known artists, MusicBrainz resolves names.
        return []

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
