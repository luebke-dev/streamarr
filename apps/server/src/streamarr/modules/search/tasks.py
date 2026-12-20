import logging

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker

# Unified media models

logger = logging.getLogger(__name__)


@broker.task(task_name="streamarr.worker:reindex_all", retry_on_error=True, delay=30)
async def reindex_all() -> dict:
    from streamarr.modules.search.services.reindex import reindex_all_task

    async with sessionmanager.session() as db:
        return (await reindex_all_task(db)).model_dump()


@broker.task(task_name="streamarr.worker:reindex_movies", retry_on_error=True, delay=30)
async def reindex_movies() -> dict:
    from streamarr.modules.search.services.reindex import reindex_movies_task

    async with sessionmanager.session() as db:
        return (await reindex_movies_task(db)).model_dump()


@broker.task(task_name="streamarr.worker:reindex_shows", retry_on_error=True, delay=30)
async def reindex_shows() -> dict:
    from streamarr.modules.search.services.reindex import reindex_shows_task

    async with sessionmanager.session() as db:
        return (await reindex_shows_task(db)).model_dump()
