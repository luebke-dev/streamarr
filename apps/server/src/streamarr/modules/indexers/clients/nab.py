"""Common search parameters for the Newznab and Torznab protocols."""

from typing import Any

from streamarr.modules.indexers.clients.base import IndexerBase, IndexerError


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
