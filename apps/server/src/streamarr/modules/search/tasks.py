"""Independently cancellable admin jobs using the same index writer."""

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.search.schemas.search import SearchType
from streamarr.modules.search.services.reindex import reindex_catalog


async def _rebuild(scope: SearchType) -> dict:
    async with sessionmanager.session() as db:
        return (await reindex_catalog(db, scope)).model_dump()


@broker.task(task_name="streamarr.worker:reindex_all", retry_on_error=True, delay=30)
async def reindex_all() -> dict:
    return await _rebuild(SearchType.ALL)


@broker.task(task_name="streamarr.worker:reindex_movies", retry_on_error=True, delay=30)
async def reindex_movies() -> dict:
    return await _rebuild(SearchType.MOVIES)


@broker.task(task_name="streamarr.worker:reindex_shows", retry_on_error=True, delay=30)
async def reindex_shows() -> dict:
    return await _rebuild(SearchType.SHOWS)


@broker.task(task_name="streamarr.worker:reindex_games", retry_on_error=True, delay=30)
async def reindex_games() -> dict:
    return await _rebuild(SearchType.GAMES)


@broker.task(task_name="streamarr.worker:reindex_music", retry_on_error=True, delay=30)
async def reindex_music() -> dict:
    return await _rebuild(SearchType.MUSIC)


@broker.task(task_name="streamarr.worker:reindex_books", retry_on_error=True, delay=30)
async def reindex_books() -> dict:
    return await _rebuild(SearchType.BOOKS)
