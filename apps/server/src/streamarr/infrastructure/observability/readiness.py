"""Shared readiness checks for the API and the administrator dashboard."""

import logging

from sqlalchemy import text

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.search.elasticsearch import elasticsearch_service

logger = logging.getLogger(__name__)


async def check_database() -> bool:
    try:
        async with sessionmanager.session() as db:
            await db.execute(text("SELECT 1"))
    except Exception:
        logger.warning("Readiness: database check failed", exc_info=True)
        return False
    return True


async def check_redis() -> bool:
    try:
        client = await get_redis()
        await client.ping()
    except Exception:
        logger.warning("Readiness: redis check failed", exc_info=True)
        return False
    else:
        return True


async def check_elasticsearch() -> bool:
    try:
        return bool(
            elasticsearch_service.client and await elasticsearch_service.client.ping()
        )
    except Exception:
        logger.warning("Readiness: elasticsearch check failed", exc_info=True)
        return False
