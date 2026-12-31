"""Show confirmed transfer outcomes without synthesizing completion webhooks."""

import asyncio
import logging
from itertools import batched
from uuid import UUID

import httpx
from cachetools import TTLCache

from streamarr.modules.downloads.clients.base import HttpDownloader, terminal_status
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.services.downloader import DownloaderService

logger = logging.getLogger(__name__)

# Bound cold history reads across refreshes. A live job always wins over a
# cached outcome. A 404 only defers the next check, it never implies success.
_results: TTLCache[tuple[UUID, str], str | None] = TTLCache(maxsize=4096, ttl=120)
_MAX_LOOKUPS = 32


async def _lookup(client: HttpDownloader, key: tuple[UUID, str]) -> None:
    try:
        job = await client.get_job(key[1])
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            _results[key] = None
        return
    except (httpx.HTTPError, TimeoutError, ValueError):
        return
    result = terminal_status(job, key[1])
    if result:
        # Never pass free-form downloader errors, file names or URLs to the UI.
        if result == "failed" and "segment(s) missing" in str(job.get("error")):
            result = "missing_segments"
        _results[key] = result


async def _check(downloader: Downloader, ids: set[str]) -> None:
    client = DownloaderService.get_client(downloader)
    try:
        async with asyncio.timeout(2):
            for job in await client.get_downloads():
                job_id = job.get("external_id")
                if isinstance(job_id, str) and job_id in ids:
                    ids.remove(job_id)
                    _results.pop((downloader.guid, job_id), None)
            missing = [(downloader.guid, job_id) for job_id in ids]
            uncached = [key for key in missing if key not in _results]
            for batch in batched(uncached[:_MAX_LOOKUPS], 4, strict=False):
                await asyncio.gather(*(_lookup(client, key) for key in batch))
    finally:
        await client.close()


async def show_queue_results(downloader: Downloader, rows: list[dict]) -> None:
    """Project onto admin response dictionaries only. Keep the import path intact."""
    ids = set()
    for row in rows:
        try:
            job_id = row["external_id"]
            if isinstance(job_id, str) and str(UUID(job_id)) == job_id:
                ids.add(job_id)
        except ValueError:
            continue
    if not ids:
        return
    try:
        await _check(downloader, ids)
    except Exception as exc:
        # Preserve the history even if one of the configured services is offline.
        logger.debug(
            "Queue results unavailable for %s (%s)", downloader.guid, type(exc).__name__
        )
    for row in rows:
        job_id = row["external_id"]
        if job_id not in ids or not (result := _results.get((downloader.guid, job_id))):
            continue
        row.update(
            status="Failed" if result == "missing_segments" else result.capitalize(),
            downloader_result=result,
            status_phase=None,
            status_detail=None,
            error_reason=None,
            speed_bps=0,
            progress=100 if result == "completed" else None,
        )
