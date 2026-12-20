"""Liveness and readiness probes.

These endpoints are intentionally unauthenticated and are mounted at the app
root (``/healthz`` / ``/readyz``) rather than under ``/api`` so orchestrators
(Docker healthchecks, Kubernetes probes, load balancers) can reach them without
credentials.

- ``/healthz`` — liveness: cheap, no external I/O. Answers "is the process
  running and able to serve HTTP?". Never touches the database/Redis/ES so a
  transient dependency outage does not cause the container to be killed.
- ``/readyz`` — readiness: verifies the backing services (Postgres, Redis,
  Elasticsearch) are reachable. Returns 503 when any dependency is down so
  traffic is withheld until the instance can actually serve requests.
"""

from __future__ import annotations

from fastapi import APIRouter
from starlette.responses import JSONResponse

from streamarr.infrastructure.observability import readiness

router = APIRouter()


@router.get("/healthz", include_in_schema=False)
async def healthz() -> dict[str, str]:
    """Liveness probe — cheap, no external dependencies."""
    return {"status": "ok"}


@router.get("/readyz", include_in_schema=False)
async def readyz() -> JSONResponse:
    """Readiness probe — verifies DB, Redis and Elasticsearch are reachable."""
    checks = {
        "database": await readiness.check_database(),
        "redis": await readiness.check_redis(),
        "elasticsearch": await readiness.check_elasticsearch(),
    }
    ready = all(checks.values())
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "checks": {name: "up" if ok else "down" for name, ok in checks.items()},
        },
    )
