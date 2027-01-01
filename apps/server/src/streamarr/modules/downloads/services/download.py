"""
Download Service

This service handles download operations including adding downloads
to downloader clients, managing download status, and handling completed downloads.
"""

import asyncio
import logging
import uuid

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.infrastructure.observability.metrics import (
    record_download_retry_event,
    record_download_transition,
)
from streamarr.modules.downloads.clients.base import (
    NORMAL,
    PLAY_NOW,
    PREFETCH,
    JobFinished,
)
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.queries import SUPPORTED_DOWNLOAD, unblocked_source
from streamarr.modules.downloads.services.dispatch import (
    confirmed_missing,
    lock_submission,
    missing_playback_job,
    pending_submissions,
    reserve_download,
    submission_error,
)
from streamarr.modules.downloads.services.download_status import (
    ACCESS_DENIED,
    FINISHED_TRANSFERS,
    can_retry_submission,
    is_transient_error,
    note_retry,
)
from streamarr.modules.downloads.services.downloader import (
    DownloaderClient,
    DownloaderService,
)
from streamarr.modules.downloads.services.import_delivery import (
    clear_import,
    import_guard,
)
from streamarr.modules.downloads.services.importer import DownloadImporter
from streamarr.modules.downloads.services.transfer_state import (
    acknowledge_transfer,
    sync_live_transfers,
)
from streamarr.modules.media.models.media import (
    DOWNLOAD_LINK_TYPES,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)

logger = logging.getLogger(__name__)


class DownloadService:
    """Service for managing downloads."""

    def __init__(self, db: AsyncSession):
        """Initialize the download service.

        Args:
            db: Database session
        """
        self.db = db

    async def delete(self, download_id: uuid.UUID) -> Download | None:
        """Delete a download by ID and cancel it on the downloader.

        Removing the row alone leaves the job running on the downloader
        (eating bandwidth + a Newshosting connection slot). Best-effort
        DELETE on the downloader's job endpoint first; we still drop the
        row even if the cancel call fails so a stale or unreachable
        downloader can't trap the entry forever.

        Args:
            download_id: GUID of the download to delete

        Returns:
            The deleted Download if found, None otherwise
        """
        download = await self.db.get(Download, download_id)
        if not download:
            return None

        if download.external_id and download.downloader_id:
            downloader = await DownloaderService(self.db).get_model_by_id(
                download.downloader_id
            )
            if downloader is not None:
                client = None
                try:
                    client = self.get_downloader_client(downloader)
                    await client.remove(download.external_id)
                    logger.info(
                        "Cancelled download %s (%s) on %s",
                        download.title,
                        download.external_id,
                        downloader.label,
                    )
                except Exception as exc:
                    # Already-gone job, network glitch, or unknown
                    # downloader type — log and continue with the local
                    # delete so the user isn't blocked.
                    logger.warning(
                        "Could not cancel %s on downloader %s: %s",
                        download.external_id,
                        downloader.label,
                        exc,
                    )
                finally:
                    if client is not None:
                        await client.close()

        await self.db.delete(download)
        await self.db.commit()
        return download

    async def _set_paused(
        self, download_id: uuid.UUID, paused: bool
    ) -> Download | None:
        """Pause or resume a download on its downloader.

        The downloader is the source of truth for run state; the local
        ``status`` is reconciled by the regular poll, but we set it eagerly
        so the UI reflects the action immediately.
        """
        download = await self.db.get(Download, download_id)
        if not download:
            return None
        status = download.status.lower()
        if status in FINISHED_TRANSFERS:
            raise JobFinished(status)
        if not (download.external_id and download.downloader_id):
            raise ValueError("Download has not been submitted")

        downloader = await DownloaderService(self.db).get_model_by_id(
            download.downloader_id
        )
        if downloader is None:
            return None
        client = self.get_downloader_client(downloader)
        try:
            change = client.pause_download if paused else client.resume_job
            job = await change(download.external_id)
        finally:
            await client.close()

        return await acknowledge_transfer(self.db, download, job["status"])

    async def pause(self, download_id: uuid.UUID) -> Download | None:
        return await self._set_paused(download_id, True)

    async def resume(self, download_id: uuid.UUID) -> Download | None:
        return await self._set_paused(download_id, False)

    def get_downloader_client(self, downloader: Downloader) -> DownloaderClient:
        """Build the client configured for this downloader."""
        return DownloaderService.get_client(downloader)

    @staticmethod
    async def _submit(client: DownloaderClient, link: str, job: Download) -> str:
        response = await client.add_by_url(
            link, job_id=str(job.guid), priority=job.priority
        )
        external_id = response.get("job_id")
        if not external_id:
            raise ValueError("Missing job acknowledgement")
        return external_id

    async def _dispatch_pending(
        self, job: Download, link: MediaReleaseLink, targets: list[Downloader]
    ) -> Download | None:
        from streamarr.modules.downloads.clients.ytdlp_downloader import YtdlpDownloader
        from streamarr.modules.downloads.services.youtube_music import recording

        for target in targets:
            replay = job.dispatch_started_at is not None
            if not await lock_submission(self.db, job, target):
                if job.status != DownloadStatus.PENDING:
                    return job
                continue
            client = self.get_downloader_client(target)
            try:
                if isinstance(client, YtdlpDownloader):
                    try:
                        selection = recording(link.release, link)
                    except ValueError:
                        await self.mark_as_failed(job, "Invalid YouTube recording")
                        return None
                    result = await client.submit(
                        job.guid, selection.inspection, job.priority
                    )
                    external_id = result["id"]
                else:
                    external_id = await self._submit(client, link.link, job)
            except Exception as exc:
                job.error_reason = submission_error(exc)
                logger.warning(
                    "Downloader %s submission for %s failed (%s)",
                    target.guid,
                    job.guid,
                    job.error_reason,
                )
                if (
                    not replay
                    and isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code in {400, 413, 422}
                ):
                    # A definitive refusal is not an ambiguous transfer. Do not
                    # blacklist a release based on a client validation response.
                    await self.mark_as_failed(
                        job, "Downloader rejected the download descriptor"
                    )
                    return None
                if replay or not isinstance(
                    exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
                ):
                    # Ambiguous acceptance. Only replay on this very same
                    # internal service, with the original idempotency key.
                    break
                job.dispatch_started_at = None
                job.external_id = None
                continue
            finally:
                await client.close()
            job.external_id = external_id
            job.status = DownloadStatus.QUEUED
            job.error_reason = None
            await self.db.commit()
            record_download_transition(
                DownloadStatus.PENDING, job.status, "add_media_download"
            )
            return job
        await self.db.commit()
        return None

    async def add_media_download(
        self,
        release_link_guid: str | uuid.UUID,
        downloaders: list[Downloader],
        media_type: str,
        user_guid: uuid.UUID | None = None,
        *,
        priority: int = NORMAL,
        reservation: uuid.UUID | None = None,
    ) -> Download | None:
        """Add a media download to the first available downloader.

        Unified method for all media types (movies, shows, games, etc.).

        Args:
            release_link_guid: GUID of the MediaReleaseLink
            downloaders: List of available downloaders
            media_type: Type of media ("movie", "show", "game", etc.)

        Returns:
            The created Download object if successful, None otherwise
        """
        # Fetch release link with relationships
        release_link_guid = uuid.UUID(str(release_link_guid))
        result = await self.db.execute(
            select(MediaReleaseLink)
            .where(MediaReleaseLink.guid == release_link_guid)
            .options(
                selectinload(MediaReleaseLink.release).selectinload(
                    MediaRelease.media_item
                )
            )
        )
        release_link = result.scalars().first()
        if not release_link:
            logger.error("Release link with GUID %s not found.", release_link_guid)
            return None

        media_item = release_link.release.media_item
        compatible = DownloaderService.compatible_clients(
            downloaders, release_link.link_type
        )
        if not compatible:
            return None
        job = await reserve_download(
            self.db,
            Download(
                guid=uuid.uuid4(),
                downloader_id=compatible[0].guid,
                title=media_item.title,
                type=getattr(media_item.media_type, "value", media_type),
                status=DownloadStatus.PENDING,
                priority=priority,
                media_release_link_guid=release_link_guid,
                user_guid=user_guid,
            ),
            reservation=reservation,
        )
        # Neither an old broker delivery nor a fresh manual release selection
        # can replace the admin's explicit retry after an indexer refusal.
        if job is None or job.error_reason in ACCESS_DENIED:
            await self.db.commit()
            return None
        # A sibling track can share a pending album. Only its original
        # reservation may submit the URL, even if a different mirror wins here.
        if (
            job.media_release_link_guid != release_link.guid
            or job.status != DownloadStatus.PENDING
            or (job.dispatch_started_at is not None and job.external_id is None)
        ):
            await self.db.commit()
            return job
        compatible.sort(key=lambda d: d.guid != job.downloader_id)
        return await self._dispatch_pending(job, release_link, compatible)

    async def retry_denied_submission(self, download_id: uuid.UUID) -> bool:
        """One explicit admin retry, using the existing client, ID, link and priority."""
        job = await self.db.scalar(
            pending_submissions()
            .where(Download.guid == download_id)
            .options(selectinload(Download.downloader))
        )
        if job is None or not can_retry_submission(job):
            return False
        target = job.downloader
        client = self.get_downloader_client(target)
        try:
            if not await confirmed_missing(self.db, job, target, client):
                return False
        finally:
            await client.close()
        result = await self._dispatch_pending(job, job.media_release_link, [target])
        return result is not None and result.status == DownloadStatus.QUEUED

    async def recover_playback(
        self, downloader: Downloader, client: DownloaderClient
    ) -> None:
        """Replay the original job, never a new grab or a different provider."""
        job = await missing_playback_job(self.db, downloader, client)
        if job is not None:
            await self._dispatch_pending(job, job.media_release_link, [downloader])

    async def update_downloads_from_client(
        self, downloader: Downloader, client: DownloaderClient
    ) -> int:
        """Synchronize live progress without replaying terminal side effects.

        Only the signed webhook carries the exact import manifest and failure
        classification. Skip rows held by a webhook or user action until the
        next poll, and never let a stale snapshot undo a finished transfer.
        """
        return await sync_live_transfers(self.db, downloader, client)

    async def get_by_external_id(
        self,
        external_id: str,
        *,
        lock: bool = False,
        download_guid: str | None = None,
        downloader_type: str | None = None,
    ) -> Download | None:
        """Get a download by its external ID.

        Args:
            external_id: The external ID from the downloader

        Returns:
            Download object if found, None otherwise
        """
        query = select(Download).where(
            SUPPORTED_DOWNLOAD, Download.external_id == external_id
        )
        if download_guid:
            query = query.where(Download.guid == uuid.UUID(download_guid))
        if downloader_type:
            query = query.where(
                Download.downloader_id.in_(
                    select(Downloader.guid).where(
                        func.lower(Downloader.type) == downloader_type
                    )
                )
            )
        result = await self.db.execute(
            query.with_for_update().execution_options(populate_existing=True)
            if lock
            else query
        )
        return result.scalar_one_or_none()

    async def mark_as_imported(self, download: Download) -> None:
        """Mark a download as imported.

        Args:
            download: The download to mark
        """
        old_status = download.status
        clear_import(download)
        download.status = DownloadStatus.IMPORTED
        self.db.add(download)
        await self.db.commit()
        record_download_transition(old_status, download.status, "import")

    async def mark_as_failed(
        self, download: Download, reason: str | None = None
    ) -> None:
        """Mark a download as failed.

        Args:
            download: The download to mark
            reason: Optional failure reason
        """
        old_status = download.status
        clear_import(download)
        download.status = DownloadStatus.FAILED
        download.error_reason = reason
        if reason:
            logger.error("Download %s failed: %s", download.external_id, reason)
        self.db.add(download)
        from streamarr.modules.acquisition.services.acquisition import failed

        guid = await self.get_media_item_guid_for_download(download)
        if isinstance(guid, uuid.UUID):
            await failed(self.db, guid)
        await self.db.commit()
        record_download_transition(old_status, download.status, "failure")

    async def blacklist_download(
        self,
        download: Download,
        reason: str | None = None,
        retriable: bool | None = None,
    ) -> bool:
        """Blacklist the release associated with a failed download.

        Sets `blacklisted_reason` on the MediaRelease so that it is
        excluded from future automatic selection.

        Args:
            download: The failed download
            reason: Human-readable failure reason
            retriable: Authoritative infra-vs-release classification from the
                downloader. When ``True`` the failure was the downloader's/
                infrastructure's fault (disk IO, network) and the release is
                NOT blacklisted. When ``None`` (older downloaders that don't
                report it) we fall back to matching the reason text.

        Returns:
            True if the release was successfully blacklisted.
        """
        try:
            await self.db.refresh(download, attribute_names=["media_release_link"])
            if not download.media_release_link:
                logger.warning(
                    "Cannot blacklist download %s: no release link",
                    download.external_id,
                )
                return False

            await self.db.refresh(
                download.media_release_link, attribute_names=["release"]
            )
            release = download.media_release_link.release
            if not release:
                logger.warning(
                    "Cannot blacklist download %s: no release", download.external_id
                )
                return False

            if release.blacklisted_reason:
                logger.info("Release '%s' is already blacklisted", release.title)
                return True

            # Prefer the downloader's structured classification; fall back to
            # matching the free-text reason only when it isn't reported.
            is_transient = (
                retriable if retriable is not None else is_transient_error(reason)
            )
            if is_transient:
                # Infra problem (disk full, network down, ...). Don't poison the
                # release pool — the next auto-download attempt should be free
                # to retry this release once the infra is healthy again.
                logger.warning(
                    "Skipping blacklist for release '%s' (media %s) — transient error: %s",
                    release.title,
                    release.media_item_guid,
                    reason,
                )
                return False

            release.blacklisted_reason = reason or "Unknown failure"
            self.db.add(release)
            await self.db.commit()
            logger.info(
                "Blacklisted release '%s' for media item %s: %s",
                release.title,
                release.media_item_guid,
                release.blacklisted_reason,
            )
            return True
        except Exception as e:
            logger.error(
                "Failed to blacklist release for download %s: %s",
                download.external_id,
                e,
            )
            return False

    async def try_alternative_link(
        self, download: Download, error_msg: str, retriable: bool | None = None
    ) -> MediaReleaseLink | None:
        """Try an alternative download link for the same release.

        When a download fails (e.g. missing Usenet articles), another indexer
        may have the same release.  This method marks the failed link, finds
        an untried link for the same release, and queues a new download.

        ``retriable`` is the downloader's structured infra-vs-release verdict
        (see :meth:`blacklist_download`); when ``None`` we fall back to matching
        the ``error_msg`` text.

        Returns the alternative link if one was found and queued, else None.
        """
        try:
            await self.db.refresh(download, attribute_names=["media_release_link"])
            failed_link = download.media_release_link
            if not failed_link:
                return None

            await self.db.refresh(failed_link, attribute_names=["release"])
            release = failed_link.release
            if not release:
                return None

            # Mark the failed link so we don't retry it — unless this was an
            # infra hiccup (full disk, network), in which case keep the link
            # selectable so the release can be retried after recovery.
            is_transient = (
                retriable if retriable is not None else is_transient_error(error_msg)
            )
            if is_transient:
                logger.info(
                    "Not blacklisting link %s of release '%s' — transient error: %s",
                    failed_link.guid,
                    release.title,
                    error_msg,
                )
                record_download_retry_event("transient_link_retry_allowed")
            else:
                failed_link.blacklisted_reason = error_msg
                self.db.add(failed_link)

            # Find alternative links for the same release
            result = await self.db.execute(
                select(MediaReleaseLink)
                .where(MediaReleaseLink.media_release_guid == release.guid)
                .where(
                    unblocked_source(release.media_item_guid, exclude=failed_link.guid)
                )
                .where(MediaReleaseLink.link_type.in_(DOWNLOAD_LINK_TYPES))
                .where(MediaReleaseLink.blacklisted_reason.is_(None))
            )
            alternatives = result.scalars().all()
            if not alternatives:
                return None

            # Get the downloader to queue the alternative
            downloader = await DownloaderService(self.db).get_model_by_id(
                download.downloader_id
            )
            if not downloader:
                return None
            alt_link = next(
                (
                    other
                    for other in alternatives
                    if DownloaderService.compatible_clients(
                        [downloader], other.link_type
                    )
                ),
                None,
            )
            if not alt_link:
                return None

            replacement = await self.add_media_download(
                alt_link.guid,
                [downloader],
                download.type,
                download.user_guid,
                priority=download.priority,
            )
            if replacement is None:
                return None
            await note_retry(download.guid, "alternative")
            record_download_retry_event("alternative_link_queued")

            logger.info(
                "Retrying release '%s' with alternative link %s",
                release.title,
                alt_link.guid,
            )
            return alt_link

        except Exception as e:
            logger.error("Failed to try alternative link: %s", e)
            return None

    async def get_media_item_guid_for_download(
        self, download: Download
    ) -> uuid.UUID | None:
        """Resolve the media_item_guid that a download belongs to.

        Navigates Download -> MediaReleaseLink -> MediaRelease -> media_item_guid.

        Returns:
            The media item GUID or None.
        """
        try:
            await self.db.refresh(download, attribute_names=["media_release_link"])
            if not download.media_release_link:
                return None
            await self.db.refresh(
                download.media_release_link, attribute_names=["release"]
            )
            if not download.media_release_link.release:
                return None
            return download.media_release_link.release.media_item_guid
        except Exception:
            return None

    async def retry_parameters(
        self, download: Download | None
    ) -> dict[str, str] | None:
        """Only retry a game on its original platform, never switch versions."""
        if download is None or download.type != MediaType.GAMES:
            return {}
        from streamarr.modules.gaming.services.game_releases import download_platform

        platform = await download_platform(self.db, download)
        return {"platform": platform} if platform else None

    async def retry_after_failure(
        self, download: Download, retriable: bool | None = None
    ) -> uuid.UUID | None:
        """Return a retry target only when the failed release is no longer selectable."""
        blacklisted = await self.blacklist_download(
            download, download.error_reason, retriable
        )
        media_guid = await self.get_media_item_guid_for_download(download)
        if media_guid and not blacklisted:
            from streamarr.modules.acquisition.services.acquisition import failed

            await failed(self.db, media_guid)
            await self.db.commit()
            return None
        return media_guid

    async def handle_failed_download(
        self, result: dict, external_id: str, *, download_guid: str | None = None
    ) -> dict | None:
        """Extract retry information from a failed/blacklisted download result.

        Checks if the result indicates a blacklisted release and recovers the
        ``media_item_guid`` and ``user_guid`` needed to queue an automatic
        retry with the next best release.

        Args:
            result: The result dict from a completed-download or refresh
                handler.  Must contain ``"blacklisted": True`` and
                ``"media_item_guid"`` to be actionable.
            external_id: The downloader's external ID for the download.

        Returns:
            A dict with ``media_item_guid`` (str) and ``user_guid``
            (str | None) if a retry should be queued, or ``None`` otherwise.
        """
        if not result.get("blacklisted") or not result.get("media_item_guid"):
            return None

        media_item_guid = result["media_item_guid"]
        download = await self.get_by_external_id(
            external_id, download_guid=download_guid
        )
        user_guid = str(download.user_guid) if download and download.user_guid else None

        logger.info(
            "Release blacklisted for media item %s, preparing retry info",
            media_item_guid,
        )
        params = await self.retry_parameters(download)
        if params is None:
            return None
        record_download_retry_event("next_release_retry_prepared")
        return {
            **params,
            "media_item_guid": media_item_guid,
            "user_guid": user_guid,
            "priority": download.priority if download else NORMAL,
        }

    async def handle_completed_download(
        self,
        external_id: str,
        path: str,
        expected_files: list[str] | None = None,
        download_guid: str | None = None,
    ) -> dict:
        """Handle a completed download by its external ID.

        This method moves the downloaded files to the library, probes them for
        metadata, and creates the appropriate file records.

        Args:
            external_id: External ID of the download from the downloader
            path: Path to the downloaded files
            expected_files: Relative paths the downloader actually produced. When
                provided, only files in this list are considered for import —
                this is the authoritative whitelist against rclone cross-dir
                leaks.

        Returns:
            dict: Result with success status and file info
        """
        if download_guid:
            guid = uuid.UUID(download_guid)
        else:
            found = await self.get_by_external_id(external_id)
            if not found:
                return {"success": False, "error": "Download not found"}
            guid = found.guid

        # Reject redeliveries before they can pile up on SELECT FOR UPDATE.
        # Plugins commit their own transactions, so the row lock alone cannot
        # cover slow file placement.
        async with import_guard(self.db, guid) as acquired:
            if not acquired:
                logger.info("Skipping concurrent import for download %s", guid)
                return {
                    "success": True,
                    "files_imported": 0,
                    "import_in_progress": True,
                }
            download = await self.get_by_external_id(
                external_id, lock=True, download_guid=str(guid)
            )
            if not download:
                logger.error("Download with external ID %s not found.", external_id)
                return {"success": False, "error": "Download not found"}
            # Cancelling an await does not stop a filesystem copy in a thread.
            # Let it record the result before giving another worker ownership.
            work = asyncio.create_task(
                self._process_completion(download, path, expected_files)
            )
            try:
                return await asyncio.shield(work)
            except asyncio.CancelledError:
                await work
                raise

    async def _process_completion(
        self, download: Download, path: str, expected_files: list[str] | None
    ) -> dict:
        # Idempotency: if a previous webhook/retry already imported this
        # download (status IMPORTED or FAILED), short-circuit before touching
        # the filesystem or creating duplicate MediaFile rows.
        if download.status == DownloadStatus.IMPORTED:
            logger.info(
                "Download %s already imported, skipping duplicate completion",
                download.external_id,
            )
            return {"success": True, "files_imported": 0, "already_imported": True}
        if download.status == DownloadStatus.FAILED:
            logger.info(
                "Download %s already marked failed, skipping",
                download.external_id,
            )
            return {"success": False, "error": "Download already failed"}

        downloader = await self.db.get(Downloader, download.downloader_id)
        if not downloader:
            logger.error("Downloader with ID %s not found.", download.downloader_id)
            return {"success": False, "error": "Downloader not found"}

        importer = DownloadImporter(self)
        if downloader.type == "ytdlp_downloader":
            from streamarr.modules.downloads.services.source_files import import_source

            return await import_source(importer, download, path, expected_files)

        result = await importer.import_from_storage(download, path, expected_files)
        kind = result.get("media_type")
        if (
            result.get("success")
            and result.get("files_imported")
            and result.get("media_item_guid")
            and kind in (MediaType.EPISODES, MediaType.SHOWS, MediaType.MOVIES)
        ):
            priority = download.priority
            result["prepare_playback"] = priority == PLAY_NOW or (
                priority == PREFETCH and kind != MediaType.MOVIES
            )
        return result
