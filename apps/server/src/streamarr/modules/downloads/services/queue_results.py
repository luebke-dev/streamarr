"""Project confirmed transfer outcomes onto admin reads, never infer an import."""

import asyncio
import logging
from itertools import batched
from uuid import UUID
from weakref import WeakValueDictionary

from cachetools import TTLCache

from streamarr.modules.downloads.clients.base import JOB_RESULTS_LIMIT
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.services.downloader import DownloaderService

logger = logging.getLogger(__name__)

_results: TTLCache[tuple[UUID, str], str | None] = TTLCache(maxsize=16384, ttl=120)
_checks: WeakValueDictionary[UUID, asyncio.Lock] = WeakValueDictionary()
CHECKABLE = ("queued", "paused", "downloading", "in_progress")


def _valid(value: str) -> bool:
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def _cached_outcomes(
    guid: UUID, ids: set[str], active: set[str]
) -> tuple[dict[str, str], list[str]]:
    # Invalidate inside the lock. A concurrent batch may have just published
    # results for a job which has since reappeared.
    for key in ids & active:
        _results.pop((guid, key), None)
    confirmed = {}
    missing = []
    for key in ids - active:
        try:
            result = _results[guid, key]
        except KeyError:
            missing.append(key)
        else:
            if result:
                confirmed[key] = result
    return confirmed, missing


async def transfer_outcomes(
    downloader: Downloader, ids: set[str], active: set[str] | None = None
) -> dict[str, str]:
    """Resolve missing jobs in bounded batches per service and share concurrent reads."""
    ids = {key for key in ids if _valid(key)}
    if not ids:
        return {}
    guid = downloader.guid
    results: dict[str, str] = {}
    client = None
    try:
        async with asyncio.timeout(2):
            if active is None:
                client = DownloaderService.get_client(downloader)
                active = {job["external_id"] for job in await client.get_downloads()}
            async with _checks.setdefault(guid, asyncio.Lock()):
                results, missing = _cached_outcomes(guid, ids, active)
                for batch in batched(sorted(missing), JOB_RESULTS_LIMIT, strict=False):
                    client = client or DownloaderService.get_client(downloader)
                    outcomes = await client.get_job_results(list(batch))
                    results.update(outcomes)
                    for key in batch:
                        _results[guid, key] = outcomes.get(key)
    except Exception as exc:
        # Never turn an outage or an absent ID into completion.
        logger.debug("Queue results unavailable for %s (%s)", guid, type(exc).__name__)
    finally:
        if client is not None:
            await client.close()
    return results


def apply_outcome(row: dict, result: str) -> None:
    row.update(
        status="Failed" if result == "missing_segments" else result.capitalize(),
        downloader_result=result,
        status_phase=None,
        status_detail=None,
        error_reason=None,
        speed_bps=0,
        progress=100 if result == "completed" else None,
    )


async def show_queue_results(downloader: Downloader, rows: list[dict]) -> None:
    outcomes = await transfer_outcomes(downloader, {row["external_id"] for row in rows})
    for row in rows:
        if result := outcomes.get(row["external_id"]):
            apply_outcome(row, result)
