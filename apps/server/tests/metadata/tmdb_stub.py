"""Stub remote calls while exercising TMDB's actual field mapping."""

from unittest.mock import AsyncMock

from streamarr.integrations.tmdb.provider import TMDB


def tmdb_stub() -> TMDB:
    provider = TMDB(api_key="test", client=AsyncMock())
    for method in (
        "get_trending_movies",
        "get_trending_shows",
        "get_movie_details",
        "get_show_details",
        "get_show_season",
        "get_translations",
    ):
        setattr(provider, method, AsyncMock(return_value=None))
    return provider
