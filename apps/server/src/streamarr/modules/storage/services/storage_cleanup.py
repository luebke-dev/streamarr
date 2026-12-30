"""Storage cleanup service for managing disk space.

Monitors disk usage for download and transcoding directories,
automatically deletes old files when thresholds are exceeded.
"""

import asyncio
import logging
import os
import shutil
import time
from collections import defaultdict
from collections.abc import Mapping
from itertools import batched
from pathlib import Path
from typing import NotRequired, TypedDict
from uuid import UUID

from sqlalchemy import delete, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.storage import HLS_ROOT, hls, hls_owner
from streamarr.modules.acquisition.services.events import record_file
from streamarr.modules.collections.services.favorite_scope import protected_items
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.media.models.media import MediaFile
from streamarr.modules.storage.models import FileRetention
from streamarr.modules.storage.services.cleanup_sources import (
    CleanupFile,
    candidates,
    remove_candidate,
)

logger = logging.getLogger(__name__)


class _TempFile(TypedDict):
    path: Path
    size: int
    age: float
    identity: os.stat_result
    owner: str


class _Cleanup(TypedDict):
    errors: NotRequired[list[str]]
    error: NotRequired[str]
    records_cleaned: NotRequired[int]
    files_scanned: NotRequired[int]
    files_deleted: NotRequired[int]
    bytes_freed: NotRequired[int]
    records_deleted: NotRequired[int]
    files_checked: NotRequired[int]
    orphaned_records: NotRequired[int]
    reacquire_enqueued: NotRequired[int]
    items_checked: NotRequired[int]
    duplicates_removed: NotRequired[int]


_ORPHAN_PAGE_SIZE = 250


def _confirmed_missing(rows):
    missing = []
    for guid, name, device in rows:
        if not name or not Path(name).is_absolute():
            continue
        path = Path(name)
        try:
            path.lstat()
        except FileNotFoundError:
            try:
                parent = path.parent.stat()
            except OSError:
                continue
            if device is None or parent.st_dev == device:
                missing.append((guid, name))
        except OSError:
            continue
    return missing


def _references_under(prefix: str):
    return select(MediaFile.file_path).where(
        MediaFile.file_path.startswith(prefix, autoescape=True)
    ).union_all(
        select(FileRetention.file_path).where(
            FileRetention.file_path.startswith(prefix, autoescape=True)
        )
    )


def _download_directories(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return [
        child for child in root.iterdir()
        if child.name != ".tmp" and not child.is_symlink() and child.is_dir()
    ]


def _purge_orphan(path: Path, cutoff: float) -> int | None:
    if path.is_symlink() or path.stat().st_mtime > cutoff:
        return None
    size = sum(f.stat().st_size for f in path.rglob("*") if not f.is_symlink() and f.is_file())
    shutil.rmtree(str(path))
    return size


class StorageCleanupService:
    """Service for monitoring and managing disk space across storage paths."""

    def __init__(self, db: AsyncSession | None = None):
        self.db = db

    @staticmethod
    def get_disk_usage(path: str) -> dict:
        """Get disk usage statistics for a path.

        Args:
            path: Filesystem path to check

        Returns:
            Dict with total, used, free bytes and usage percentage.
            Returns zeros if path does not exist.
        """
        path_obj = Path(path)
        if not path_obj.exists():
            return {
                "path": path,
                "total": 0,
                "used": 0,
                "free": 0,
                "usage_percent": 0.0,
            }

        usage = shutil.disk_usage(path)
        usage_percent = (usage.used / usage.total * 100) if usage.total > 0 else 0.0

        return {
            "path": path,
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
            "usage_percent": round(usage_percent, 2),
        }

    @staticmethod
    def get_directory_size(path: str) -> int:
        """Calculate the total size of all files in a directory (recursively).

        Args:
            path: Directory path

        Returns:
            Total size in bytes
        """
        total = 0
        path_obj = Path(path)
        if not path_obj.exists():
            return 0

        for f in path_obj.rglob("*"):
            if f.is_symlink():
                continue  # Never follow symlinks
            if f.is_file():
                try:
                    total += f.stat().st_size
                except OSError as e:
                    logger.debug("Could not stat file %s: %s", f, e)
        return total

    async def get_storage_overview(
        self,
        temp_path: str = str(HLS_ROOT),
        downloads_path: str = "/downloads",
        library_paths: list[str] | None = None,
    ) -> dict:
        """Get a complete storage overview for all managed paths.

        Args:
            temp_path: Path for transcoding temp files
            downloads_path: Path for download files
            library_paths: List of library paths to check

        Returns:
            Dict with disk usage for each path
        """
        if library_paths is None:
            library_paths = [
                "/library/movies",
                "/library/shows",
                "/library/music",
                "/library/books",
                "/library/games",
            ]

        # Directory walks can block on network mounts for several seconds.
        def scan() -> dict:
            overview = {
                "temp": {
                    **self.get_disk_usage(temp_path),
                    "directory_size": self.get_directory_size(temp_path),
                },
                "downloads": {
                    **self.get_disk_usage(downloads_path),
                    "directory_size": self.get_directory_size(downloads_path),
                },
                "libraries": {},
            }

            cache = "/cache"
            overview["cache"] = {
                **self.get_disk_usage(cache),
                "directory_size": self.get_directory_size(cache),
            }
            for lib_path in library_paths:
                name = Path(lib_path).name
                overview["libraries"][name] = {
                    **self.get_disk_usage(lib_path),
                    "directory_size": self.get_directory_size(lib_path),
                }

            return overview

        return await asyncio.to_thread(scan)

    async def cleanup_transcode_temp(
        self,
        temp_path: str = str(HLS_ROOT),
        max_age_hours: float = 2.0,
        max_size_gb: float | None = None,
    ) -> _Cleanup:
        """Clean up old transcoding temp files.

        Deletes .ts segments and .m3u8 playlists that are older than max_age_hours.
        If max_size_gb is set, also deletes oldest files when total size exceeds limit.

        Args:
            temp_path: Path to temp directory
            max_age_hours: Delete files older than this (hours)
            max_size_gb: Optional max total size in GB for temp dir

        Returns:
            Cleanup result dict
        """
        from streamarr.modules.transcoding.services.transcoding_session import (
            get_transcoding_session_service,
        )

        # A long movie may still be playing well after FFmpeg finished writing.
        # With no session inventory, leave the shared volume alone until the next sweep.
        try:
            sessions = await get_transcoding_session_service().get_all_sessions(
                active_only=True
            )
        except Exception as exc:
            logger.warning(
                "Skipping HLS cleanup, session inventory unavailable: %s",
                type(exc).__name__,
            )
            return {
                "files_scanned": 0,
                "files_deleted": 0,
                "bytes_freed": 0,
                "errors": ["Session inventory unavailable"],
            }
        return await asyncio.to_thread(
            self._cleanup_transcode_temp,
            temp_path,
            max_age_hours,
            max_size_gb,
            {session.session_id for session in sessions},
        )

    @staticmethod
    def _cleanup_transcode_temp(
        temp_path: str,
        max_age_hours: float,
        max_size_gb: float | None,
        active: set[str] | None = None,
    ) -> _Cleanup:
        result: _Cleanup = {
            "files_scanned": 0,
            "files_deleted": 0,
            "bytes_freed": 0,
            "errors": [],
        }

        temp_dir = Path(temp_path)
        if not temp_dir.exists():
            return result

        max_age_seconds = max_age_hours * 3600
        current_time = time.time()

        # Age and size cleanup use the same writer and file identity checks.
        temp_files: list[_TempFile] = []
        try:
            writers = hls.runner_writers(temp_dir)
            if active:
                writers.update(active)
            for path in temp_dir.iterdir():
                owner = hls_owner(path)
                if owner is None or owner in writers:
                    continue
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                    info = path.stat()
                    temp_files.append(
                        {
                            "path": path,
                            "owner": owner,
                            "size": info.st_size,
                            "age": current_time - info.st_mtime,
                            "identity": info,
                        }
                    )
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    result["errors"].append(f"Cannot stat {path}: {exc}")
        except OSError as exc:
            result["errors"].append(f"Cannot scan HLS directory: {exc}")
            return result
        result["files_scanned"] = len(temp_files)

        # Oldest first only when applying a size budget.
        current_size = sum(f["size"] for f in temp_files)
        allowed = current_size
        if max_size_gb is not None:
            allowed = int(max_size_gb * 1024**3)
            temp_files.sort(key=lambda f: f["identity"].st_mtime)
        for entry in temp_files:
            if entry["age"] <= max_age_seconds and current_size <= allowed:
                continue
            path = entry["path"]
            try:
                if hls.runner_owns(temp_dir, entry["owner"]):
                    continue
                current = path.lstat()
                original = entry["identity"]
                if (
                    not os.path.samestat(current, original)
                    or current.st_mtime_ns != original.st_mtime_ns
                ):
                    continue
                path.unlink()
                result["files_deleted"] += 1
                result["bytes_freed"] += entry["size"]
                current_size -= entry["size"]
            except FileNotFoundError:
                continue
            except OSError as exc:
                result["errors"].append(f"Failed to delete {path}: {exc}")

        logger.info(
            "Transcode temp cleanup: scanned %s, deleted %s, freed %.1f MB",
            result['files_scanned'], result['files_deleted'], result['bytes_freed'] / 1024 / 1024,
        )

        return result

    async def cleanup_old_downloads(
        self,
        max_age_days: int = 30,
        statuses: list[str] | None = None,
    ) -> _Cleanup:
        """Clean up old download records from the database.

        Removes download records that have been imported or failed and are
        older than max_age_days.

        Retention-safe by construction: this only deletes ``Download``
        history rows, never ``MediaFile`` rows or files on disk, so it
        cannot threaten favorited/monitored retention. (Documented so a
        future change doesn't make it cascade to files.)

        Args:
            max_age_days: Delete download records older than this (days)
            statuses: Statuses to clean up (default: Imported, Failed)

        Returns:
            Cleanup result dict
        """
        if self.db is None:
            return {"error": "No database session available", "records_deleted": 0}

        if statuses is None:
            statuses = ["Imported", "Failed"]

        result: _Cleanup = {
            "records_deleted": 0,
            "errors": [],
        }

        try:
            from datetime import UTC, datetime, timedelta

            cutoff = datetime.now(UTC) - timedelta(days=max_age_days)

            # Count before deleting
            count_result = await self.db.execute(
                select(Download)
                .where(Download.status.in_(statuses))
                .where(Download.created_at < cutoff)
            )
            old_downloads = count_result.scalars().all()
            result["records_deleted"] = len(old_downloads)

            if old_downloads:
                await self.db.execute(
                    delete(Download)
                    .where(Download.status.in_(statuses))
                    .where(Download.created_at < cutoff)
                )
                await self.db.commit()

            logger.info(
                "Download records cleanup: deleted %s records older than %s days (statuses: %s)",
                result['records_deleted'], max_age_days, ', '.join(statuses),
            )

        except Exception as e:
            result["errors"].append(f"Database error: {e}")
            logger.error("Failed to clean up download records: %s", e, exc_info=True)
            await self.db.rollback()

        return result

    async def _reacquire_missing(self, guids: set) -> int:
        from streamarr.infrastructure.observability.monitoring import (
            enqueue_backfill,
            favorite_autodownload_enabled,
            favorite_missing_leaves,
        )

        if self.db is None or not await favorite_autodownload_enabled(self.db):
            return 0
        queued = 0
        while guids:
            batch = {guids.pop() for _ in range(min(len(guids), _ORPHAN_PAGE_SIZE))}
            protected = await self._collect_protected_lineage(batch)
            missing = await favorite_missing_leaves(self.db, list(protected))
            if missing:
                queued += await enqueue_backfill(missing, None)
        return queued

    async def cleanup_orphaned_media_files(self) -> _Cleanup:
        """Find and clean up MediaFile records whose files no longer exist on disk.

        Returns:
            Cleanup result dict
        """
        if self.db is None:
            return {"error": "No database session available", "records_cleaned": 0}

        result: _Cleanup = {
            "files_checked": 0,
            "orphaned_records": 0,
            "errors": [],
        }

        try:
            # LibraryScanner owns managed paths, including rename detection.
            # Only inspect legacy files here. A missing mount is not a deletion.
            cursor = None
            orphaned_item_guids: set = set()
            while True:
                query = (
                    select(MediaFile.guid, MediaFile.file_path, MediaFile.filesystem_device)
                    .where(MediaFile.library_root.is_(None), MediaFile.library_guid.is_(None))
                    .order_by(MediaFile.guid)
                    .limit(_ORPHAN_PAGE_SIZE)
                )
                if cursor is not None:
                    query = query.where(MediaFile.guid > cursor)
                rows = (await self.db.execute(query)).all()
                if not rows:
                    break
                cursor = rows[-1].guid
                result["files_checked"] += len(rows)
                missing = await asyncio.to_thread(_confirmed_missing, rows)
                if missing:
                    # Re-check the binding in case a scan claimed or renamed it.
                    removed = await self.db.execute(
                        delete(MediaFile)
                        .where(
                            MediaFile.library_root.is_(None),
                            MediaFile.library_guid.is_(None),
                            tuple_(MediaFile.guid, MediaFile.file_path).in_(missing),
                        )
                        .returning(MediaFile.media_item_guid, MediaFile.file_path)
                    )
                    ids = []
                    for media_guid, file_path in removed:
                        record_file(self.db, media_guid, "missing", file_path)
                        ids.append(media_guid)
                    result["orphaned_records"] += len(ids)
                    orphaned_item_guids.update(ids)
                if len(rows) < _ORPHAN_PAGE_SIZE:
                    break

            if result["orphaned_records"]:
                await self.db.commit()
                try:
                    result["reacquire_enqueued"] = await self._reacquire_missing(orphaned_item_guids)
                except Exception:
                    logger.warning("Failed to enqueue re-acquisition", exc_info=True)

            logger.info(
                "Orphaned media files check: %s checked, %s orphaned records removed",
                result['files_checked'], result['orphaned_records'],
            )

        except Exception as e:
            result["errors"].append(f"Database error: {e}")
            logger.error("Failed to check orphaned media files: %s", e, exc_info=True)
            await self.db.rollback()

        return result

    async def cleanup_library_duplicates(
        self,
        library_path: str,
        keep_newest: bool = True,
    ) -> _Cleanup:
        """Prune redundant copies while retaining the largest or smallest file."""
        if self.db is None:
            return {"error": "No database session available", "duplicates_removed": 0}

        result: _Cleanup = {
            "items_checked": 0,
            "duplicates_removed": 0,
            "bytes_freed": 0,
            "errors": [],
        }

        try:
            by_item: dict[UUID, list[CleanupFile]] = defaultdict(list)
            for file in await candidates(self.db, library_path):
                by_item[file.item].append(file)
            result["items_checked"] = len(by_item)
            multiple = {item for item, files in by_item.items() if len(files) > 1}
            protected = await self._collect_protected_lineage(multiple)
            await self.db.commit()

            for item in multiple - protected:
                files = by_item[item]
                files.sort(key=lambda f: f.size or 0, reverse=keep_newest)
                for dup in files[1:]:
                    try:
                        removed = await remove_candidate(self.db, [dup], keep=files[0])
                        result["duplicates_removed"] += removed.rows
                        result["bytes_freed"] += removed.bytes_freed
                    except Exception as e:
                        result["errors"].append(
                            f"Failed to remove duplicate {dup.path}: {e}"
                        )

            logger.info(
                "Library duplicates check (%s): %s items, %s duplicates removed, %.1f MB freed",
                library_path, result['items_checked'], result['duplicates_removed'], result['bytes_freed'] / 1024 / 1024,
            )

        except Exception as e:
            result["errors"].append(f"Database error: {e}")
            logger.error("Failed to check library duplicates: %s", e, exc_info=True)
            await self.db.rollback()

        return result

    async def cleanup_rclone_retention(
        self,
        retention_days: int = 7,
        mount_prefix: str = "/downloads/",
        orphan_min_age_hours: float = 24.0,
    ) -> dict:
        """Delete rclone-backed media files older than retention_days.

        Monitored items and permanent favorites protect all their descendants.
        Every registration of a shared file must independently be eligible.
        The deletion goes through the rclone mount, so it removes the file
        from the remote too. The media_file row is also dropped; if that was
        the only file for an item, its availability_status becomes a natural
        candidate for the next search.

        Also sweeps **orphan directories** under *mount_prefix* — top-level
        dirs that are not referenced by any media_file row. These accumulate
        when a download completes but the import never created a media_file
        (failed parser, transient bug, etc.). To avoid racing with a job
        currently being imported, we only delete dirs whose mtime is older
        than *orphan_min_age_hours*.
        """
        from datetime import UTC, datetime, timedelta

        from streamarr.modules.settings.services.store import SettingsService

        if self.db is None:
            return {"error": "No database session", "files_deleted": 0}

        settings_service = SettingsService(self.db)
        protect_favorites = await settings_service.get("favorites.permanent", False)

        cutoff = datetime.now(UTC) - timedelta(days=retention_days)

        mount_prefix = f"{Path(mount_prefix)}/"
        by_path: dict[str, list[CleanupFile]] = defaultdict(list)
        for file in await candidates(self.db, mount_prefix, before=cutoff):
            by_path[file.path].append(file)
        # Cheap bulk skip. The decision to unlink is made under lock per path.
        protected = await self._collect_protected_lineage(
            {file.item for group in by_path.values() for file in group},
            include_favorites=bool(protect_favorites),
        )
        await self.db.commit()

        files_deleted = 0
        rows_deleted = 0
        skipped = 0
        errors: list[str] = []
        bytes_freed = 0

        for path, group in by_path.items():
            if any(file.item in protected for file in group):
                skipped += len(group)
                continue
            try:
                removed = await remove_candidate(self.db, group)
                if removed.protected:
                    skipped += len(group)
                if removed.bytes_freed:
                    files_deleted += 1
                    bytes_freed += removed.bytes_freed
                rows_deleted += removed.rows
            except Exception as e:
                errors.append(f"{path}: {e}")

        # Sweep orphan directories: things in /downloads/ that no media_file
        # references. These come from completed jobs whose import never
        # produced a media_file row (parser miss, code path bug, etc.).
        orphan_stats = await self._sweep_orphan_download_dirs(
            mount_prefix=mount_prefix,
            min_age_hours=orphan_min_age_hours,
        )
        files_deleted += orphan_stats["dirs_deleted"]
        bytes_freed += orphan_stats["bytes_freed"]
        errors.extend(orphan_stats["errors"])

        logger.info(
            "Rclone retention: deleted %d files (%s MB), removed %d rows, skipped %d favorited, "
            "orphan dirs purged %d (%s MB), errors=%d",
            files_deleted - orphan_stats["dirs_deleted"],
            (bytes_freed - orphan_stats["bytes_freed"]) // (1024 * 1024),
            rows_deleted, skipped,
            orphan_stats["dirs_deleted"],
            orphan_stats["bytes_freed"] // (1024 * 1024),
            len(errors),
        )
        return {
            "files_deleted": files_deleted,
            "rows_deleted": rows_deleted,
            "bytes_freed": bytes_freed,
            "skipped_favorited": skipped,
            "orphan_dirs_deleted": orphan_stats["dirs_deleted"],
            "orphan_bytes_freed": orphan_stats["bytes_freed"],
            "errors": errors,
        }

    async def _sweep_orphan_download_dirs(
        self, mount_prefix: str, min_age_hours: float
    ) -> dict:
        """Delete top-level dirs under *mount_prefix* not referenced by media_file.

        Skips dirs whose mtime is younger than *min_age_hours* so we don't
        race with an import that just finished. Also leaves any path that
        appears as a prefix of an existing media_file.file_path — the import
        registered something inside it, even if the dir name itself differs.
        """
        result: dict = {"dirs_deleted": 0, "bytes_freed": 0, "errors": []}
        root = Path(mount_prefix)
        try:
            top_level = await asyncio.to_thread(_download_directories, root)
        except OSError as exc:
            result["errors"].append(f"iter {root}: {exc}")
            return result

        if not top_level:
            return result

        if self.db is None:
            raise RuntimeError("Cannot check file references without a database session")

        # Filter known directories in bulk. Recheck only apparent orphans.
        rows = await self.db.execute(_references_under(mount_prefix))
        referenced_top_level: set[str] = set()
        prefix_len = len(mount_prefix)
        for (path,) in rows.all():
            tail = path[prefix_len:]
            top = tail.split("/", 1)[0] if tail else ""
            if top:
                referenced_top_level.add(top)

        cutoff_seconds = time.time() - (min_age_hours * 3600.0)

        for dir_path in top_level:
            if dir_path.name in referenced_top_level:
                continue
            try:
                if await self.db.scalar(_references_under(f"{dir_path}/").limit(1)):
                    continue
                size_bytes = await asyncio.to_thread(_purge_orphan, dir_path, cutoff_seconds)
                if size_bytes is None:
                    continue
                result["dirs_deleted"] += 1
                result["bytes_freed"] += size_bytes
                logger.info(
                    "Purged orphan download dir %s (%.1f MB)",
                    dir_path, size_bytes / (1024 * 1024),
                )
            except OSError as exc:
                result["errors"].append(f"{dir_path}: {exc}")

        return result


    async def _collect_protected_lineage(
        self, media_item_guids: set[UUID], *, include_favorites: bool = True
    ) -> set[UUID]:
        """Bulk prefilter for monitored items and their favorited ancestors."""
        if not media_item_guids:
            return set()

        if self.db is None:
            raise RuntimeError("Cannot check protected items without a database session")

        # Bound the number of bind parameters even for large libraries.
        protected: set[UUID] = set()
        for batch in batched(media_item_guids, 5000, strict=False):
            protected.update(
                await protected_items(
                    self.db, set(batch), favorites=include_favorites
                )
            )
        return protected

    async def cleanup_expired_favorites(self) -> Mapping[str, int | str]:
        from streamarr.modules.storage.services.retention_cleanup import FavoriteCleanup

        if self.db is None:
            return {"error": "No database session available", "files_deleted": 0}
        return await FavoriteCleanup(self.db).run()

    async def run_full_cleanup(
        self,
        temp_path: str = str(HLS_ROOT),
        temp_max_age_hours: float = 2.0,
        temp_max_size_gb: float | None = None,
        download_max_age_days: int = 30,
        library_paths: list[str] | None = None,
    ) -> dict:
        """Run a complete storage cleanup across all areas.

        Args:
            temp_path: Transcoding temp directory
            temp_max_age_hours: Max age for temp files
            temp_max_size_gb: Max total size for temp directory
            download_max_age_days: Max age for completed download records
            library_paths: Library paths to check for orphaned/duplicate files

        Returns:
            Combined cleanup results
        """
        if library_paths is None:
            library_paths = [
                "/library/movies",
                "/library/shows",
            ]

        duplicates: dict[str, _Cleanup] = {}
        results = {
            "temp_cleanup": await self.cleanup_transcode_temp(
                temp_path=temp_path,
                max_age_hours=temp_max_age_hours,
                max_size_gb=temp_max_size_gb,
            ),
            "download_records": await self.cleanup_old_downloads(
                max_age_days=download_max_age_days,
            ),
            "orphaned_files": await self.cleanup_orphaned_media_files(),
            "expired_favorites": await self.cleanup_expired_favorites(),
            "duplicates": duplicates,
        }

        for lib_path in library_paths:
            name = Path(lib_path).name
            duplicates[name] = await self.cleanup_library_duplicates(
                library_path=lib_path,
            )

        # Add storage overview after cleanup
        results["storage_after"] = await self.get_storage_overview(
            temp_path=temp_path,
            library_paths=library_paths,
        )

        return results
