"""Webhook endpoints for external service callbacks.

All custom downloaders (spotify, torrent, usenet) emit the same terminal
webhook payload::

    {
        "id": <job_id>,          # external job id
        "status": <status>,      # "completed" | "done" | "failed"
        "path": <output_base>,   # the downloader's OWN output base path
        "files": [<basename>...],# whitelist of produced files (optional)
        "error": <str>,          # present on failure
        ...                      # name/category/destination are informational
    }

so the three endpoints share a single normalization + handling path
(:func:`_handle_downloader_webhook`).

Path translation (downloader container path -> backend mount path) is
configured in ONE place — :mod:`streamarr.infrastructure.storage.download_paths`, overridable via the
``DOWNLOADER_MOUNT_MAP`` env var — instead of being duplicated as
per-client ``REMOTE_PREFIX``/``LOCAL_PREFIX`` constants. The downloader
reports its own output base path in ``path`` and the backend applies the
configured remote->local translation for that downloader, so the import no
longer depends on hard-coded container-path constants scattered across the
Python client adapters.
"""

import asyncio
import hmac
import logging

from fastapi import APIRouter, Header, HTTPException, status

from streamarr.api.dependencies import DatabaseSession
from streamarr.core.config import settings
from streamarr.infrastructure.observability.metrics import (
    record_download_retry_event,
    record_download_transition,
)
from streamarr.infrastructure.storage.download_paths import (
    is_within_allowed_roots,
    map_download_path,
)
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.downloads.services.download_status import note_retry
from streamarr.modules.downloads.services.downloader import WEBHOOK_DOWNLOADERS

logger = logging.getLogger(__name__)

router = APIRouter()

_WARNED_ABOUT_MISSING_SECRET = False


def _verify_webhook_secret(x_webhook_secret: str | None, downloader_name: str) -> None:
    """Fail with 401 if the shared-secret header doesn't match.

    Fails closed: if ``DOWNLOADER_WEBHOOK_SECRET`` is unset the endpoint is
    unavailable rather than accepting unauthenticated callbacks.
    """
    global _WARNED_ABOUT_MISSING_SECRET
    configured = settings.downloader_webhook_secret

    if not configured:
        if not _WARNED_ABOUT_MISSING_SECRET:
            logger.error(
                "DOWNLOADER_WEBHOOK_SECRET is not set — rejecting %s webhooks. "
                "Set the env var to enable downloader callbacks.",
                downloader_name,
            )
            _WARNED_ABOUT_MISSING_SECRET = True
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Webhook secret is not configured",
        )

    if not x_webhook_secret or not hmac.compare_digest(x_webhook_secret, configured):
        logger.warning("Rejecting %s webhook: invalid or missing secret", downloader_name)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook secret",
        )


async def _handle_downloader_webhook(payload: dict, db, downloader_name: str) -> dict:
    """Common webhook handler for all custom downloaders.

    Expects the unified terminal payload (see module docstring). Path
    translation is done via :func:`map_download_path` for ``downloader_name``.
    """
    job_id = payload.get("id")
    job_status = payload.get("status")

    if not isinstance(job_id, str) or not job_id.strip() or not job_status:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing id or status in payload",
        )

    if job_status not in ("done", "completed", "failed"):
        logger.debug("Ignoring %s webhook for non-terminal status: %s", downloader_name, job_status)
        return {"ignored": True, "reason": "non_terminal_status"}

    service = DownloadService(db)

    download = await _find_webhook_download(service, job_id, downloader_name)
    if not download:
        logger.warning("%s webhook for unknown job: %s", downloader_name, job_id)
        return {"ignored": True, "reason": "unknown_job"}

    # A webhook may be redelivered after the import worker has committed.
    # Never move an imported job back to Completed or Failed.
    if download.status == DownloadStatus.IMPORTED:
        return {"ignored": True, "reason": "already_imported"}

    if download.status == DownloadStatus.FAILED:
        return {"ignored": True, "reason": "already_failed"}
    if job_status == "failed" and download.status == DownloadStatus.COMPLETED:
        return {"ignored": True, "reason": "already_completed"}

    if job_status == "failed":
        return await _fail_download(service, download, downloader_name, payload)
    return await _queue_import(db, download, downloader_name, payload)


async def _find_webhook_download(
    service: DownloadService, job_id: str, downloader_name: str
) -> Download | None:
    # Race condition: for fast completions (e.g. spotdl cache hits), the webhook
    # can arrive before the backend has finished creating the download record.
    # Retry a few times with a short delay.
    for attempt in range(5):
        download = await service.get_by_external_id(
            job_id, lock=True, downloader_type=WEBHOOK_DOWNLOADERS[downloader_name]
        )
        if download:
            return download
        if attempt < 4:
            await asyncio.sleep(1)
    return None


async def _queue_import(db, download: Download, downloader_name: str, payload: dict) -> dict:
    job_id = payload["id"]
    path, destination = payload.get("path"), payload.get("destination")
    if any(value is not None and not isinstance(value, str) for value in (path, destination)):
        raise HTTPException(status_code=400, detail="Invalid download path")
    raw_path = path or destination or ""
    expected_files = payload.get("files", [])
    if not isinstance(expected_files, list) or not all(
        isinstance(name, str) and name for name in expected_files
    ):
        raise HTTPException(status_code=400, detail="Invalid download file list")
    mapped_path = map_download_path(downloader_name, raw_path)

    logger.info(
        "%s webhook: job %s completed, path=%s → %s, expected files=%s",
        downloader_name, job_id, raw_path, mapped_path, expected_files,
    )

    # The webhook secret is one layer, not the sole control: never import
    # from a caller-supplied path that escapes the configured download
    # roots, even for an otherwise-valid completed job.
    if not is_within_allowed_roots(mapped_path):
        logger.warning(
            "Rejecting %s webhook for job %s: path %r is outside allowed download roots",
            downloader_name, job_id, mapped_path,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Download path is outside allowed download roots",
        )

    old_status = download.status
    download.status = DownloadStatus.COMPLETED
    download.progress = 100.0
    await db.commit()
    record_download_transition(old_status, download.status, downloader_name)

    from streamarr.modules.downloads.tasks import handle_completed_download

    await handle_completed_download.kiq(job_id, mapped_path, expected_files, str(download.guid))
    return {"processed": True, "action": "import_queued", "path": mapped_path}


async def _fail_download(
    service: DownloadService, download: Download, downloader_name: str, payload: dict
) -> dict:
    job_id = payload["id"]
    error_msg = payload.get("error") or "Download failed"
    if not isinstance(error_msg, str):
        raise HTTPException(status_code=400, detail="Invalid download error")
    # Authoritative infra-vs-release classification from the downloader
    # (it knows whether a local write/IO/disk fault or a bad release caused
    # the failure). Optional — older downloaders omit it, in which case the
    # service falls back to matching the error text.
    retriable = payload.get("retriable")
    if not isinstance(retriable, bool):
        retriable = None
    old_status = download.status
    download.status = DownloadStatus.FAILED
    download.error_reason = error_msg
    await service.db.commit()
    record_download_transition(old_status, download.status, downloader_name)

    logger.warning(
        "%s webhook: job %s failed (retriable=%s): %s",
        downloader_name, job_id, retriable, error_msg,
    )

    # Try alternative link for the same release before blacklisting
    alt_link = await service.try_alternative_link(download, error_msg, retriable)
    if alt_link:
        record_download_retry_event("alternative_link_selected")
        logger.info(
            "%s webhook: retrying same release with alternative link %s",
            downloader_name, alt_link.guid,
        )
        return {
            "processed": True,
            "action": "retry_alternative_link",
            "error": error_msg,
        }

    # No alternative links — blacklist the release and try the next one
    # (a retriable infra failure is never blacklisted; see blacklist_download).
    media_item_guid = await service.retry_after_failure(download, retriable)
    user_guid = str(download.user_guid) if download.user_guid else None

    if media_item_guid:
        from streamarr.modules.acquisition.tasks import auto_download_media_item

        logger.info(
            "%s webhook: no alternative links, retrying media item %s with next release",
            downloader_name, media_item_guid,
        )
        await auto_download_media_item.kiq(str(media_item_guid), None, user_guid)
        await note_retry(download.guid, "search")
        record_download_retry_event("next_release_queued")

    return {
        "processed": True,
        "action": "failed_blacklisted_retry_queued" if media_item_guid else "failed_no_retry",
        "error": error_msg,
        "media_item_guid": str(media_item_guid) if media_item_guid else None,
    }


@router.post("/spotdl", status_code=200)
async def spotdl_webhook(
    payload: dict,
    db: DatabaseSession,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
):
    """Webhook for the Spotify downloader (spotify-downloader)."""
    _verify_webhook_secret(x_webhook_secret, "spotdl")
    return await _handle_downloader_webhook(payload, db, "spotdl")


@router.post("/torrent", status_code=200)
async def torrent_webhook(
    payload: dict,
    db: DatabaseSession,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
):
    """Webhook for the torrent downloader (torrent-downloader)."""
    _verify_webhook_secret(x_webhook_secret, "torrent")
    return await _handle_downloader_webhook(payload, db, "torrent")


@router.post("/usenet", status_code=200)
async def usenet_webhook(
    payload: dict,
    db: DatabaseSession,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
):
    """Webhook for the Usenet downloader (usenet-downloader)."""
    _verify_webhook_secret(x_webhook_secret, "usenet")
    return await _handle_downloader_webhook(payload, db, "usenet")
