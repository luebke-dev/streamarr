"""Reconcile files discovered by library plugins with the media database.

The scanner deliberately keeps discovery (plugins) separate from persistence.
This mirrors Jellyfin's library refresh shape while preserving Streamarr's
plugin architecture: plugins describe files, this service assigns them to
existing media items or creates the smallest required hierarchy.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Any

from sqlalchemy import and_, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.modules.acquisition.services.events import record_file
from streamarr.modules.artwork.services.artwork_storage import store_local_artwork
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.services.music_collection import (
    MusicCollection,
    inspect_track,
)
from streamarr.modules.media.models.media import (
    INDEXED_MEDIA_TYPES,
    AvailabilityStatus,
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaType,
    media_platform_table,
)
from streamarr.modules.media.services.probing import MediaFileService
from streamarr.modules.media.services.title_identity import (
    match_catalog_title,
    split_title_year,
)
from streamarr.modules.metadata.providers.local import (
    clean_provider_ids,
    provider_ids_from_name,
    read_local_metadata,
)
from streamarr.shared.extra_data import load_extra_data


@dataclass(slots=True)
class LibraryReconcileResult:
    discovered: int = 0
    added: int = 0
    updated: int = 0
    removed: int = 0
    skipped: int = 0
    probe_file_guids: list[str] = field(default_factory=list)
    media_item_guids: list[str] = field(default_factory=list)
    search_item_guids: set[str] = field(default_factory=set)

    def request_index(self, item: MediaItem) -> None:
        if item.media_type in INDEXED_MEDIA_TYPES:
            self.search_item_guids.add(str(item.guid))


class LibraryScanIncompleteError(RuntimeError):
    """Discovery did not produce a trustworthy complete snapshot."""


class LibraryScanBusy(LibraryScanIncompleteError):
    """Another scan owns the library snapshot until commit or rollback."""


async def claim_library_scan(db: AsyncSession, library_guid: uuid.UUID) -> None:
    """API, watcher and scheduled scans share the transaction that updates the library."""
    if db.get_bind().dialect.name == "postgresql":
        acquired = await db.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:resource, 0))"),
            {"resource": f"streamarr.library_scan:{library_guid}"},
        )
        if not acquired:
            raise LibraryScanBusy("A scan for this library is already running")


def file_identity_key(device: int, inode: int, size: int, modified_ns: int) -> str:
    return f"fs:{device}:{inode}" if inode else f"meta:{size}:{modified_ns}"


def _key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _file_rows(entry: dict[str, Any]) -> list[dict[str, Any]]:
    if entry.get("files"):
        return [dict(file) for file in entry["files"] if file.get("path")]
    path = entry.get("path") or entry.get("file_path")
    return [{**entry, "path": path}] if path and Path(str(path)).suffix else []


def _file_format(info: dict[str, Any]) -> str | None:
    """Plugins report suffixes such as .mkv. MediaFile stores mkv."""
    value = info.get("format") or info.get("ext") or info.get("extension")
    return str(value).lstrip(".") if value else None


def _is_ignored(root: Path, path: Path) -> bool:
    """Apply one central ignore policy to every library plugin result."""
    relative = path.relative_to(root)
    ignored_names = {"@eadir", "sample", "samples", "extras", "trailers"}
    if any(
        part.casefold() in ignored_names or part.startswith(".")
        for part in relative.parts
    ):
        return True
    if "sample" in path.stem.casefold() and path.stat().st_size < 100 * 1024 * 1024:
        return True
    parent = path.parent
    while parent == root or root in parent.parents:
        if (parent / ".ignore").exists():
            return True
        if parent == root:
            break
        parent = parent.parent
    return False


async def lock_game_files(db: AsyncSession) -> None:
    """Serialize scanner and ROM-import writes across workers until commit."""
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('streamarr.game_files'))"))


class LibraryScanner:
    """Idempotently assign discovered files to Streamarr media items."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def reconcile(
        self,
        library: Library,
        discovered: list[dict[str, Any]],
        *,
        root_path: str | Path | None = None,
        scan_id: uuid.UUID | None = None,
        discovery_started_at: datetime | None = None,
    ) -> LibraryReconcileResult:
        result = LibraryReconcileResult()
        discovery_started_at = discovery_started_at or datetime.now(UTC)
        scan_id = scan_id or uuid.uuid4()
        root, safe_entries = await asyncio.to_thread(
            self._discover, Path(root_path or library.path), discovered, result
        )
        if library.type.upper() == "GAMES":
            await lock_game_files(self.db)
        existing_files = await self._existing_files(library, root)
        current_paths = {str(path) for _, _, path in safe_entries}
        resolved_paths = await asyncio.to_thread(
            self._check_discovery, root, [row.file_path for row in existing_files], bool(safe_entries)
        )
        by_path = {}
        for path, existing in zip(map(str, resolved_paths), existing_files, strict=True):
            # Prefer an existing claim to an unassigned import of the same file.
            if path not in by_path or existing.library_guid == library.guid:
                by_path[path] = existing
        omitted = {
            row.guid: row.file_path
            for row, resolved in zip(existing_files, resolved_paths, strict=True)
            if row.file_path not in current_paths and str(resolved) not in current_paths
        }
        missing = await self._missing_files(root, omitted, discovery_started_at)
        by_identity = self._rename_candidates(existing_files, missing)
        music = library.type.upper() == "MUSIC"
        if music:
            self.music = MusicCollection(self.db)
            track_files = Counter(row.media_item_guid for row in existing_files)

        async for entry, file, resolved, row, item in self._match_files(
            safe_entries, by_path, by_identity, result
        ):
            if music:
                entry = await inspect_track(entry, file, resolved, row)
                entry["shared"] = bool(row and track_files[row.media_item_guid] > 1)
            if row is None:
                await self._register_file(library, root, scan_id, result, entry, file, resolved)
            else:
                await self._refresh_file(library, root, scan_id, result, entry, file, resolved, row, item)
        if music:
            await self.music.media.set_catalog_genres(self.music.genres)
        # A rename consumes the old path. An import can also finish while a
        # large scan is processing the other entries.
        remaining = {guid: row.file_path for guid, row in missing.items() if row.file_path == omitted[guid]}
        if remaining:
            for guid in await asyncio.to_thread(self._absent_paths, root, remaining):
                row = missing[guid]
                record_file(self.db, row.media_item_guid, "missing", row.file_path)
                await self.forget_file(row, result)
                result.removed += 1

        # The API/worker orchestration owns the transaction and commits the
        # reconciliation together with its ActivityLog entry.
        await self.db.flush()
        return result

    async def _match_files(self, entries, by_path, by_identity, result):
        # Keep parent chains in the identity map only for this batch. File rows
        # can outnumber titles by orders of magnitude in a long-lived library.
        processed = set()
        for batch in batched(entries, 128, strict=False):
            matches = []
            for entry, file, resolved in batch:
                # A double episode may deliberately point at one physical file.
                key = (resolved, entry.get("season"), entry.get("episode"))
                if key in processed:
                    result.skipped += 1
                    continue
                processed.add(key)
                row = by_path.get(str(resolved))
                if row is None:
                    row = by_identity.pop(file["identity_key"], None)
                matches.append((entry, file, resolved, row))
            ids = {row.media_item_guid for *_, row in matches if row is not None}
            items = {}
            if ids:
                rows = await self.db.scalars(
                    select(MediaItem).where(MediaItem.guid.in_(ids)).options(
                        selectinload(MediaItem.parent).selectinload(MediaItem.parent)
                    )
                )
                items = {item.guid: item for item in rows}
            for entry, file, resolved, row in matches:
                yield entry, file, resolved, row, items.get(row.media_item_guid) if row else None

    @staticmethod
    def _discover(root, discovered, result):
        root = root.resolve(strict=False)
        # A temporarily unavailable mount must never look like an empty
        # library and cause every file association to be removed.
        if not root.is_dir():
            raise LibraryScanIncompleteError(f"Library path is unavailable: {root}")
        entries = [(entry, file) for entry in discovered for file in _file_rows(entry)]
        result.discovered = len(entries)
        safe_entries = []
        for entry, file in entries:
            resolved = Path(str(file["path"])).resolve(strict=False)
            if resolved != root and root not in resolved.parents:
                result.skipped += 1
                continue
            try:
                if _is_ignored(root, resolved):
                    result.skipped += 1
                    continue
                stat = resolved.stat()
            except OSError:
                result.skipped += 1
                continue
            identity_key = file_identity_key(stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
            normalized_file = {
                **file,
                "size": file.get("size") or file.get("file_size") or stat.st_size,
                "filesystem_device": stat.st_dev,
                "filesystem_inode": stat.st_ino,
                "modified_ns": stat.st_mtime_ns,
                "identity_key": identity_key,
            }
            safe_entries.append((entry, normalized_file, resolved))
        return root, safe_entries

    async def _existing_files(self, library, root):
        under_root = or_(
            MediaFile.file_path == str(root),
            MediaFile.file_path.startswith(f"{root}/", autoescape=True),
        )
        query = select(MediaFile).where(or_(
            and_(
                MediaFile.library_guid == library.guid,
                or_(MediaFile.library_root == str(root),
                    and_(MediaFile.library_root.is_(None), under_root)),
            ),
            and_(MediaFile.library_guid.is_(None), under_root),
        ))
        return list((await self.db.execute(query)).scalars())

    @staticmethod
    def _rename_candidates(existing_files, missing):
        # A hard link with a still-visible name is not a rename.
        by_identity: dict[str, MediaFile] = {}
        duplicate_identities: set[str] = set()
        for existing in existing_files:
            if not existing.identity_key:
                continue
            if existing.identity_key in by_identity:
                duplicate_identities.add(existing.identity_key)
            else:
                by_identity[existing.identity_key] = existing
        for duplicate in duplicate_identities:
            by_identity.pop(duplicate, None)
        return {key: row for key, row in by_identity.items() if row.guid in missing}

    @staticmethod
    def _absent_paths(root: Path, paths: dict[uuid.UUID, str]) -> list[uuid.UUID]:
        """Only a confirmed missing path under an available root can be retired."""
        absent = []
        for guid, name in paths.items():
            try:
                path = Path(name).resolve(strict=False)
                if root in path.parents:
                    path.stat()
            except FileNotFoundError:
                absent.append(guid)
            except OSError:
                # Permission failures and transient network I/O are inconclusive.
                continue
        if absent and not root.is_dir():
            raise LibraryScanIncompleteError(f"Library path is unavailable: {root}")
        return absent

    async def _missing_files(self, root, omitted, discovery_started_at):
        # Discovery can run for minutes. An omitted file might have been imported
        # after its directory was listed. Avoid locking the entire library.
        if not omitted:
            return {}
        missing = {}
        absent = await asyncio.to_thread(self._absent_paths, root, omitted)
        for batch in batched(sorted(absent), 256, strict=False):
            query = (
                select(MediaFile)
                .where(MediaFile.guid.in_(batch), MediaFile.updated_at < discovery_started_at)
                .order_by(MediaFile.guid)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            for row in await self.db.scalars(query):
                if row.file_path == omitted[row.guid]:
                    missing[row.guid] = row
        return missing

    @staticmethod
    def _check_discovery(root, paths, has_entries):
        if paths and not has_entries:
            extensions = {Path(path).suffix.casefold() for path in paths}
            if any(p.is_file() and p.suffix.casefold() in extensions for p in root.rglob("*")):
                raise LibraryScanIncompleteError(
                    f"Library scan returned no files for non-empty path: {root}"
                )
        return [Path(path).resolve(strict=False) for path in paths]

    async def _refresh_file(self, library, root, scan_id, result, entry, file, resolved, row, item):
        renamed = row.file_path != str(resolved)
        if renamed:
            row.file_path = str(resolved)
            row.file_name = file.get("name") or file.get("filename") or file.get("file_name") or resolved.name
        row.library_guid = library.guid
        row.library_root = str(root)
        row.last_seen_scan_id = scan_id
        changed = self._update_file(row, file) or renamed
        if item:
            info = await asyncio.to_thread(self._enrich_local, entry, resolved, library.type, root)
            if library.type.upper() == "MUSIC" and item.media_type == MediaType.SONGS:
                old_parent = item.parent_guid
                before = item.title, item.sequence_number, load_extra_data(item)
                if file.get("probe"):
                    MediaFileService.apply_probe_data(row, file["probe"])
                identity_locks = {"title", "sequence_number", "artist", "album", "album_artist"}
                if identity_locks.intersection(before[2].get("locked_fields") or ()):
                    # Preserve the match while still updating unrelated tags.
                    self.music.merge_tags(item, info)
                    changed |= before[2] != load_extra_data(item)
                else:
                    track = await self._resolve_music(info, resolved, item, changed=bool(file.get("probe")))
                    if track.guid != item.guid:
                        row.media_item_guid = track.guid
                        await self.db.flush()
                        await self._mark_missing_if_empty(item)
                        item = track
                        changed = True
                    elif old_parent != item.parent_guid:
                        await self.db.flush()
                        await self._refresh_parent_availability(old_parent)
                        changed = True
                    changed |= before != (item.title, item.sequence_number, load_extra_data(item))
            local_changed = await self._apply_local_metadata(item, info)
            await self._mark_available(item, result, changed=changed or local_changed)
        result.updated += int(changed)
        if not row.probe_data or (changed and library.type.upper() != "MUSIC"):
            result.probe_file_guids.append(str(row.guid))

    async def _register_file(self, library, root, scan_id, result, entry, file, resolved):
        path = str(resolved)
        item = await self._resolve_item(library.type, entry, resolved, root=root)

        # One row per library, media item and path. `by_path` only holds rows this library already
        # claims, so a file that appeared while an import was still moving it
        # in - or a row that another code path created for the same bytes -
        # could otherwise be registered a second time.
        clash = (
            await self.db.execute(
                select(MediaFile)
                .where(MediaFile.file_path == path)
                .where(MediaFile.media_item_guid == item.guid)
            )
        ).scalars().first()
        if clash is not None:
            if file.get("probe"):
                MediaFileService.apply_probe_data(clash, file["probe"])
            clash.library_guid = library.guid
            clash.library_root = str(root)
            clash.last_seen_scan_id = scan_id
            clash.filesystem_device = file.get("filesystem_device")
            clash.filesystem_inode = file.get("filesystem_inode")
            clash.modified_ns = file.get("modified_ns")
            clash.identity_key = file.get("identity_key")
            if file.get("size"):
                clash.file_size = file.get("size")
            await self.db.flush()
            await self._mark_available(item, result)
            result.updated += 1
            if not clash.probe_data:
                result.probe_file_guids.append(str(clash.guid))
            return

        row = MediaFile(
            media_item_guid=item.guid,
            library_guid=library.guid,
            library_root=str(root),
            filesystem_device=file.get("filesystem_device"),
            filesystem_inode=file.get("filesystem_inode"),
            modified_ns=file.get("modified_ns"),
            identity_key=file.get("identity_key"),
            last_seen_scan_id=scan_id,
            file_path=path,
            file_name=file.get("name")
            or file.get("filename")
            or file.get("file_name")
            or Path(path).name,
            file_size=file.get("size") or file.get("file_size"),
            quality=file.get("quality") or entry.get("quality"),
            format=_file_format(file) or resolved.suffix.lstrip("."),
            imported_at=datetime.now(UTC),
        )
        if file.get("probe"):
            MediaFileService.apply_probe_data(row, file["probe"])
        self.db.add(row)
        record_file(self.db, item.guid, "scan", path)
        await self.db.flush()
        await self._mark_available(item, result)
        result.added += 1
        if not row.probe_data:
            result.probe_file_guids.append(str(row.guid))

    async def forget_file(self, row: MediaFile, result: LibraryReconcileResult | None = None) -> None:
        """Retire a source and refresh ancestors without removing any media item."""
        item = await self.db.get(MediaItem, row.media_item_guid)
        await self.db.delete(row)
        await self.db.flush()
        await self._mark_missing_if_empty(item, result)

    async def _mark_missing_if_empty(self, item, result: LibraryReconcileResult | None = None):
        if item and not await self._has_files(item.guid):
            item.availability_status = AvailabilityStatus.UNKNOWN
            if result is not None:
                result.request_index(item)
            await self._refresh_parent_availability(item.parent_guid, result)

    @staticmethod
    def _update_file(row: MediaFile, info: dict[str, Any]) -> bool:
        values = {
            "file_name": info.get("name")
            or info.get("filename")
            or info.get("file_name"),
            "file_size": info.get("size") or info.get("file_size"),
            "quality": info.get("quality"),
            "format": _file_format(info),
            "filesystem_device": info.get("filesystem_device"),
            "filesystem_inode": info.get("filesystem_inode"),
            "modified_ns": info.get("modified_ns"),
            "identity_key": info.get("identity_key"),
        }
        changed = False
        for attribute, value in values.items():
            if value is not None and getattr(row, attribute) != value:
                setattr(row, attribute, value)
                changed = True
        return changed

    async def _has_files(self, item_guid) -> bool:
        return (
            await self.db.execute(
                select(MediaFile.guid)
                .where(MediaFile.media_item_guid == item_guid)
                .limit(1)
            )
        ).scalar_one_or_none() is not None

    async def _mark_available(
        self, item: MediaItem, result: LibraryReconcileResult, *, changed: bool = True
    ) -> None:
        if changed:
            result.media_item_guids.append(str(item.guid))
        current: MediaItem | None = item
        while current:
            # Keep metadata work on the item and collect each ancestor once per scan.
            if changed or current.availability_status != AvailabilityStatus.AVAILABLE:
                result.request_index(current)
            current.availability_status = AvailabilityStatus.AVAILABLE
            current = (
                await self.db.get(MediaItem, current.parent_guid)
                if current.parent_guid
                else None
            )

    async def _refresh_parent_availability(
        self, parent_guid, result: LibraryReconcileResult | None = None
    ) -> None:
        while parent_guid:
            parent = await self.db.get(MediaItem, parent_guid)
            if not parent:
                return
            has_available_child = (
                await self.db.execute(
                    select(MediaItem.guid)
                    .where(
                        MediaItem.parent_guid == parent.guid,
                        MediaItem.availability_status == AvailabilityStatus.AVAILABLE,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none() is not None
            status = (
                AvailabilityStatus.AVAILABLE
                if await self._has_files(parent.guid) or has_available_child
                else AvailabilityStatus.UNKNOWN
            )
            if result is not None and status != parent.availability_status:
                result.request_index(parent)
            parent.availability_status = status
            parent_guid = parent.parent_guid

    async def _find_item(
        self,
        media_type: MediaType,
        title: str,
        parent_guid=None,
        sequence=None,
        release_year=None,
    ) -> MediaItem | None:
        query = select(MediaItem).where(MediaItem.media_type == media_type)
        if parent_guid is None:
            query = query.where(MediaItem.parent_guid.is_(None))
        else:
            query = query.where(MediaItem.parent_guid == parent_guid)
        if sequence is not None:
            query = query.where(MediaItem.sequence_number == sequence)
        candidates = (await self.db.execute(query)).scalars().all()
        if sequence is not None:
            return candidates[0] if candidates else None
        if release_year is not None:
            candidates = [
                item
                for item in candidates
                if item.release_date and item.release_date.year == release_year
            ]
        return next(
            (item for item in candidates if _key(item.title) == _key(title)), None
        )

    async def _get_or_create(
        self, media_type, title, parent=None, sequence=None, **kwargs
    ):
        release_date = kwargs.get("release_date")
        item = await self._find_item(
            media_type,
            title,
            parent,
            sequence,
            release_date.year if release_date else None,
        )
        if item:
            return item
        item = MediaItem(
            media_type=media_type,
            title=title,
            parent_guid=parent,
            sequence_number=sequence,
            availability_status=AvailabilityStatus.UNKNOWN,
            **kwargs,
        )
        self.db.add(item)
        await self.db.flush()
        return item

    async def _apply_local_metadata(
        self, item: MediaItem, info: dict[str, Any]
    ) -> bool:
        local = info.get("_local_metadata")
        if not isinstance(local, dict):
            return False
        before = (
            item.title,
            item.original_title,
            item.description,
            item.tagline,
            item.content_rating,
            item.release_date,
            item.poster_path,
            item.backdrop_path,
            dict(load_extra_data(item)),
        )
        values = local.get("values") or {}
        extra = dict(load_extra_data(item))
        locked_fields = set(extra.get("locked_fields") or [])
        # A first NFO import can set its own locks. Later scans respect admin edits.
        existing_locks = locked_fields.copy()
        locked_fields.update(local.get("locked_fields") or [])
        provenance = dict(extra.get("metadata_provenance") or {})
        field_map = {
            "title": "title",
            "original_title": "original_title",
            "description": "description",
            "tagline": "tagline",
            "content_rating": "content_rating",
        }
        for source_name, attribute in field_map.items():
            value = values.get(source_name)
            if value and attribute not in existing_locks:
                setattr(item, attribute, value)
                provenance[attribute] = "local"
        if values.get("year") and not item.release_date and "release_date" not in existing_locks:
            try:
                item.release_date = datetime(int(values["year"]), 1, 1, tzinfo=UTC)
                provenance["release_date"] = "local"
            except (TypeError, ValueError):
                pass
        if values.get("release_date") and "release_date" not in existing_locks:
            try:
                parsed = datetime.fromisoformat(str(values["release_date"]).replace("Z", "+00:00"))
                item.release_date = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
                provenance["release_date"] = "local"
            except ValueError:
                pass

        ids_added = await self._attach_provider_ids(item, local.get("external_ids") or {})

        for image_type, attribute in (("poster", "poster_path"), ("backdrop", "backdrop_path")):
            source = local.get(f"{image_type}_path")
            if source and attribute not in existing_locks:
                stored = await asyncio.to_thread(store_local_artwork, item.guid, image_type, Path(source))
                if stored:
                    setattr(item, attribute, stored)
                    provenance[attribute] = "local"
        extra["locked_fields"] = sorted(locked_fields)
        extra["metadata_provenance"] = provenance
        if local.get("source_path"):
            extra["local_metadata_path"] = local["source_path"]
        item.extra_data = extra
        after = (
            item.title,
            item.original_title,
            item.description,
            item.tagline,
            item.content_rating,
            item.release_date,
            item.poster_path,
            item.backdrop_path,
            dict(item.extra_data or {}),
        )
        return ids_added or before != after

    @staticmethod
    def _enrich_local(
        info: dict[str, Any], path: Path, library_type: str, root: Path
    ) -> dict[str, Any]:
        local = read_local_metadata(path, library_type, root=root)
        return {
            **info,
            **local.values,
            "_local_metadata": {
                "values": local.values,
                "external_ids": local.external_ids,
                "locked_fields": sorted(local.locked_fields),
                "poster_path": str(local.poster_path) if local.poster_path else None,
                "backdrop_path": str(local.backdrop_path) if local.backdrop_path else None,
                "source_path": str(local.source_path) if local.source_path else None,
            },
        }

    async def _by_provider_ids(
        self, media_type: MediaType, ids: dict[str, str]
    ) -> MediaItem | None:
        return await match_catalog_title(self.db, media_type, ids)

    async def _attach_provider_ids(self, item: MediaItem, ids: dict[str, str]) -> bool:
        """Preserve existing assignments and skip IDs owned by other titles."""
        if not ids:
            return False
        existing = await self.db.execute(
            select(
                MediaExternalId.provider,
                MediaExternalId.external_id,
                MediaExternalId.media_item_guid,
            ).where(
                or_(
                    MediaExternalId.media_item_guid == item.guid,
                    and_(
                        MediaExternalId.external_id.in_(list(ids.values())),
                        or_(
                            MediaExternalId.provider != "tmdb",
                            MediaExternalId.media_type == item.media_type,
                        ),
                    ),
                )
            )
        )
        used = {
            key
            for key, value, owner in existing
            if owner == item.guid or ids.get(key) == value
        }
        missing = [
            MediaExternalId(media_item=item, provider=key, external_id=value)
            for key, value in ids.items()
            if key not in used
        ]
        if missing:
            self.db.add_all(missing)
            await self.db.flush()
        return bool(missing)

    async def _resolve_show(self, folder_name: str) -> MediaItem:
        ids = provider_ids_from_name(folder_name)
        folder = clean_provider_ids(folder_name)
        name, year = split_title_year(folder)
        show = await match_catalog_title(self.db, MediaType.SHOWS, ids, titles=(name,), year=year)
        if show is None and year and not ids:
            # A provider entry and an older folder entry can both match title/year.
            # Reuse only the exact, unlinked folder. Never infer a provider merge.
            folders = await self.db.scalars(
                select(MediaItem)
                .where(
                    MediaItem.media_type == MediaType.SHOWS,
                    MediaItem.parent_guid.is_(None),
                    MediaItem.title == folder,
                    MediaItem.release_date.is_(None),
                    ~MediaItem.external_ids.any(),
                )
                .limit(2)
            )
            if len(matches := folders.all()) == 1:
                show = matches[0]
        if show is None and not year:
            show = await self._get_or_create(MediaType.SHOWS, folder)
        if show is None:
            show = MediaItem(media_type=MediaType.SHOWS, title=folder,
                             availability_status=AvailabilityStatus.UNKNOWN)
            self.db.add(show)
            await self.db.flush()
        await self._attach_provider_ids(show, ids)
        return show

    async def _resolve_music(self, info, path, current=None, *, changed=False):
        song = await self.music.resolve(info, current=current, shared=info.get("shared", False))
        await self.music.apply_cover(
            song, path,
            source=info["_local_metadata"].pop("poster_path", None),
            index=info.get("_cover_stream"), changed=changed,
        )
        return song

    async def _resolve_item(
        self, library_type: str, info: dict[str, Any], path: Path, *, root: Path
    ):
        info = await asyncio.to_thread(self._enrich_local, info, path, library_type, root)
        kind = library_type.upper()
        if kind == "SHOWS":
            show_title = str(info.get("show_name") or path.parent.parent.name)
            season_no = int(info.get("season") or 0)
            episode_no = int(info.get("episode") or 0)
            show = await self._resolve_show(show_title)
            season = await self._get_or_create(
                MediaType.SEASONS, f"Season {season_no}", show.guid, season_no
            )
            title = str(info.get("title") or path.stem)
            item = await self._get_or_create(
                MediaType.EPISODES, title, season.guid, episode_no,
                extra_data={"metadata_provenance": {"title": "filename"}},
            )
            if info.get("episode_end"):
                extra = dict(item.extra_data or {})
                extra["episode_end"] = int(info["episode_end"])
                item.extra_data = extra
            await self._apply_local_metadata(item, info)
            return item

        if kind == "MUSIC":
            item = await self._resolve_music(info, path)
            await self._apply_local_metadata(item, info)
            return item

        type_name = str(info.get("media_type") or kind).upper()
        if kind == "BOOKS" and info.get("author"):
            author = await self._get_or_create(MediaType.AUTHORS, str(info["author"]))
            book = await self._get_or_create(
                MediaType.BOOKS, str(info.get("title") or path.stem), author.guid
            )
            await self._apply_local_metadata(book, info)
            return book
        try:
            media_type = MediaType[type_name]
        except KeyError:
            media_type = MediaType[kind]
        title = clean_provider_ids(str(info.get("title") or path.stem))
        kwargs: dict[str, Any] = {}
        if info.get("year"):
            kwargs["release_date"] = datetime(int(info["year"]), 1, 1, tzinfo=UTC)
        if kind == "GAMES":
            from streamarr.modules.gaming.services.game_platforms import (
                profile_for_platform,
            )

            kwargs["extra_data"] = {
                "coordinator": {
                    "profile": profile_for_platform(info.get("platform")) or "retro"
                },
                **({"platform": info["platform"]} if info.get("platform") else {}),
            }
        item = None
        if media_type == MediaType.MOVIES:
            item = await self._by_provider_ids(media_type, info["_local_metadata"]["external_ids"])
        if item is None:
            item = await self._get_or_create(media_type, title, **kwargs)
        await self._apply_local_metadata(item, info)
        if kind == "GAMES":
            # Persist the platform as a real Platform row too, not just an
            # extra_data hint: the platform picker, the "Platforms" section and
            # ``?platform_id=`` filters all read the association table, so a
            # hint-only game is invisible to every platform-driven surface.
            await self._attach_game_platform(item, info, path)
        return item

    async def _attach_game_platform(
        self, item: MediaItem, info: dict[str, Any], path: Path
    ) -> None:
        """Link a game to its canonical ``Platform`` row (idempotent)."""
        from streamarr.modules.gaming.models.platform import Platform
        from streamarr.modules.gaming.services.game_platforms import (
            normalize_platform,
            platform_from_path,
            platform_label,
        )

        slug = normalize_platform(info.get("platform")) or platform_from_path(str(path))
        if not slug:
            return

        name = platform_label(slug)
        platform = await self.db.scalar(select(Platform).where(Platform.name == name))
        if platform is None:
            platform = Platform(name=name)
            self.db.add(platform)
            await self.db.flush()

        already = await self.db.scalar(
            select(media_platform_table.c.platform_id).where(
                media_platform_table.c.media_item_guid == item.guid,
                media_platform_table.c.platform_id == platform.id,
            )
        )
        if already is None:
            await self.db.execute(
                media_platform_table.insert().values(
                    media_item_guid=item.guid, platform_id=platform.id
                )
            )
