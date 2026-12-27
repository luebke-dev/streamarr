"""Common search parameters for the Newznab and Torznab protocols."""

import asyncio
import logging
import re
from collections.abc import Callable
from typing import Any

from streamarr.modules.indexers.clients.base import (
    IndexerBase,
    IndexerError,
    UnsupportedSearchError,
)

logger = logging.getLogger(__name__)


def _attributes(value: Any) -> dict:
    if isinstance(value, dict):
        return value.get("@attributes") or value
    return {}


def _items(channel: dict) -> list[dict]:
    raw = channel.get("item")
    if isinstance(raw, dict):
        return [raw]
    return (
        [item for item in raw if isinstance(item, dict)]
        if isinstance(raw, list)
        else []
    )


def _channel(payload: dict) -> dict:
    channel = payload.get("channel") or {}
    if not isinstance(channel, dict):
        raise IndexerError("Invalid indexer channel")
    for data in (payload, channel):
        if "error" in data:
            code = str(_attributes(data["error"]).get("code") or "")
            if code in {"202", "203"}:
                raise UnsupportedSearchError("Search function unavailable")
            raise IndexerError("Indexer rejected search request")
    return channel


def capability_categories(data: Any) -> dict | list:
    """Accept both RSS-wrapped and top-level category responses."""
    if isinstance(data, dict) and "error" not in data:
        channel = data.get("channel")
        if isinstance(channel, dict):
            if "error" in channel:
                raise IndexerError("Indexer rejected capabilities request")
            categories = channel.get("categories") or data.get("categories", {})
            return categories if isinstance(categories, (dict, list)) else {}
        categories = data.get("categories")
        if isinstance(categories, (dict, list)):
            return categories
    raise IndexerError("Invalid response from indexer - missing capabilities")


class NabIndexer(IndexerBase):
    link_type = "nzb"

    @staticmethod
    def _values(item: dict[str, Any], name: str):
        for key in ("attr", "newznab:attr", "torznab:attr"):
            attrs = item.get(key)
            for attr in attrs if isinstance(attrs, list) else [attrs]:
                values = _attributes(attr)
                if values.get("name") == name:
                    yield values.get("value")

    @classmethod
    def _extract_size(cls, item: dict[str, Any]) -> int | None:
        sizes = [_attributes(item.get("enclosure")).get("length"), item.get("size")]
        sizes.extend(cls._values(item, "size"))
        for raw in sizes:
            try:
                size = int(raw)
            except (TypeError, ValueError, OverflowError):
                continue
            if 0 < size < 2**63:
                return size
        return None

    @classmethod
    def _seeders(cls, item: dict[str, Any]) -> int | None:
        raw = next(cls._values(item, "seeders"), item.get("seeders"))
        if raw is None or isinstance(raw, bool):
            return None
        try:
            return max(0, int(raw))
        except (ValueError, TypeError, OverflowError):
            return None

    def _result(self, item: dict[str, Any]) -> dict[str, Any]:
        link = _attributes(item.get("enclosure")).get("url") or item.get("link")
        if not isinstance(link, str):
            link = None
        # XML feeds put movie identifiers in attributes, JSON feeds can
        # supply them directly. A search by ID alone is not proof of a hit.
        ids = {}
        for key in ("imdbid", "tmdbid"):
            if value := next(self._values(item, key), None):
                ids[key] = value
        return {
            **ids,
            **item,
            "indexer_id": self.id,
            "size": self._extract_size(item),
            **({"seeders": self._seeders(item)} if self.link_type == "torrent" else {}),
            "publish_date": item.get("pubDate"),
            "link": link,
            "link_type": "magnet"
            if (link or "").startswith("magnet:")
            else self.link_type,
        }

    async def _search(self, function: str, params: dict) -> list[dict[str, Any]]:
        fields = {k: v for k, v in params.items() if v is not None}
        channel = _channel(await self._request(function=function, params=fields))
        items = _items(channel)
        response = _attributes(channel.get("response"))
        try:
            offset = max(0, int(response.get("offset") or 0))
            total = min(1000, int(response.get("total") or 0))
        except (TypeError, ValueError, OverflowError):
            total = offset = 0

        if items and total > len(items) + offset:
            step = len(items)
            semaphore = asyncio.Semaphore(max(1, self.concurrent_requests))

            async def more(start: int) -> list[dict]:
                async with semaphore:
                    page = await self._request(
                        function=function, params={**fields, "offset": start}
                    )
                    return _items(_channel(page))

            # Different servers cap page sizes differently. Bound fan-out even
            # when a broken indexer claims an implausibly large result count.
            pages = range(offset + step, min(total, offset + step * 10), step)
            for page in await asyncio.gather(
                *(more(start) for start in pages), return_exceptions=True
            ):
                if isinstance(page, Exception):
                    logger.warning("Skipped unavailable result page for %s", self.id)
                else:
                    items.extend(page)
        return [self._result(item) for item in items]

    async def fetch_recent(
        self, *, limit: int = 100, categories: str | None = None
    ) -> list[dict[str, Any]]:
        """Read only the requested number of recent releases, one page at a time."""
        fields = {"cat": categories} if categories else {}
        items = []
        while len(items) < limit:
            params = {**fields, "offset": len(items)} if items else fields
            try:
                page = _items(
                    _channel(await self._request(function="search", params=params))
                )
            except (IndexerError, ValueError):
                break
            items.extend(self._result(item) for item in page)
            if len(page) < 100:
                break
        return items[:limit]

    async def get_feed(self):
        return await self.fetch_recent()

    async def search_game(
        self,
        q: str | None = None,
        categories: str | None = None,
        **kwargs,
    ) -> list[dict[str, Any]]:
        """Search console and PC games together, honoring custom indexer mappings."""
        rows = await self._search("search", {"q": q, "cat": categories or "1000,4050"})
        for row in rows:
            # Standard PC/Games category. A generic Console category says
            # nothing about the particular console, so don't invent one.
            codes = {str(value) for value in self._values(row, "category")}
            if "4050" in codes and not any(
                code.startswith("1") and len(code) == 4 for code in codes
            ):
                row["_game_platform_hint"] = "pc"
        return rows

    async def search_music(
        self,
        q: str | None = None,
        artist: str | None = None,
        album: str | None = None,
        song: str | None = None,
        categories: str | None = None,
        accept: Callable[[dict], bool] | None = None,
        **kwargs,
    ) -> list[dict[str, Any]]:
        """Try album search, then text queries on this indexer in the same categories."""
        if artist and album:
            try:
                results = await self._search(
                    "music", {"artist": artist, "album": album, "cat": categories}
                )
            except UnsupportedSearchError:
                results = []
            if results and (accept is None or any(accept(hit) for hit in results)):
                return results

        # Some indexers silently return their unrelated latest feed for t=music.
        queries = [
            q or " ".join(filter(None, (artist, album or song))),
            " ".join(filter(None, (artist, song))) if song else "",
        ]
        seen = set()
        for query in queries:
            text = " ".join(re.sub(r"[\W_]+", " ", query).split())
            if not text or text.casefold() in seen:
                continue
            seen.add(text.casefold())
            results = await self._search("search", {"q": text, "cat": categories})
            if results and (accept is None or any(accept(hit) for hit in results)):
                return results
        return []

    async def validate_config(self, config: dict[str, Any]) -> dict[str, Any]:
        errors = []
        if not config.get("base_url"):
            errors.append("Base URL is required")
        if not config.get("api_key"):
            errors.append("API key is required")
        if not errors:
            try:
                capability_categories(await self._request(function="caps", params={}))
            except IndexerError as exc:
                errors.append(f"Connection failed: {exc}")
            except ValueError:
                errors.append("Invalid indexer response")
        return {"valid": not errors, "errors": errors}

    async def search_show(
        self,
        q: str | None = None,
        tvdb_id: str | None = None,
        imdb_id: str | None = None,
        categories: str | None = None,
        season: str | None = None,
        ep: str | None = None,
        **kwargs,
    ) -> list[dict[str, Any]]:
        """
        Searches for a TV show based on query, TVDB/IMDB ID, and/or categories.

        Uses tiered ID priority (like Sonarr): tvdbid > imdbid > query text.
        """
        params = {
            "tvdbid": tvdb_id,
            "imdbid": imdb_id,
            "q": q,
            "cat": categories,
            "season": season,
            "ep": ep,
        }
        return await self._search("tvsearch", params)

    async def search_movie(
        self,
        q: str | None = None,
        imdb_id: str | None = None,
        categories: str | None = None,
        **kwargs,
    ) -> list[dict[str, Any]]:
        """
        Searches for a movie based on query, IMDb ID, and/or categories.

        Args:
            q (str, optional): The search query string.
            imdb_id (str, optional): The IMDb ID of the movie.
            categories (str, optional): The categories to filter the search.

        Returns:
            list[dict]: A list of movies matching the search criteria, each enriched with an "indexer_id".
        """
        params = {
            "imdbid": imdb_id,
            "q": q,
            "cat": categories,
        }
        return await self._search("movie", params)
