"""Storage cleanup service for managing disk space.

Monitors disk usage for download and transcoding directories,
automatically deletes old files when thresholds are exceeded.
"""

import asyncio
import logging
import os
import shutil
import time
from pathlib import Path
from typing import NotRequired, TypedDict

from sqlalchemy import delete, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.storage import HLS_ROOT, HLS_SESSION_ID, hls_owner
from streamarr.modules.collections.models.list import List, ListItem
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.media.models.media import MediaFile, MediaItem
from streamarr.modules.playback.services import trickplay

logger = logging.getLogger(__name__)

def storage_paths() -> dict[str, Path]:
    paths = {
        "cache": Path(
            os.getenv("STREAMARR_ARTWORK_CACHE_DIR", "/cache/artwork")
        ).parent,
        "downloads": Path("/downloads"),
        "usenet_downloads": Path("/usenet-downloads"),
        "torrent_downloads": Path("/torrent-downloads"),
        "temp": HLS_ROOT,
        "library_games": Path("/library/games"),
        "library_audiobooks": Path("/library/audiobooks"),
        "library_movies": Path("/library/movies"),
        "library_shows": Path("/library/shows"),
        "library_music": Path("/library/music"),
        "library_books": Path("/library/books"),
    }
    return paths


def storage_alerts() -> list[dict]:
    """Fast statfs checks only. Ensure room for database recovery and extraction."""
    alerts: list[dict] = []
    for name, path in storage_paths().items():
        if name.startswith("library_"):
            continue
        try:
            usage = shutil.disk_usage(path)
        except FileNotFoundError:
            # Optional mounts are absent in lightweight installations.
            continue
        except OSError:
            alerts.append({"name": name, "level": "unavailable"})
            continue
        reserve = min(10 * 1024**3, usage.total // 20)
        if usage.free < reserve * 2:
            alerts.append({
                "name": name,
                "free": usage.free,
                "reserve": reserve,
                "level": "critical" if usage.free < reserve else "warning",
            })
    return alerts


async def download_blockers() -> list[dict]:
    return [a for a in await asyncio.to_thread(storage_alerts) if a["level"] != "warning"]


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


def _runner_writers(directory: Path) -> set[str]:
    """Take one snapshot per sweep, even with thousands of HLS segments."""
    return {
        path.stem.removeprefix(".runner-")
        for path in directory.glob(".runner-*")
        if path.suffix in (".lock", ".writer")
    }


def _runner_owns(directory: Path, owner: str) -> bool:
    # Check immediately before cleanup as a writer can start after a scan.
    for extension in ("lock", "writer"):
        try:
            (directory / f".runner-{owner}.{extension}").lstat()
        except FileNotFoundError:
            continue
        return True
    return False


def cleanup_session_temp_files(session_id: str, temp_path: str | None = None) -> dict:
    """Remove only this session's playlist and numbered segments."""
    result: dict = {"deleted": 0, "errors": 0}
    if not HLS_SESSION_ID.fullmatch(session_id):
        logger.warning("Rejecting cleanup for invalid session_id: %r", session_id)
        return result

    directory = Path(temp_path) if temp_path is not None else HLS_ROOT
    try:
        if _runner_owns(directory, session_id):
            return result
        files = [directory / f"{session_id}.m3u8"]
        files.extend(
            f
            for f in directory.glob(f"{session_id}_*.ts")
            if hls_owner(f) == session_id
        )
        for path in files:
            try:
                if _runner_owns(directory, session_id):
                    break
                if path.is_file() and not path.is_symlink():
                    path.unlink()
                    result["deleted"] += 1
            except FileNotFoundError:
                continue
            except OSError as exc:
                result["errors"] += 1
                result.setdefault("details", []).append(str(exc))
    except OSError as exc:
        result["errors"] += 1
        result.setdefault("details", []).append(str(exc))
    return result


def _unlink_media(path: Path, size: int | None, *, purge: bool) -> int | None:
    if not path.exists():
        return None
    freed = size or path.stat().st_size
    path.unlink()
    if purge:
        trickplay.purge(str(path))
    return freed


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
            writers = _runner_writers(temp_dir)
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
                if _runner_owns(temp_dir, entry["owner"]):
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
                    removed = await self.db.scalars(
                        delete(MediaFile)
                        .where(
                            MediaFile.library_root.is_(None),
                            MediaFile.library_guid.is_(None),
                            tuple_(MediaFile.guid, MediaFile.file_path).in_(missing),
                        )
                        .returning(MediaFile.media_item_guid)
                    )
                    ids = removed.all()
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
        """Find and remove duplicate media files per media item in a library.

        When multiple files exist for the same media item, keeps only the
        newest (or oldest if keep_newest=False) file.

        Args:
            library_path: Library path to check for duplicates
            keep_newest: If True, keeps the newest file; if False, keeps the oldest

        Returns:
            Cleanup result dict
        """
        if self.db is None:
            return {"error": "No database session available", "duplicates_removed": 0}

        result: _Cleanup = {
            "items_checked": 0,
            "duplicates_removed": 0,
            "bytes_freed": 0,
            "errors": [],
        }

        try:
            # Find media files in this library path
            files_result = await self.db.execute(
                select(MediaFile).where(MediaFile.file_path.like(f"{library_path}%"))
            )
            media_files = files_result.scalars().all()

            # Group by media_item_guid
            by_item: dict[str, list] = {}
            for mf in media_files:
                key = str(mf.media_item_guid)
                if key not in by_item:
                    by_item[key] = []
                by_item[key].append(mf)

            result["items_checked"] = len(by_item)

            # Never prune extra qualities of monitored/favorited items —
            # Subsystem 3's upgrade logic is the sole owner of removing
            # superseded qualities for those.
            protected_strs: set[str] = set()
            if media_files:
                protected = await self._collect_protected_lineage(
                    {mf.media_item_guid for mf in media_files}
                )
                protected_strs = {str(g) for g in protected}

            for _item_guid, files in by_item.items():
                if len(files) <= 1:
                    continue
                if _item_guid in protected_strs:
                    continue

                # Sort by file_size descending (keep largest = best quality)
                files.sort(
                    key=lambda f: f.file_size or 0,
                    reverse=keep_newest,
                )

                # Keep the first one, remove the rest
                keep = files[0]
                for dup in files[1:]:
                    try:
                        dup_path = Path(dup.file_path)
                        freed = await asyncio.to_thread(
                            _unlink_media, dup_path, dup.file_size, purge=False
                        )
                        if freed is not None:
                            result["bytes_freed"] += freed
                            logger.info(
                                "Deleted duplicate: %s (kept: %s)",
                                dup.file_path, keep.file_path,
                            )

                        await self.db.delete(dup)
                        result["duplicates_removed"] += 1
                    except Exception as e:
                        result["errors"].append(
                            f"Failed to remove duplicate {dup.file_path}: {e}"
                        )

            if result["duplicates_removed"] > 0:
                await self.db.commit()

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

        Files whose media_item (or any ancestor up to the root show) is in
        someone's favorites are skipped when ``favorites.permanent`` is on.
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

        result = await self.db.execute(
            select(MediaFile)
            .where(MediaFile.file_path.like(f"{mount_prefix}%"))
            .where(MediaFile.created_at < cutoff)
        )
        candidates = list(result.scalars().all())

        # Build the set of media_item guids that must survive: monitored
        # lineage (always) + favorited lineage (when favorites.permanent).
        protected: set = set()
        if candidates:
            protected = await self._collect_protected_lineage(
                {mf.media_item_guid for mf in candidates},
                include_favorites=bool(protect_favorites),
            )

        files_deleted = 0
        rows_deleted = 0
        skipped = 0
        errors: list[str] = []
        bytes_freed = 0

        for mf in candidates:
            if mf.media_item_guid in protected:
                skipped += 1
                continue

            path = Path(mf.file_path)
            try:
                size = await asyncio.to_thread(_unlink_media, path, mf.file_size, purge=True)
                if size is not None:
                    files_deleted += 1
                    bytes_freed += size
                await self.db.delete(mf)
                rows_deleted += 1
            except Exception as e:
                errors.append(f"{mf.file_path}: {e}")

        if rows_deleted:
            await self.db.commit()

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

        # Pull all media_file paths under this mount in one query, build a
        # set of "referenced top-level dir names" so we can decide locally
        # without N+1 lookups.
        rows = await self.db.execute(
            select(MediaFile.file_path).where(
                MediaFile.file_path.like(f"{mount_prefix}%")
            )
        )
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
        self, media_item_guids: set, *, include_favorites: bool = True
    ) -> set:
        """Guids that must survive cleanup because their lineage (self + up
        to 3 ancestors) is either favorited (when ``include_favorites``) OR
        monitored. ``monitored`` is the durable retention flag and is always
        protected; the favorites part mirrors the legacy
        ``favorites.permanent`` behaviour and is gated by the caller.
        """
        if not media_item_guids:
            return set()

        if self.db is None:
            raise RuntimeError("Cannot check protected items without a database session")

        from sqlalchemy import literal_column

        anchor = (
            select(
                MediaItem.guid.label("origin"),
                MediaItem.guid.label("node"),
                MediaItem.parent_guid,
                literal_column("0").label("depth"),
            )
            .where(MediaItem.guid.in_(media_item_guids))
            .cte(name="prot_lineage", recursive=True)
        )
        recursive = (
            select(
                anchor.c.origin,
                MediaItem.guid,
                MediaItem.parent_guid,
                (anchor.c.depth + 1),
            )
            .join(anchor, MediaItem.guid == anchor.c.parent_guid)
            .where(anchor.c.depth < 3)
        )
        cte = anchor.union_all(recursive)

        protected: set = set()

        # Monitored lineage — always protected.
        mon_match = (
            select(cte.c.origin)
            .join(MediaItem, MediaItem.guid == cte.c.node)
            .where(MediaItem.monitored.is_(True))
            .distinct()
        )
        protected.update(
            row[0] for row in (await self.db.execute(mon_match)).all()
        )

        # Favorited lineage — gated like the legacy behaviour.
        if include_favorites:
            fav_match = (
                select(cte.c.origin)
                .join(ListItem, ListItem.item_guid == cte.c.node)
                .join(List, List.guid == ListItem.list_guid)
                .where(List.list_type == "FAVORITES")
                .distinct()
            )
            protected.update(
                row[0] for row in (await self.db.execute(fav_match)).all()
            )

        return protected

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
