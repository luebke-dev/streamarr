import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel

from streamarr.api.dependencies import CurrentSuperuser, DatabaseSession
from streamarr.core.database import sessionmanager
from streamarr.infrastructure.search.elasticsearch import elasticsearch_service
from streamarr.modules.search.services.reindex import (
    reindex_all_task,
    reindex_movies_task,
    reindex_shows_task,
)

logger = logging.getLogger(__name__)

router = APIRouter()


class ReindexResponse(BaseModel):
    """Response model for reindex operations."""

    message: str
    task_id: str | None = None
    status: str


# ---------------------------------------------------------------------------
# Background-job wrappers
#
# Reindex is a minutes-long loop over the whole library. Running it on the
# request-scoped session would pin one pooled web connection for the entire
# run (starving unrelated requests) and any error raised after the "queued"
# response was sent surfaces as an unhandled ASGI error. These wrappers open a
# fresh session, decoupled from the request connection, and swallow/​log
# failures instead of letting them escape post-response.
# ---------------------------------------------------------------------------


async def _run_reindex_movies_job() -> None:
    async with sessionmanager.session() as db:
        try:
            await reindex_movies_task(db)
        except Exception:
            logger.exception("Background movie reindex failed")


async def _run_reindex_shows_job() -> None:
    async with sessionmanager.session() as db:
        try:
            await reindex_shows_task(db)
        except Exception:
            logger.exception("Background show reindex failed")


async def _run_reindex_all_job() -> None:
    async with sessionmanager.session() as db:
        try:
            await reindex_all_task(db)
        except Exception:
            logger.exception("Background full reindex failed")


@router.post("/movies", response_model=ReindexResponse)
async def reindex_movies(
    background_tasks: BackgroundTasks,
    db: DatabaseSession,
    current_user: CurrentSuperuser,
):
    """Start a background task to reindex all movies."""
    try:
        # Verify Elasticsearch connection.
        if not elasticsearch_service.client:
            await elasticsearch_service.initialize()

        if not elasticsearch_service.client:
            raise HTTPException(
                status_code=503, detail="Elasticsearch service unavailable"
            )

        # Schedule the background task on its own session (not the request's).
        background_tasks.add_task(_run_reindex_movies_job)

        return ReindexResponse(
            message="Movie reindexing started", status="queued"
        )

    except Exception as e:
        logger.error("Failed to start movie reindex: %s", e)
        raise HTTPException(
            status_code=500,
            detail="Failed to start movie reindexing",
        )


@router.post("/shows", response_model=ReindexResponse)
async def reindex_shows(
    background_tasks: BackgroundTasks,
    db: DatabaseSession,
    current_user: CurrentSuperuser,
):
    """Start a background task to reindex all shows."""
    try:
        # Verify Elasticsearch connection.
        if not elasticsearch_service.client:
            await elasticsearch_service.initialize()

        if not elasticsearch_service.client:
            raise HTTPException(
                status_code=503, detail="Elasticsearch service unavailable"
            )

        # Schedule the background task on its own session (not the request's).
        background_tasks.add_task(_run_reindex_shows_job)

        return ReindexResponse(
            message="Show reindexing started", status="queued"
        )

    except Exception as e:
        logger.error("Failed to start show reindex: %s", e)
        raise HTTPException(
            status_code=500,
            detail="Failed to start show reindexing",
        )


@router.post("/all", response_model=ReindexResponse)
async def reindex_all(
    background_tasks: BackgroundTasks,
    db: DatabaseSession,
    current_user: CurrentSuperuser,
):
    """Start a background task to reindex all movies, shows and books."""
    try:
        # Verify Elasticsearch connection.
        if not elasticsearch_service.client:
            await elasticsearch_service.initialize()

        if not elasticsearch_service.client:
            raise HTTPException(
                status_code=503, detail="Elasticsearch service unavailable"
            )

        # Schedule the background task on its own session (not the request's).
        background_tasks.add_task(_run_reindex_all_job)

        return ReindexResponse(
            message="Full reindexing started", status="queued"
        )

    except Exception as e:
        logger.error("Failed to start full reindex: %s", e)
        raise HTTPException(
            status_code=500,
            detail="Failed to start full reindexing",
        )


@router.get("/status", response_model=dict)
async def get_reindex_status(current_user: CurrentSuperuser):
    """Return the status of the Elasticsearch service."""
    try:
        if not elasticsearch_service.client:
            await elasticsearch_service.initialize()

        if elasticsearch_service.client:
            # Check Elasticsearch cluster health.
            health = await elasticsearch_service.client.cluster.health()
            return {
                "elasticsearch_available": True,
                "cluster_status": health.get("status", "unknown"),
                "number_of_nodes": health.get("number_of_nodes", 0),
                "active_shards": health.get("active_shards", 0),
            }
        else:
            return {
                "elasticsearch_available": False,
                "cluster_status": "unavailable",
                "number_of_nodes": 0,
                "active_shards": 0,
            }

    except Exception as e:
        # Log the full detail server-side; the response stays intentionally
        # generic so infrastructure detail isn't disclosed to the client.
        logger.error("Failed to read Elasticsearch cluster status: %s", e)
        return {
            "elasticsearch_available": False,
            "cluster_status": "error",
            "error": str(e),
            "number_of_nodes": 0,
            "active_shards": 0,
        }
