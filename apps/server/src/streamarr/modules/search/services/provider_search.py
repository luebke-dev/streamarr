"""
Provider search transforms and per-provider search methods.

This module extracts the *provider* responsibility out of the search God
module (``streamarr.modules.search.services.search``): turning raw provider payloads (TMDB,
IGDB, Open Library) into the unified search-hit format and running
the per-provider search calls.

The behaviour is intentionally identical to the original ``SearchService``
methods — this is a pure move. ``SearchService`` mixes this class in, so all
methods bind to the same instance (``self``) and keep sharing the client
cache, DB session and settings held on the facade.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from streamarr.integrations.igdb.provider import IGDB
from streamarr.integrations.tmdb.provider import TMDB
from streamarr.modules.metadata.providers.response_cache import CatalogCache
from streamarr.modules.search.schemas.search import SearchRequest, SearchType

logger = logging.getLogger(__name__)

# Kept here (single definition) and re-exported by streamarr.modules.search.services.search so
# the facade and the import-queue module can share the exact same tuple.
TRANSIENT_SEARCH_ERRORS = (httpx.HTTPError, TimeoutError, ConnectionError, OSError)

# Only public provider payloads. Local IDs, user lists and permissions are
# evaluated on every request. MusicBrainz already has its own response cache.
_sections = CatalogCache(seconds=120)


async def catalog_section(
    label: str,
    request: SearchRequest,
    fetch: Callable[[], Awaitable[dict[str, Any]]],
    language: str | None = None,
) -> dict[str, Any]:
    """Reuse the upstream result when paging, sorting or changing type tabs."""
    params: dict[str, Any] = {"q": request.query}
    if label.startswith("tmdb_"):
        params["language"] = language
        if request.year_from == request.year_to:
            params["year"] = request.year_from
    key = _sections.key(label, params)
    if cached := _sections.get(key):
        return cached
    result = await fetch()
    # Some clients also return an empty list after exhausting retries.
    hits = result.get("hits") if result else None
    if hits and all(
        hit.get("source") in {"tmdb", "igdb", "openlibrary"}
        and not hit.get("in_library") and not hit.get("id")
        for hit in hits
    ):
        _sections.put(key, result)
    return result


class ProviderSearchMixin:
    """Provider-facing transforms and per-provider search methods.

    Mixed into :class:`streamarr.modules.search.services.search.SearchService`. Client
    acquisition (``_get_tmdb_client`` etc.) stays on the facade; these methods
    receive an already-constructed client as an argument.
    """

    # ── Search-hit builder ─────────────────────────────────────────────

    @staticmethod
    def _relevance_score(raw: float, index: int, divisor: float = 100) -> float:
        """Compute a 0-10 relevance score from a raw value and result position."""
        base = (raw or 0) / divisor
        position_boost = max(0, 1 - (index * 0.05))
        return min(base + position_boost, 10.0)

    @staticmethod
    def _build_search_hit(*, overrides: dict[str, Any]) -> dict[str, Any]:
        """
        Return a search-hit dict with sensible defaults.

        Callers pass only the fields that differ from the defaults via
        *overrides*.
        """
        hit: dict[str, Any] = {
            "id": None,
            "tmdb_id": None,
            "igdb_id": None,
            "type": SearchType.MOVIES,
            "score": 0.0,
            "title": "",
            "original_title": None,
            "description": None,
            "tagline": None,
            "poster_path": None,
            "backdrop_path": None,
            "release_date": None,
            "first_air_date": None,
            "genres": [],
            "genre_ids": [],
            "created_at": None,
            "updated_at": None,
            "status": None,
            "number_of_seasons": None,
            "number_of_episodes": None,
            "popularity": None,
            "vote_average": None,
            "vote_count": None,
            "source": "provider",
            "in_library": False,
        }
        hit.update(overrides)
        return hit

    # ── TMDB ─────────────────────────────────────────────────────────────

    async def _search_tmdb_movies(
        self, tmdb: TMDB, request: SearchRequest
    ) -> dict[str, Any]:
        """Search TMDB for movies."""
        try:
            year = None
            if request.year_from and request.year_from == request.year_to:
                year = request.year_from

            logger.debug("Calling TMDB search_movies: query='%s', year=%s", request.query, year)
            results = await tmdb.search_movies(request.query or "", year=year)
            logger.debug(
                "TMDB search_movies raw result: %s - keys: %s",
                type(results), results.keys() if isinstance(results, dict) else 'N/A',
            )

            if not results or "results" not in results:
                logger.warning("TMDB search_movies returned no 'results' key: %s", results)
                return {"hits": [], "total": 0}

            hits = []
            for idx, movie in enumerate(results.get("results", [])):
                hit = self._transform_tmdb_movie(movie, idx)
                hits.append(hit)

            return {
                "hits": hits,
                "total": results.get("total_results", len(hits)),
            }

        except TRANSIENT_SEARCH_ERRORS as e:
            logger.error("TMDB movie search error: %s", e)
            return {"hits": [], "total": 0, "error": str(e)}

    async def _search_tmdb_shows(
        self, tmdb: TMDB, request: SearchRequest
    ) -> dict[str, Any]:
        """Search TMDB for TV shows."""
        try:
            year = request.year_from if request.year_from == request.year_to else None
            results = await tmdb.search_shows(request.query or "", year=year)
            logger.debug(
                "TMDB search/tv raw result: %s - keys: %s",
                type(results), results.keys() if isinstance(results, dict) else 'N/A',
            )

            if not results or "results" not in results:
                logger.warning("TMDB search/tv returned no 'results' key: %s", results)
                return {"hits": [], "total": 0}

            hits = []
            for idx, show in enumerate(results.get("results", [])):
                hit = self._transform_tmdb_show(show, idx)
                hits.append(hit)

            return {
                "hits": hits,
                "total": results.get("total_results", len(hits)),
            }

        except TRANSIENT_SEARCH_ERRORS as e:
            logger.error("TMDB show search error: %s", e)
            return {"hits": [], "total": 0, "error": str(e)}

    def _transform_tmdb_movie(self, movie: dict, index: int) -> dict[str, Any]:
        """Transform TMDB movie result to unified search hit format."""
        return self._build_search_hit(overrides={
            "tmdb_id": movie.get("id"),
            "type": SearchType.MOVIES,
            "score": self._relevance_score(movie.get("popularity", 0), index),
            "title": movie.get("title", ""),
            "original_title": movie.get("original_title"),
            "description": movie.get("overview"),
            "poster_path": movie.get("poster_path"),
            "backdrop_path": movie.get("backdrop_path"),
            "release_date": movie.get("release_date"),
            "genre_ids": movie.get("genre_ids", []),
            "popularity": movie.get("popularity"),
            "vote_average": movie.get("vote_average"),
            "vote_count": movie.get("vote_count"),
            "source": "tmdb",
        })

    def _transform_tmdb_show(self, show: dict, index: int) -> dict[str, Any]:
        """Transform TMDB show result to unified search hit format."""
        return self._build_search_hit(overrides={
            "tmdb_id": show.get("id"),
            "type": SearchType.SHOWS,
            "score": self._relevance_score(show.get("popularity", 0), index),
            "title": show.get("name", ""),
            "original_title": show.get("original_name"),
            "description": show.get("overview"),
            "poster_path": show.get("poster_path"),
            "backdrop_path": show.get("backdrop_path"),
            "first_air_date": show.get("first_air_date"),
            "genre_ids": show.get("genre_ids", []),
            "popularity": show.get("popularity"),
            "vote_average": show.get("vote_average"),
            "vote_count": show.get("vote_count"),
            "source": "tmdb",
        })

    # ── IGDB ─────────────────────────────────────────────────────────────

    @staticmethod
    async def _search_flat_results(request: SearchRequest, search, transform, limit: int) -> dict[str, Any]:
        try:
            rows = await search(request.query or "", limit=limit)
            hits = [transform(row, idx) for idx, row in enumerate(rows or [])]
            return {"hits": hits, "total": len(hits)}
        except TRANSIENT_SEARCH_ERRORS as exc:
            logger.error("Provider search failed (%s): %s", transform.__name__, exc)
            return {"hits": [], "total": 0, "error": str(exc)}

    async def _search_igdb_games(
        self, igdb: IGDB, request: SearchRequest
    ) -> dict[str, Any]:
        return await self._search_flat_results(
            request, igdb.search_games, self._transform_igdb_game, 20
        )

    @staticmethod
    def _igdb_cover_url(cover: dict | None) -> str | None:
        """Build a poster URL from an IGDB cover dict."""
        if isinstance(cover, dict) and cover.get("image_id"):
            return f"https://images.igdb.com/igdb/image/upload/t_cover_big/{cover['image_id']}.jpg"
        return None

    @staticmethod
    def _igdb_release_date(timestamp: int | None) -> str | None:
        """Convert a UNIX timestamp to a YYYY-MM-DD string."""
        if not timestamp:
            return None
        from datetime import UTC
        from datetime import datetime as dt
        try:
            return dt.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d")
        except (OSError, ValueError):
            return None

    def _transform_igdb_game(self, game: dict, index: int) -> dict[str, Any]:
        """Transform IGDB game result to unified search hit format."""
        genres = [g.get("name") for g in game.get("genres", []) if g.get("name")]

        return self._build_search_hit(overrides={
            "igdb_id": game.get("id"),
            "type": SearchType.GAMES,
            "score": self._relevance_score(game.get("rating", 0), index, divisor=10),
            "title": game.get("name", ""),
            "description": game.get("summary"),
            "poster_path": self._igdb_cover_url(game.get("cover")),
            "release_date": self._igdb_release_date(game.get("first_release_date")),
            "genres": genres,
            "vote_average": game.get("rating"),
            "vote_count": game.get("rating_count"),
            "source": "igdb",
        })

    # ── Open Library ─────────────────────────────────────────────────────

    async def _search_openlibrary_books(
        self, request: SearchRequest
    ) -> dict[str, Any]:
        """Search Open Library for books."""
        try:
            from streamarr.integrations.openlibrary.provider import OpenLibrary

            client = OpenLibrary()
            try:
                results = await client.search(request.query or "", limit=20, raise_on_error=True)
            finally:
                await client.close()

            if not results:
                return {"hits": [], "total": 0}

            hits = []
            for idx, book in enumerate(results):
                author_str = ", ".join(book.get("authors", []))
                year = book.get("year")
                hit = self._build_search_hit(overrides={
                    "openlibrary_id": book.get("id"),
                    "type": SearchType.BOOKS,
                    "score": max(0.0, 10.0 - idx * 0.5),
                    "title": book.get("title", ""),
                    "description": author_str,
                    "poster_path": book.get("cover_url"),
                    "release_date": f"{year}-01-01" if year else None,
                    "genres": book.get("subjects", [])[:5],
                    "vote_average": None,
                    "source": "openlibrary",
                })
                hits.append(hit)

            return {"hits": hits, "total": len(hits)}

        except TRANSIENT_SEARCH_ERRORS as e:
            logger.error("Open Library book search error: %s", e)
            return {"hits": [], "total": 0, "error": str(e)}
