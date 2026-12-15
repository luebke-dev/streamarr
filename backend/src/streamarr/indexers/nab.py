"""Common search parameters for the Newznab and Torznab protocols."""

from typing import Any

from streamarr.indexers.base import IndexerBase


class NabIndexer(IndexerBase):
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
