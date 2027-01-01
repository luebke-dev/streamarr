"""Validate a completed delivery, import it via the library plugin, and apply upgrades."""

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.services import import_files
from streamarr.modules.downloads.services.download_status import is_transient_error
from streamarr.modules.downloads.services.import_delivery import defer_import
from streamarr.modules.downloads.services.video_source import (
    archive_matches,
    opaque_video,
)
from streamarr.modules.libraries.services.video_titles import (
    content_mismatch,
    expected_release_title,
)
from streamarr.modules.libraries.types import (
    get_library_type_for_media_item_type,
    get_plugin_for_media_type,
)
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
)
from streamarr.modules.media.services.media_hierarchy import is_episode_candidate

logger = logging.getLogger(__name__)


class ImportLifecycle(Protocol):
    """The importer only needs the current transaction and terminal transitions."""

    db: AsyncSession

    async def mark_as_imported(self, download: Download) -> None: ...
    async def mark_as_failed(
        self, download: Download, reason: str | None = None
    ) -> None: ...
    async def blacklist_download(
        self, download: Download, reason: str | None = None
    ) -> bool: ...


class DownloadImporter:
    def __init__(self, downloads: ImportLifecycle):
        self.downloads = downloads
        self.db = downloads.db

    async def import_target(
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

    async def import_from_storage(
        self, download: Download, path: str, expected_files: list[str] | None
    ) -> dict:
        receipt = getattr(download, "import_receipt", None)
        if isinstance(receipt, dict):
            if receipt.get("waiting"):
                return {"success": False, "deferred": True, "blacklisted": False}
            path, expected_files = receipt["path"], receipt["files"]
        folder = Path(path)
        try:
            available = await import_files.wait_for_mount(folder.exists)
        except OSError:
            available = False
        if not available:
            return await defer_import(self.db, download, path, expected_files)

        target = await self.import_target(download)
        if isinstance(target, str):
            logger.error("%s for download %s", target, download.external_id)
            return {"success": False, "error": target}
        release, media_item = target

        try:
            files = await import_files.completed_files(
                folder, media_item.media_type, expected_files
            )
            if not files and (
                expected_files
                or not await asyncio.to_thread(lambda: any(folder.iterdir()))
            ):
                return await defer_import(self.db, download, path, expected_files)
            if media_item.media_type == "GAMES" and not receipt:
                # A direct worker call carries the same list as a webhook.
                download.import_receipt = {
                    "path": path,
                    "files": expected_files,
                    "attempt": 1,
                }
            return await self._import_completed(
                download, release, media_item, files, folder
            )
        except OSError:
            return await defer_import(self.db, download, path, expected_files)

    async def _import_completed(
        self, download, release, media_item, files, path
    ) -> dict:
        library_type = get_library_type_for_media_item_type(media_item.media_type)
        if not files:
            logger.error("No valid media files found in %s", path)
            await self.downloads.mark_as_failed(download, "No valid media files found")
            blacklisted = await self.downloads.blacklist_download(
                download, "No valid media files found"
            )
            return {
                "success": False,
                "error": "No valid media files",
                "blacklisted": blacklisted,
                "media_item_guid": str(media_item.guid),
            }

        if library_type not in ("SHOWS", "MOVIES"):
            return await self._run_import_plugin(
                download, release, media_item, files, None
            )

        # A verified title can stand in for one opaque file only. Keep the
        # actual path for probing and honor the series' configured numbering.
        verified_title = None
        if len(files) == 1 and opaque_video(files[0]):
            expected = await expected_release_title(self.db, media_item)
            if not await archive_matches(
                download, release, media_item, files[0], expected
            ):
                return await self._reject_video_import(
                    download,
                    media_item,
                    "Cannot verify the downloaded video against the selected release",
                )
            verified_title = release.title

        plan = None
        if library_type == "SHOWS" and is_episode_candidate(media_item):
            from streamarr.modules.libraries.services.video_import import episode_plan

            plan = await episode_plan(
                self.db, media_item, files, verified_title=verified_title
            )
            if plan == {} or (verified_title and not plan):
                return await self._reject_video_import(
                    download, media_item, "No unambiguous episode match"
                )
        if not plan and not verified_title:
            if len(files) > 1:
                files = [
                    await asyncio.to_thread(
                        max, files, key=lambda file: file.stat().st_size
                    )
                ]
            mismatch = await self._import_mismatch(
                download, media_item, files[0], library_type
            )
            if mismatch:
                return mismatch
        return await self._run_import_plugin(download, release, media_item, files, plan)

    async def _reject_video_import(self, download, media_item, reason):
        # The download has already finished. Fetching the same URL again
        # cannot repair a mismatch. Preserve other mirrors and the release.
        link = await self.db.get(MediaReleaseLink, download.media_release_link_guid)
        if link and not link.blacklisted_reason:
            link.blacklisted_reason = (
                "Downloaded video did not match the selected title"
            )
        await self.downloads.mark_as_failed(download, reason)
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
            await expected_release_title(self.db, media_item)
            if library_type == "SHOWS"
            else download.title
        )
        reason = content_mismatch(
            expected or download.title,
            file.name,
            library_type,
        )
        if reason:
            return await self._reject_video_import(download, media_item, reason)
        return None

    async def _run_import_plugin(
        self, download, release, media_item, files, plan
    ) -> dict:
        plugin = get_plugin_for_media_type(media_item.media_type)
        if not plugin:
            logger.error("No plugin found for media type '%s'", media_item.media_type)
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
            and is_transient_error(result.get("error"))
        ):
            return await defer_import(
                self.db, download, receipt["path"], receipt["files"]
            )
        return await self.finish_import(download, media_item, release, result)

    async def finish_import(self, download, media_item, release, result) -> dict:
        if result.get("review_required"):
            # Ambiguous tags and competing tracks do not prove a broken release.
            await self.downloads.mark_as_failed(download, result.get("error"))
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
                await self.downloads.mark_as_failed(
                    download, f"Game package requires review ({code})"
                )
                return {"success": False, "error": code, "blacklisted": False}
            result.update(
                media_item_guid=str(media_item.guid),
                media_type="GAMES",
                setup_required=True,
            )
            await self.downloads.mark_as_imported(download)
            return result
        if result.get("success"):
            await self.downloads.mark_as_imported(download)
            from streamarr.modules.acquisition.services.acquisition import complete
            from streamarr.modules.acquisition.services.events import record

            if result.get("tracks_kept") and not result.get("tracks_imported"):
                # Idempotent import or a lower-quality candidate. No replacement took place.
                result.update(
                    media_item_guid=str(media_item.guid),
                    media_type=media_item.media_type.value,
                )
                return result
            imported_ids = result.get("tracks_imported") or result.get(
                "episodes_imported"
            )
            for item_id in imported_ids or [str(media_item.guid)]:
                record(
                    self.db, uuid.UUID(item_id), "import", f"Import · {download.title}"
                )
                await complete(self.db, uuid.UUID(item_id))
            result["media_item_guid"] = str(media_item.guid)
            result["media_type"] = str(
                media_item.media_type.value
                if hasattr(media_item.media_type, "value")
                else media_item.media_type
            )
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
                        media_item.guid,
                        exc,
                    )
        elif download.is_upgrade:
            # Failed upgrade: keep the existing file untouched and do NOT
            # blacklist (the release isn't proven bad for first-acquire).
            error_msg = result.get("error", "Import failed")
            await self.downloads.mark_as_failed(download, error_msg)
            logger.info(
                "Upgrade import failed for %s; keeping current file",
                media_item.guid,
            )
            result["upgrade_failed"] = True
            result["media_item_guid"] = str(media_item.guid)
        else:
            # Retry a different release only if the failed one was excluded.
            error_msg = result.get("error", "Import failed")
            await self.downloads.mark_as_failed(download, error_msg)
            result["blacklisted"] = await self.downloads.blacklist_download(
                download, error_msg
            )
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
                "Upgrade import produced no new MediaFile for %s; keeping old file",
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
            media_item.guid,
            new_mf.guid,
            old_guid,
        )
        return True

    # ------------------------------------------------------------------
    # Webhook handlers
    # ------------------------------------------------------------------
