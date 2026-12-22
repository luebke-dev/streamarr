import hashlib
import logging
import time
from typing import Any

import httpx

from streamarr.core.config import settings
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.http.http import make_async_client
from streamarr.modules.metadata.providers.base import TokenMetadataBase
from streamarr.modules.metadata.providers.response_cache import CatalogCache
from streamarr.shared.retry import http_with_retries

logger = logging.getLogger(__name__)

_response_cache = CatalogCache()
_MAX_RETRIES = 3


class Spotify(TokenMetadataBase):
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.access_token: str | None = None
        self.token_expires_at: float | None = None
        self.base_url = "https://api.spotify.com/v1"
        self.auth_url = "https://accounts.spotify.com/api/token"

        if client is None:
            self.client = make_async_client()
        else:
            self.client = client

    def get_name(self) -> str:
        """Get the plugin name."""
        return "Spotify"

    def get_config_schema(self) -> dict[str, Any]:
        """Get configuration schema for Spotify."""
        return {
            "client_id": {
                "type": "string",
                "label": "Client ID",
                "hint": "Your Spotify Application Client ID",
                "required": True,
                "placeholder": "Enter your Spotify Client ID",
                "info_text": "Create an app at: https://developer.spotify.com/dashboard",
                "info_link": "https://developer.spotify.com/dashboard",
            },
            "client_secret": {
                "type": "password",
                "label": "Client Secret",
                "hint": "Your Spotify Application Client Secret",
                "required": True,
                "placeholder": "Enter your Spotify Client Secret",
                "info_text": "Get credentials at: https://developer.spotify.com/dashboard",
                "info_link": "https://developer.spotify.com/dashboard",
            },
        }

    async def search(self, query: str, **kwargs) -> list[dict[str, Any]]:
        """
        Search for albums, tracks, or artists.

        Args:
            query: Search query string
            **kwargs: Additional parameters like 'search_type' (album/track/artist), 'limit'

        Returns:
            list[dict]: Search results
        """
        search_type = kwargs.get("search_type", "album")
        limit = kwargs.get("limit", 10)

        if search_type == "album":
            return await self.search_albums(query, limit)
        elif search_type == "track":
            return await self.search_tracks(query, limit)
        elif search_type == "artist":
            return await self.search_artists(query, limit)
        else:
            return await self.search_albums(query, limit)

    async def get_details(self, media_id: str | int, **kwargs) -> dict[str, Any]:
        """
        Get detailed information about an album, track, or artist.

        Args:
            media_id: The Spotify ID
            **kwargs: Additional parameters like 'media_type' (album/track/artist)

        Returns:
            dict: Detailed media information
        """
        media_type = kwargs.get("media_type", "album")

        if media_type == "album":
            return await self.get_album_details(str(media_id))
        elif media_type == "track":
            return await self.get_track_details(str(media_id))
        elif media_type == "artist":
            return await self.get_artist_details(str(media_id))
        else:
            return await self.get_album_details(str(media_id))

    async def _authenticate(self) -> bool:
        """Authenticate with Spotify using Client Credentials flow"""
        try:
            response = await self.client.post(
                self.auth_url,
                data={
                    "grant_type": "client_credentials",
                },
                auth=(self.client_id, self.client_secret),
            )
            response.raise_for_status()

            data = response.json()
            self.access_token = data["access_token"]
            # Set expiry time to current time + expires_in seconds minus 5 minutes buffer
            self.token_expires_at = time.time() + data["expires_in"] - 300

            logger.info("Successfully authenticated with Spotify API")
            return True

        except Exception as e:
            logger.error(f"Failed to authenticate with Spotify API: {e}")
            return False

    def _backoff_key(self) -> str:
        digest = hashlib.sha256(self.client_id.encode()).hexdigest()
        return f"spotify:backoff:{digest}"

    async def _limited(self) -> bool:
        try:
            return bool(await (await get_redis()).exists(self._backoff_key()))
        except Exception as exc:
            logger.debug("Spotify rate limit lookup unavailable: %s", type(exc).__name__)
            return False

    async def _backoff(self, seconds: int) -> None:
        try:
            store = await get_redis()
            await store.set(self._backoff_key(), "1", ex=seconds)
        except Exception as exc:
            logger.warning("Cannot remember Spotify rate limit: %s", type(exc).__name__)

    async def _request(
        self, endpoint: str, params: dict | None = None, *, refresh: bool = False
    ) -> dict[str, Any]:
        """Make a request to the Spotify API with caching and retry on rate limit."""
        params = params or {}
        cache_key = _response_cache.key(endpoint, params)
        cached = _response_cache.get(cache_key)
        if not refresh and cached is not None:
            return cached

        if await self._limited() or not await self._ensure_authenticated():
            return {}

        async def do_request():
            response = await self.client.get(
                f"{self.base_url}/{endpoint}",
                headers={"Authorization": f"Bearer {self.access_token}"},
                params=params,
            )

            if response.status_code == 429:
                delay = response.headers.get("Retry-After", "")
                if delay.isdecimal() and int(delay) >= 5:
                    await self._backoff(int(delay))
                    raise RuntimeError(f"Spotify quota exhausted for {delay}s")
            return response

        async def refresh_auth():
            # Drop the token so _ensure_authenticated triggers a fresh fetch.
            self.access_token = None
            await self._ensure_authenticated()

        try:
            response = await http_with_retries(
                do_request,
                max_retries=_MAX_RETRIES,
                on_unauthorized=refresh_auth,
                log_label=f"Spotify {endpoint}",
            )
        except Exception as exc:
            logger.error("Spotify request failed for %s: %s", endpoint, exc)
            return {}
        if response is None:
            return {}
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            logger.error("HTTP error on %s: %s", endpoint, exc)
            return {}
        try:
            data = response.json()
        except ValueError as exc:
            logger.warning("Spotify invalid JSON for %s: %s", endpoint, exc)
            return {}
        if not isinstance(data, dict):
            return {}
        _response_cache.put(cache_key, data)
        return data

    @staticmethod
    def _market() -> str:
        # Client Credentials tokens have no user country.
        _, separator, region = (settings.metadata.locale or "").replace("_", "-").rpartition("-")
        return region.upper() if separator and len(region) == 2 and region.isalpha() else "DE"

    @staticmethod
    def _search_params(query: str, kind: str, limit: int) -> dict[str, Any]:
        return {
            "q": query,
            "type": kind,
            "limit": min(10, max(1, limit)),
            "market": Spotify._market(),
        }

    async def _search_items(self, query: str, kind: str, limit: int) -> list[dict[str, Any]]:
        result = await self._request("search", params=self._search_params(query, kind, limit))
        return (result.get(kind + "s") or {}).get("items") or []

    async def search_albums(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        return await self._search_items(query, "album", limit)

    async def search_tracks(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        return await self._search_items(query, "track", limit)

    async def search_artists(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        return await self._search_items(query, "artist", limit)

    async def get_album_details(self, album_id: str) -> dict[str, Any]:
        """Get detailed information about a specific album"""
        result = await self._request(f"albums/{album_id}")
        return result if result else {}

    async def get_albums_batch(self, album_ids: list[str]) -> list[dict[str, Any]]:
        """Get details for multiple albums in one request (max 20 per batch)."""
        albums = []
        for i in range(0, len(album_ids), 20):
            batch = album_ids[i : i + 20]
            result = await self._request("albums", params={"ids": ",".join(batch)})
            albums.extend(result.get("albums", []))
        return [a for a in albums if a]

    async def get_album_tracks(
        self, album_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Get tracks from a specific album"""
        result = await self._request(
            f"albums/{album_id}/tracks",
            params={"limit": limit, "market": self._market()},
        )

        if "items" in result:
            return result["items"]
        return []

    async def get_track_details(self, track_id: str) -> dict[str, Any]:
        """Get detailed information about a specific track"""
        result = await self._request(f"tracks/{track_id}")
        return result if result else {}

    async def get_tracks_batch(self, track_ids: list[str]) -> list[dict[str, Any]]:
        """Get details for multiple tracks in one request (max 50 per batch)."""
        tracks = []
        for i in range(0, len(track_ids), 50):
            batch = track_ids[i : i + 50]
            result = await self._request("tracks", params={"ids": ",".join(batch)})
            tracks.extend(result.get("tracks", []))
        return [t for t in tracks if t]

    async def get_artist_details(self, artist_id: str, *, refresh: bool = False) -> dict[str, Any]:
        """Get detailed information about a specific artist"""
        result = await self._request(f"artists/{artist_id}", refresh=refresh)
        return result if result else {}

    async def get_artists_batch(self, artist_ids: list[str]) -> list[dict[str, Any]]:
        """Get details for multiple artists in one request (max 50 per batch)."""
        artists = []
        for i in range(0, len(artist_ids), 50):
            batch = artist_ids[i : i + 50]
            result = await self._request("artists", params={"ids": ",".join(batch)})
            artists.extend(result.get("artists", []))
        return [a for a in artists if a]

    async def get_artist_albums(
        self,
        artist_id: str,
        limit: int | None = 20,
        include_groups: str = "album,single",
        *,
        refresh: bool = False,
    ) -> list[dict[str, Any]]:
        """Respect the requested result count across Spotify's ten-item pages."""
        albums: dict[str, dict[str, Any]] = {}
        offset = 0
        while (limit is None or len(albums) < limit) and offset <= 1000:
            page = await self._request(
                f"artists/{artist_id}/albums",
                params={
                    "limit": 10 if limit is None else min(10, limit - len(albums)),
                    "offset": offset,
                    "market": self._market(),
                    "include_groups": include_groups,
                },
                refresh=refresh,
            )
            if limit is None and not isinstance(page.get("items"), list):
                raise ConnectionError("Incomplete Spotify discography")
            items = page.get("items") or []
            previous = len(albums)
            for album in items:
                if album and album.get("id"):
                    albums.setdefault(album["id"], album)
            if not page.get("next"):
                total = page.get("total")
                if limit is None and isinstance(total, int) and total > offset + len(items):
                    raise ConnectionError("Incomplete Spotify discography")
                break
            if previous == len(albums) or offset + len(items) > 1000:
                if limit is None:
                    raise ConnectionError("Incomplete Spotify discography")
                break
            offset += len(items)
        return list(albums.values())[:None if limit is None else max(0, limit)]

    async def get_trending_albums(
        self, limit: int = 50, country: str = "DE"
    ) -> list[dict[str, Any]]:
        """Get trending albums via Spotify's new-releases endpoint.

        The previous playlist-based approach broke because Spotify no longer
        allows Client Credentials access to curated playlists (404).
        ``browse/new-releases`` is stable and returns current popular albums.
        """
        result = await self._request(
            "browse/new-releases",
            params={"limit": min(limit, 50), "country": country},
        )

        albums = result.get("albums", {}).get("items", [])
        return [a for a in albums if a and a.get("id")]

    async def get_new_releases(
        self, limit: int = 20, country: str = "US"
    ) -> list[dict[str, Any]]:
        """Get new album releases"""
        result = await self._request(
            "browse/new-releases",
            params={
                "limit": limit,
                "country": country,
            },
        )

        if "albums" in result and "items" in result["albums"]:
            return result["albums"]["items"]
        return []

    async def get_featured_playlists(
        self, limit: int = 20, country: str = "US"
    ) -> list[dict[str, Any]]:
        """Get featured playlists"""
        result = await self._request(
            "browse/featured-playlists",
            params={
                "limit": limit,
                "country": country,
            },
        )

        if "playlists" in result and "items" in result["playlists"]:
            return result["playlists"]["items"]
        return []

    async def get_categories(
        self, limit: int = 20, country: str = "US"
    ) -> list[dict[str, Any]]:
        """Get available browse categories"""
        result = await self._request(
            "browse/categories",
            params={
                "limit": limit,
                "country": country,
            },
        )

        if "categories" in result and "items" in result["categories"]:
            return result["categories"]["items"]
        return []

    async def close(self) -> None:
        """Clean up plugin resources."""
        if self.client:
            await self.client.aclose()

    async def validate_config(self, config: dict[str, Any]) -> dict[str, Any]:
        """
        Validate Spotify configuration by testing the credentials.

        Args:
            config: Configuration dictionary with 'client_id' and 'client_secret'

        Returns:
            dict: Validation result with 'valid' (bool), 'errors' (list of str)
        """
        errors = []

        client_id = config.get("client_id", "").strip()
        client_secret = config.get("client_secret", "").strip()

        if not client_id:
            errors.append("Spotify Client ID is required")
        if not client_secret:
            errors.append("Spotify Client Secret is required")

        if errors:
            return {"valid": False, "errors": errors}

        test_client = httpx.AsyncClient()
        try:
            response = await test_client.post(
                self.auth_url,
                data={"grant_type": "client_credentials"},
                auth=(client_id, client_secret),
            )
            if response.status_code in (400, 401):
                errors.append("Invalid Spotify credentials - authentication failed")
            elif response.status_code != 200:
                errors.append(f"Spotify authentication returned status {response.status_code}")
            elif token := response.json().get("access_token"):
                # Token issuance alone does not guarantee catalogue access.
                probe = await test_client.get(
                    f"{self.base_url}/search",
                    headers={"Authorization": f"Bearer {token}"},
                    params=self._search_params("Daft Punk", "artist", 1),
                )
                if probe.status_code == 403:
                    errors.append("Spotify denied search access. Check app access and Premium status.")
                elif probe.status_code == 429:
                    errors.append("Spotify search rate limit reached. Retry later.")
                elif probe.status_code != 200:
                    errors.append(f"Spotify search returned status {probe.status_code}")
                elif not isinstance(probe.json().get("artists", {}).get("items"), list):
                    errors.append("Spotify returned an invalid search response")
            else:
                errors.append("Spotify did not return an access token")
        except httpx.TimeoutException:
            errors.append("Connection to Spotify API timed out")
        except httpx.HTTPError:
            errors.append("Failed to connect to Spotify API")
        except Exception:
            errors.append("Unexpected error while validating Spotify credentials")
        finally:
            await test_client.aclose()

        return {"valid": len(errors) == 0, "errors": errors}


# Export plugin class for loader
PLUGIN_CLASS = Spotify
