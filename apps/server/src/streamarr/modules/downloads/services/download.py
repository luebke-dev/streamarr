"""
Download Service

This service handles download operations including adding downloads
to downloader clients, managing download status, and handling completed downloads.
"""

import asyncio
import logging
import math
import re
import uuid
from pathlib import Path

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
    promote_existing,
    reserve_download,
    submission_error,
)
from streamarr.modules.downloads.services.download_status import (
    ACCESS_DENIED,
    can_retry_submission,
    note_retry,
    poll_snapshot,
)
from streamarr.modules.downloads.services.downloader import (
    DownloaderClient,
    DownloaderService,
)
from streamarr.modules.downloads.services.import_delivery import (
    clear_import,
    defer_import,
    import_guard,
)
from streamarr.modules.downloads.services.video_source import (
    archive_matches,
    listed_video_paths,
    opaque_video,
)
from streamarr.modules.libraries.types import (
    get_library_type_for_media_item_type,
    get_plugin_for_media_type,
)
from streamarr.modules.libraries.types.book_formats import (
    ALL_EXTENSIONS as BOOK_EXTENSIONS,
)
from streamarr.modules.libraries.types.video_helpers import is_import_video
from streamarr.modules.media.models.media import (
    DOWNLOAD_LINK_TYPES,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.media.services.media_hierarchy import (
    EPISODE,
    hierarchy_labels,
    is_episode_candidate,
    show_level,
    show_parents,
)
from streamarr.modules.music.services.tracks import AUDIO_EXTENSIONS

logger = logging.getLogger(__name__)


# Errors caused by our infrastructure (full disk, dead network, NNTP timeouts,
# downloader container down, etc.) say nothing about whether the release itself
# is good. Blacklisting on these cripples future auto-download attempts —
# the release stays excluded long after the underlying problem is fixed.
# Match conservatively: substring search on the lowercased reason. Anything
# matched here marks the *link* attempt as failed but lets the release stay
# selectable; everything else gets the legacy "release is bad" treatment.
_TRANSIENT_ERROR_FRAGMENTS: tuple[str, ...] = (
    "no space left on device",
    "disk full",
    "enospc",
    # Local filesystem / mount failures. A remote-backed download dir (e.g. an
    # rclone/FUSE mount) surfaces a FULL disk as a generic EIO ("I/O error
    # (os error 5)") rather than ENOSPC, so ENOSPC alone missed it and every
    # grab blacklisted its release. These are infra faults, never a bad release.
    "i/o error",
    "input/output error",
    "os error 5",
    "stale file handle",
    "transport endpoint is not connected",
    "no such file or directory",
    "cannot create dest dir",
    "cannot create temp dir",
    "write error",
    "read-only file system",
    "os error 28",  # ENOSPC surfaced as a raw errno by some backends
    "coordinator inspection unavailable",
    "connection refused",
    "connection reset",
    "connection timed out",
    "network is unreachable",
    "temporary failure in name resolution",
    "broken pipe",
    "read timeout",
    "operation timed out",
    "503 service unavailable",
    "502 bad gateway",
    "504 gateway timeout",
)


def _is_transient_error(reason: str | None) -> bool:
    """Return True when *reason* indicates an infra problem, not a bad release."""
    if not reason:
        return False
    lowered = reason.lower()
    return any(fragment in lowered for fragment in _TRANSIENT_ERROR_FRAGMENTS)


def _poll_number(value, fallback):
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return fallback
    return number if math.isfinite(number) and number >= 0 else fallback


def _apply_poll_item(download: Download, item: dict) -> bool:
    previous = download.status, download.progress, download.speed_bps
    status = item["status"]
    progress = _poll_number(item.get("progress"), download.progress)
    speed = _poll_number(item.get("speed_bps"), 0)
    if previous[0] == DownloadStatus.PENDING:
        # A live snapshot is also an acknowledgement after a lost response.
        download.error_reason = None
    download.status = status
    if progress is not None:
        download.progress = min(progress, 100.0)
    download.speed_bps = min(int(speed), 2**63 - 1) if status == DownloadStatus.DOWNLOADING else 0
    if previous[0] != status:
        record_download_transition(previous[0], status, "poll")
    return previous != (download.status, download.progress, download.speed_bps)


def _unpacked_paths(folder: Path, kind: str | None, whitelist: set[Path]) -> list[Path]:
    if whitelist and kind in ("MOVIES", "SHOWS"):
        return list(listed_video_paths(folder, whitelist))
    nested = kind in ("BOOKS", "MUSIC", "GAMES")
    candidates = folder.rglob("*") if nested else folder.iterdir()
    return [
        path for path in candidates
        if (not whitelist or path.relative_to(folder) in whitelist)
        and not path.is_symlink() and path.is_file()
    ]


class DownloadService:
    """Service for managing downloads."""

    MOUNT_RETRY_DELAYS = (1, 2, 4, 8, 8, 8)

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
            downloader = await DownloaderService(self.db).get_model_by_id(download.downloader_id)
            if downloader is not None:
                client = None
                try:
                    client = self.get_downloader_client(downloader)
                    await client.remove(download.external_id)
                    logger.info(
                        "Cancelled download %s (%s) on %s",
                        download.title, download.external_id, downloader.label,
                    )
                except Exception as exc:
                    # Already-gone job, network glitch, or unknown
                    # downloader type — log and continue with the local
                    # delete so the user isn't blocked.
                    logger.warning(
                        "Could not cancel %s on downloader %s: %s",
                        download.external_id, downloader.label, exc,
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
        if status in ("completed", "imported", "failed", "cancelled"):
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

        # An in-memory transfer can resume immediately. A restored job has
        # to wait for a slot. Use the downloader's acknowledged state.
        download.status = {
            "queued": DownloadStatus.QUEUED,
            "paused": DownloadStatus.PAUSED,
            "downloading": DownloadStatus.DOWNLOADING,
        }[job["status"]]
        download.speed_bps = 0
        self.db.add(download)
        await self.db.commit()
        return download

    async def pause(self, download_id: uuid.UUID) -> Download | None:
        return await self._set_paused(download_id, True)

    async def resume(self, download_id: uuid.UUID) -> Download | None:
        return await self._set_paused(download_id, False)

    def get_downloader_client(self, downloader: Downloader) -> DownloaderClient:
        """Build the client configured for this downloader."""
        return DownloaderService.get_client(downloader)

    @staticmethod
    async def _submit(client: DownloaderClient, link: str, job: Download) -> str:
        response = await client.add_by_url(link, job_id=str(job.guid), priority=job.priority)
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
            record_download_transition(DownloadStatus.PENDING, job.status, "add_media_download")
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
        compatible = DownloaderService.compatible_clients(downloaders, release_link.link_type)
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
        items = poll_snapshot(await client.get_downloads())
        if not items:
            return 0
        result = await self.db.execute(
            select(Download)
            .where(
                Download.downloader_id == downloader.guid,
                Download.external_id.in_(items),
                Download.status.not_in(DownloadStatus.ACTIVE_EXCLUSIONS),
            )
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        updated = 0
        promotions: list[tuple[str, int]] = []
        for download in result.scalars().all():
            job_id = download.external_id
            if not job_id:
                continue
            item = items[job_id]
            actual = item.get("priority")
            if isinstance(actual, int) and 1 <= actual <= PLAY_NOW:
                if actual > download.priority:
                    # Preserve a boost accepted before the server update.
                    download.priority = actual
                elif (
                    actual < download.priority
                    and download.priority in (PREFETCH, PLAY_NOW)
                    and item["status"] != DownloadStatus.PAUSED
                ):
                    promotions.append((job_id, download.priority))
            if _apply_poll_item(download, item):
                updated += 1
        await self.db.commit()
        for job_id, priority in promotions:
            await promote_existing(client, job_id, priority)
        return updated

    is_valid_video_file = staticmethod(is_import_video)

    def is_valid_audio_file(self, file_path: Path) -> bool:
        """Check if a file is a valid audio file."""
        if not file_path.is_file():
            return False
        return file_path.suffix.lower() in AUDIO_EXTENSIONS

    def is_valid_book_file(self, file_path: Path) -> bool:
        """Check if a file is a valid ebook or audiobook file."""
        if not file_path.is_file():
            return False
        # Do not import generic release notes as books.
        suffix = file_path.suffix.lower()
        return suffix != ".txt" and suffix in BOOK_EXTENSIONS

    def is_valid_media_file(self, file_path: Path, media_type: str) -> bool:
        """Check if a file is valid for the given media type."""
        library_type = get_library_type_for_media_item_type(media_type)
        if library_type == "MUSIC":
            return self.is_valid_audio_file(file_path)
        if library_type == "BOOKS":
            return self.is_valid_book_file(file_path)
        if library_type == "GAMES":
            return self.is_valid_game_file(file_path)
        return self.is_valid_video_file(file_path)

    @staticmethod
    def is_valid_game_file(file_path: Path) -> bool:
        """A ROM/game file (console ROM, disc image, PC installer/archive).

        Console ROMs aren't videos, so the default video check wrongly rejected
        them (\"No valid media files found\"). RetroArch also loads zipped ROMs,
        so archives count too.
        """
        from streamarr.modules.gaming.services.game_platforms import (
            ROM_EXTENSIONS,
            pc_payload,
        )

        return file_path.suffix.lower() in ROM_EXTENSIONS or pc_payload(file_path)

    @staticmethod
    def _title_tokens(text: str) -> set[str]:
        """Lowercased alphanumeric tokens of length >= 3 from a release-style
        name. The trailing "-GROUP" release tag is stripped first — otherwise
        two unrelated releases that happen to share a release group (x265-FuN)
        would appear to "match"."""
        from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser

        cleaned = ReleaseParser.RELEASE_GROUP_PATTERN.sub("", Path(text).stem)
        tokens = set()
        for token in re.split(r"[^A-Za-z0-9]+", cleaned.lower()):
            if len(token) < 3 or token.isdigit():
                continue
            # "s01e01" is not a title token: season/episode parity is checked
            # separately, and counting it here would make two different shows
            # look like the same release.
            if re.fullmatch(r"s\d{1,2}(e\d{1,3})?", token):
                continue
            tokens.add(token)
        return tokens

    async def _expected_release_title(self, media_item: MediaItem) -> str:
        """The text a release name is expected to contain for this item.

        For an episode that is the *show* title plus SxxExx, not the episode
        title: episode titles are localized in the metadata (German "Freiheitstag"
        for "Freedom Day") while scene releases carry the English title, so
        comparing them rejects perfectly good imports.
        """
        fallback = media_item.title or ""
        parent, grandparent = await show_parents(self.db, media_item)
        if parent is None:
            return fallback
        labels = hierarchy_labels(media_item, parent, grandparent)
        title = labels["show_title"]
        if not title or show_level(media_item, parent) != EPISODE:
            return title or fallback
        return f"{title} S{labels['season_number'] or 0:02d}E{labels['episode_number'] or 0:02d}"

    def _detect_content_mismatch(
        self, download_title: str, file_name: str, library_type: str,
    ) -> str | None:
        """Return a reason string if the file clearly belongs to a different
        release than the one we asked to download; None otherwise.

        Catches rclone cross-directory leaks: a Chicago Med download that
        somehow yields a Daredevil episode, an American Pie download that
        yields Daredevil, etc. Uses a simple token-overlap check + S##E##
        parity for shows.
        """
        from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser

        if library_type == "SHOWS":
            dl = ReleaseParser.parse_show_release(download_title)
            f = ReleaseParser.parse_show_release(file_name)
            if (
                dl.season is not None
                and f.season is not None
                and (dl.season, dl.episode) != (f.season, f.episode)
            ):
                return (
                    f"S{dl.season:02d}E{dl.episode or 0:02d} expected, "
                    f"got '{file_name}' (S{f.season:02d}E{f.episode or 0:02d})"
                )

        # Token overlap: at least one alphabetic token of length >= 3 from the
        # release title must appear in the file name. "Chicago.Med...x265-FuN"
        # and "Daredevil.Born.Again...x265-FuN" still share "x265" / "FuN",
        # so drop the quality/codec/release-group boilerplate first.
        boilerplate = {
            "ac3", "dts", "web", "webrip", "bluray", "brrip", "bdrip", "hdtv",
            "dvd", "dvdrip", "720p", "1080p", "2160p", "480p", "4320p",
            "german", "english", "multi", "dual", "sub", "subbed",
            "x264", "x265", "h264", "h265", "hevc", "avc", "av1", "xvid",
            "dl", "rip", "web-dl", "remux", "sdr", "hdr", "dv", "ddp",
            "ac3d", "mkv", "mp4", "avi",
        }
        dl_tokens = self._title_tokens(download_title) - boilerplate
        file_tokens = self._title_tokens(file_name) - boilerplate
        if dl_tokens and file_tokens and not (dl_tokens & file_tokens):
            return (
                f"No overlapping title tokens between '{download_title}' and "
                f"'{file_name}'"
            )
        return None

    async def get_by_external_id(
        self, external_id: str, *, lock: bool = False,
        download_guid: str | None = None, downloader_type: str | None = None,
    ) -> Download | None:
        """Get a download by its external ID.

        Args:
            external_id: The external ID from the downloader

        Returns:
            Download object if found, None otherwise
        """
        query = select(Download).where(SUPPORTED_DOWNLOAD, Download.external_id == external_id)
        if download_guid:
            query = query.where(Download.guid == uuid.UUID(download_guid))
        if downloader_type:
            query = query.where(Download.downloader_id.in_(
                select(Downloader.guid).where(func.lower(Downloader.type) == downloader_type)
            ))
        result = await self.db.execute(
            query.with_for_update().execution_options(populate_existing=True) if lock else query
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

    async def mark_as_failed(self, download: Download, reason: str | None = None) -> None:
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
                    "Cannot blacklist download %s: no release link", download.external_id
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
                retriable if retriable is not None else _is_transient_error(reason)
            )
            if is_transient:
                # Infra problem (disk full, network down, ...). Don't poison the
                # release pool — the next auto-download attempt should be free
                # to retry this release once the infra is healthy again.
                logger.warning(
                    "Skipping blacklist for release '%s' (media %s) — transient error: %s",
                    release.title, release.media_item_guid, reason,
                )
                return False

            release.blacklisted_reason = reason or "Unknown failure"
            self.db.add(release)
            await self.db.commit()
            logger.info(
                "Blacklisted release '%s' for media item %s: %s",
                release.title, release.media_item_guid, release.blacklisted_reason
            )
            return True
        except Exception as e:
            logger.error("Failed to blacklist release for download %s: %s", download.external_id, e)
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
                retriable if retriable is not None else _is_transient_error(error_msg)
            )
            if is_transient:
                logger.info(
                    "Not blacklisting link %s of release '%s' — transient error: %s",
                    failed_link.guid, release.title, error_msg,
                )
                record_download_retry_event("transient_link_retry_allowed")
            else:
                failed_link.blacklisted_reason = error_msg
                self.db.add(failed_link)

            # Find alternative links for the same release
            result = await self.db.execute(
                select(MediaReleaseLink)
                .where(MediaReleaseLink.media_release_guid == release.guid)
                .where(unblocked_source(release.media_item_guid, exclude=failed_link.guid))
                .where(MediaReleaseLink.link_type.in_(DOWNLOAD_LINK_TYPES))
                .where(MediaReleaseLink.blacklisted_reason.is_(None))
            )
            alternatives = result.scalars().all()
            if not alternatives:
                return None

            # Get the downloader to queue the alternative
            downloader = await DownloaderService(self.db).get_model_by_id(download.downloader_id)
            if not downloader:
                return None
            alt_link = next((
                other for other in alternatives
                if DownloaderService.compatible_clients([downloader], other.link_type)
            ), None)
            if not alt_link:
                return None

            replacement = await self.add_media_download(
                alt_link.guid, [downloader], download.type, download.user_guid,
                priority=download.priority,
            )
            if replacement is None:
                return None
            await note_retry(download.guid, "alternative")
            record_download_retry_event("alternative_link_queued")

            logger.info(
                "Retrying release '%s' with alternative link %s",
                release.title, alt_link.guid,
            )
            return alt_link

        except Exception as e:
            logger.error("Failed to try alternative link: %s", e)
            return None

    async def get_media_item_guid_for_download(self, download: Download) -> uuid.UUID | None:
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

    async def retry_parameters(self, download: Download | None) -> dict[str, str] | None:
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
        blacklisted = await self.blacklist_download(download, download.error_reason, retriable)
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
        download = await self.get_by_external_id(external_id, download_guid=download_guid)
        user_guid = (
            str(download.user_guid) if download and download.user_guid else None
        )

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
                return {"success": True, "files_imported": 0, "import_in_progress": True}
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

        if downloader.type == "ytdlp_downloader":
            from streamarr.modules.downloads.services.source_files import import_source

            return await import_source(self, download, path, expected_files)

        result = await self._import_from_storage(download, path, expected_files)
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

    async def _import_target(
        self, download: Download
    ) -> tuple[MediaRelease, MediaItem] | str:
        """Resolve the current release and title, or explain a broken association."""
        # A deferred import may already have expired relationships in the
        # identity map. Eagerly load missing relations without refreshing
        # unrelated collections still in use by another delivery.
        row = await self.db.scalar(
            select(Download)
            .where(Download.guid == download.guid)
            .options(
                selectinload(Download.media_release_link)
                .selectinload(MediaReleaseLink.release)
                .selectinload(MediaRelease.media_item)
                .selectinload(MediaItem.external_ids)
            )
        )
        if not row or not row.media_release_link:
            return "Media release link not found"
        release = row.media_release_link.release
        if not release:
            return "Release not found"
        if not release.media_item:
            return "Media item not found"
        return release, release.media_item

    async def _import_from_storage(
        self, download: Download, path: str, expected_files: list[str] | None
    ) -> dict:
        receipt = getattr(download, "import_receipt", None)
        if isinstance(receipt, dict):
            if receipt.get("waiting"):
                return {"success": False, "deferred": True, "blacklisted": False}
            path, expected_files = receipt["path"], receipt["files"]
        folder = Path(path)
        try:
            available = await self._wait_for_mount(folder.exists)
        except OSError:
            available = False
        if not available:
            return await defer_import(self.db, download, path, expected_files)

        target = await self._import_target(download)
        if isinstance(target, str):
            logger.error("%s for download %s", target, download.external_id)
            return {"success": False, "error": target}
        release, media_item = target

        try:
            files = await self._completed_files(folder, media_item.media_type, expected_files)
            if not files and (
                expected_files or not await asyncio.to_thread(lambda: any(folder.iterdir()))
            ):
                return await defer_import(self.db, download, path, expected_files)
            if media_item.media_type == "GAMES" and not receipt:
                # A direct worker call carries the same list as a webhook.
                download.import_receipt = {
                    "path": path,
                    "files": expected_files,
                    "attempt": 1,
                }
            return await self._import_completed(download, release, media_item, files, folder)
        except OSError:
            return await defer_import(self.db, download, path, expected_files)

    @classmethod
    async def _wait_for_mount(cls, probe):
        # Retry folder.exists() a few times: the usenet downloader runs on a
        # remote host and its /downloads dir is rclone-sftp-mounted with a
        # ~30s dir cache. The webhook-triggered TaskIQ handler races ahead of
        # the cache, so the freshly-finished directory may not be visible yet.
        for delay in cls.MOUNT_RETRY_DELAYS:
            if value := await asyncio.to_thread(probe):
                return value
            await asyncio.sleep(delay)
        return await asyncio.to_thread(probe)

    async def _completed_files(self, folder: Path, media_type, expected_files) -> list[Path]:
        kind = get_library_type_for_media_item_type(media_type)

        def single_file() -> list[Path] | None:
            if not folder.is_file():
                return None
            if folder.is_symlink() or not self.is_valid_media_file(folder, media_type):
                return []
            return [folder]

        single = await asyncio.to_thread(single_file)
        if single is not None:
            return single

        whitelist = {Path(n) for n in (expected_files or []) if n}

        def scan() -> list[Path]:
            try:
                files = _unpacked_paths(folder, kind, whitelist)
                media = [path for path in files if self.is_valid_media_file(path, media_type)]
                if kind == "BOOKS" and not media:
                    from xml.etree.ElementTree import ParseError

                    from streamarr.modules.libraries.types.gutenberg import (
                        package_gutenberg,
                    )

                    editions = [p for p in files if re.fullmatch(r"[0-9]+-h[.]html?", p.name)]
                    if len(editions) == 1:
                        try:
                            return [package_gutenberg(editions[0], set(files))]
                        except (ParseError, ValueError, RecursionError):
                            logger.warning("Unsupported Gutenberg document")
                return media
            except FileNotFoundError:
                return []

        return await self._wait_for_mount(scan)

    async def _import_completed(self, download, release, media_item, files, path) -> dict:
        library_type = get_library_type_for_media_item_type(media_item.media_type)
        if not files:
            logger.error("No valid media files found in %s", path)
            await self.mark_as_failed(download, "No valid media files found")
            blacklisted = await self.blacklist_download(download, "No valid media files found")
            return {
                "success": False,
                "error": "No valid media files",
                "blacklisted": blacklisted,
                "media_item_guid": str(media_item.guid),
            }

        if library_type not in ("SHOWS", "MOVIES"):
            return await self._run_import_plugin(download, release, media_item, files, None)

        # A verified title can stand in for one opaque file only. Keep the
        # actual path for probing and honor the series' configured numbering.
        verified_title = None
        if len(files) == 1 and opaque_video(files[0]):
            expected = await self._expected_release_title(media_item)
            if not await archive_matches(download, release, media_item, files[0], expected):
                return await self._reject_video_import(
                    download, media_item, "Cannot verify the downloaded video against the selected release"
                )
            verified_title = release.title

        plan = None
        if library_type == "SHOWS" and is_episode_candidate(media_item):
            from streamarr.modules.libraries.services.video_import import episode_plan

            plan = await episode_plan(
                self.db, media_item, files, self, verified_title=verified_title
            )
            if plan == {} or (verified_title and not plan):
                return await self._reject_video_import(
                    download, media_item, "No unambiguous episode match"
                )
        if not plan and not verified_title:
            if len(files) > 1:
                files = [await asyncio.to_thread(max, files, key=lambda file: file.stat().st_size)]
            mismatch = await self._import_mismatch(download, media_item, files[0], library_type)
            if mismatch:
                return mismatch
        return await self._run_import_plugin(download, release, media_item, files, plan)

    async def _reject_video_import(self, download, media_item, reason):
        # The download has already finished. Fetching the same URL again
        # cannot repair a mismatch. Preserve other mirrors and the release.
        link = await self.db.get(MediaReleaseLink, download.media_release_link_guid)
        if link and not link.blacklisted_reason:
            link.blacklisted_reason = "Downloaded video did not match the selected title"
        await self.mark_as_failed(download, reason)
        return {
            "success": False,
            "error": "Content mismatch",
            "blacklisted": False,
            "media_item_guid": str(media_item.guid),
        }

    async def _import_mismatch(self, download, media_item, file, library_type):
        if opaque_video(file):
            return await self._reject_video_import(
                download, media_item, "No unambiguous video match"
            )
        if not download.title:
            return None
        expected = (
            await self._expected_release_title(media_item)
            if library_type == "SHOWS"
            else download.title
        )
        reason = self._detect_content_mismatch(
            expected or download.title, file.name, library_type,
        )
        if reason:
            return await self._reject_video_import(download, media_item, reason)
        return None

    async def _run_import_plugin(self, download, release, media_item, files, plan) -> dict:
        plugin = get_plugin_for_media_type(media_item.media_type)
        if not plugin:
            logger.error(
                "No plugin found for media type '%s'", media_item.media_type
            )
            return {
                "success": False,
                "error": f"No plugin for media type: {media_item.media_type}",
            }

        release_metadata = release.release_metadata

        download_context = {
            "download": download,
            "media_item": media_item,
            "release_metadata": release_metadata,
            "release": release,
        }

        if plan:
            from streamarr.modules.libraries.services.video_import import (
                import_episodes,
            )

            result = await import_episodes(self.db, plugin, download_context, plan)
        else:
            result = await plugin.handle_completed_download(
                download_context=download_context,
                files=files,
                db=self.db,
            )

        receipt = getattr(download, "import_receipt", None)
        if (
            not result.get("success")
            and isinstance(receipt, dict)
            and _is_transient_error(result.get("error"))
        ):
            return await defer_import(self.db, download, receipt["path"], receipt["files"])
        return await self._finish_import(download, media_item, release, result)

    async def _finish_import(self, download, media_item, release, result) -> dict:
        if result.get("review_required"):
            # Ambiguous tags and competing tracks do not prove a broken release.
            await self.mark_as_failed(download, result.get("error"))
            return {
                **result,
                "media_item_guid": str(media_item.guid),
                "blacklisted": False,
            }
        if result.get("pc_package"):
            if not result.get("success") or not result.get("installation"):
                # The plugin verified the whole receipt before registering a
                # file. An unsafe or ambiguous inbox is never a bad release.
                code = result.get("error", "invalid_receipt")
                await self.mark_as_failed(
                    download, f"Game package requires review ({code})"
                )
                return {"success": False, "error": code, "blacklisted": False}
            result.update(
                media_item_guid=str(media_item.guid),
                media_type="GAMES",
                setup_required=True,
            )
            await self.mark_as_imported(download)
            return result
        if result.get("success"):
            await self.mark_as_imported(download)
            from streamarr.modules.acquisition.services.acquisition import complete
            from streamarr.modules.acquisition.services.events import record

            if result.get("tracks_kept") and not result.get("tracks_imported"):
                # Idempotent import or a lower-quality candidate. No replacement took place.
                result.update(
                    media_item_guid=str(media_item.guid),
                    media_type=media_item.media_type.value,
                )
                return result
            imported_ids = result.get("tracks_imported") or result.get("episodes_imported")
            for item_id in imported_ids or [str(media_item.guid)]:
                record(
                    self.db, uuid.UUID(item_id), "import", f"Import · {download.title}"
                )
                await complete(self.db, uuid.UUID(item_id))
            result["media_item_guid"] = str(media_item.guid)
            result["media_type"] = str(media_item.media_type.value if hasattr(media_item.media_type, "value") else media_item.media_type)
            # Keep the remote job: its files back the media_file record. The
            # retention task removes them (and the job) once eligible.
            logger.info("Marked download %s as completed.", download.external_id)
            if (
                download.is_upgrade
                and download.replaces_media_file_guid
                and str(media_item.guid) not in result.get("tracks_kept", ())
            ):
                try:
                    swapped = await self._apply_upgrade_swap(
                        download, media_item, release
                    )
                    result["upgrade_swapped"] = swapped
                except Exception as exc:
                    # Swap failure must not lose the new file; keep both,
                    # the duplicate cleanup is profile-aware and skips
                    # monitored items so nothing is clobbered.
                    logger.error(
                        "Upgrade swap failed for %s (keeping both files): %s",
                        media_item.guid, exc,
                    )
        elif download.is_upgrade:
            # Failed upgrade: keep the existing file untouched and do NOT
            # blacklist (the release isn't proven bad for first-acquire).
            error_msg = result.get("error", "Import failed")
            await self.mark_as_failed(download, error_msg)
            logger.info(
                "Upgrade import failed for %s; keeping current file",
                media_item.guid,
            )
            result["upgrade_failed"] = True
            result["media_item_guid"] = str(media_item.guid)
        else:
            # Retry a different release only if the failed one was excluded.
            error_msg = result.get("error", "Import failed")
            await self.mark_as_failed(download, error_msg)
            result["blacklisted"] = await self.blacklist_download(download, error_msg)
            result["media_item_guid"] = str(media_item.guid)

        return result

    async def _apply_upgrade_swap(
        self,
        download: Download,
        media_item: MediaItem,
        release: MediaRelease,
    ) -> bool:
        """Atomically replace the old file with the freshly-imported one.

        Ordering guarantees no "unavailable" gap: the plugin already
        created + committed the new MediaFile before we touch the old one,
        so a reader between the two always sees at least one file. If no
        new file materialised we keep the old one and bail (no data loss).
        """
        old_guid = download.replaces_media_file_guid
        old_mf = await self.db.get(MediaFile, old_guid)

        # The new file = newest MediaFile for this item that isn't the old.
        res = await self.db.execute(
            select(MediaFile)
            .where(MediaFile.media_item_guid == media_item.guid)
            .where(MediaFile.guid != old_guid)
            .order_by(
                MediaFile.imported_at.is_(None).asc(),
                MediaFile.imported_at.desc(),
                MediaFile.created_at.desc(),
            )
        )
        new_mf = res.scalars().first()
        if new_mf is None:
            logger.error(
                "Upgrade import produced no new MediaFile for %s; "
                "keeping old file",
                media_item.guid,
            )
            return False

        # Persist quality linkage on the new file (S1).
        from streamarr.modules.acquisition.services import upgrade_interfaces as ui

        await ui.link_media_file_to_release(
            self.db, new_mf, release, media_item.media_type
        )

        # Remove only the old file (its specific path), never the new one
        # and never the MediaItem. Skip deletion when the plugin imported
        # the upgrade in-place to the same path — deleting that path would
        # destroy the new content (cleanup_media_file deletes every row +
        # disk file matching the path).
        if (
            old_mf is not None
            and old_mf.guid != new_mf.guid
            and old_mf.file_path != new_mf.file_path
        ):
            from streamarr.modules.libraries.services.video_import import archive

            if not await archive(self.db, old_mf):
                await self.db.commit()
                return False
        await self.db.commit()
        logger.info(
            "Upgrade swap complete for %s: new file %s replaced %s",
            media_item.guid, new_mf.guid, old_guid,
        )
        return True

    # ------------------------------------------------------------------
    # Webhook handlers
    # ------------------------------------------------------------------
