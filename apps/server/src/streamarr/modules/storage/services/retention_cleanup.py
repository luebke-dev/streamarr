"""Apply per-library favorite expiry as part of the existing storage maintenance job."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.cache.control import clear_rendered_layout_cache
from streamarr.modules.acquisition.models.media_watch import ArchivedFile
from streamarr.modules.collections.services.favorite_scope import (
    lock_lineage,
    protected_items,
)
from streamarr.modules.devices.models.device import Device
from streamarr.modules.downloads.queries import has_active_download
from streamarr.modules.gaming.services.coordinator import reserved_media_ids
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.schemas.library import FavoriteCleanupPolicy
from streamarr.modules.libraries.services.library_paths import library_root_paths
from streamarr.modules.libraries.services.library_scanner import (
    LibraryScanner,
    claim_library_scan,
)
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import MediaFile, MediaItem
from streamarr.modules.media.services.probing import metadata_snapshot
from streamarr.modules.storage.models import FileRetention
from streamarr.modules.storage.services.favorite_retention import read_policy
from streamarr.modules.storage.services.recovery_check import (
    VerifiedLink,
    verify_recovery,
)
from streamarr.modules.storage.services.retention_files import (
    eligible_path,
    inspect_source,
    matches_registration,
    remove_source,
)
from streamarr.modules.transcoding.services.transcoding_session import (
    get_transcoding_session_service,
)

logger = logging.getLogger(__name__)
_BATCH = 64
_RETRY = timedelta(hours=1)


@dataclass
class Candidate:
    marks: dict[UUID, FileRetention]
    files: list[MediaFile]
    library: Library
    policy: FavoriteCleanupPolicy

    @property
    def items(self) -> set[UUID]:
        return {file.media_item_guid for file in self.files}


def _reference_matches(
    mark: FileRetention, file: MediaFile, policy: FavoriteCleanupPolicy, now: datetime
) -> bool:
    saved = mark.metadata_snapshot
    return (
        mark.marked_at.replace(tzinfo=UTC) <= now - timedelta(days=policy.days)
        and mark.media_item_guid == file.media_item_guid
        and (policy.include_manual or file.source_release_guid is not None)
        and saved.get("library_guid")
        == (str(file.library_guid) if file.library_guid else None)
        and saved.get("source_release_guid")
        == (str(file.source_release_guid) if file.source_release_guid else None)
        and matches_registration(file, mark.identity)
    )


async def media_in_use(db: AsyncSession, items: set[UUID], path: str) -> bool:
    recent = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=5)
    active = await db.scalar(
        select(Device.guid)
        .where(
            Device.is_active.is_(True),
            Device.current_media_guid.in_(items),
            or_(
                Device.is_playing.is_(True),
                Device.playback_updated_at.is_(None),
                Device.playback_updated_at >= recent,
            ),
        )
        .limit(1)
    )
    if active:
        return True
    for item in items:
        if await has_active_download(db, item, include_importing=True):
            return True
    ids = {str(item) for item in items}
    sessions = await get_transcoding_session_service().get_all_sessions(
        active_only=True
    )
    if any(s.input_path == path or str(s.content_id) in ids for s in sessions):
        return True
    return bool(ids.intersection(await reserved_media_ids()))


class FavoriteCleanup:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _due_paths(self, now: datetime) -> list[str]:
        pending = FileRetention.removed_at.is_(None)
        libraries = await self.db.execute(
            select(Library.guid, Library.type).where(
                Library.enabled.is_(True),
                Library.guid.in_(select(FileRetention.library_guid).where(pending)),
            )
        )
        conditions = []
        for guid, category in libraries:
            policy = await read_policy(self.db, category)
            if policy.days:
                conditions.append(
                    (FileRetention.library_guid == guid)
                    & (FileRetention.marked_at <= now - timedelta(days=policy.days))
                )
        if not conditions:
            return []
        checked = func.max(FileRetention.checked_at)
        return list(
            await self.db.scalars(
                select(FileRetention.file_path)
                .where(pending, or_(*conditions))
                .group_by(FileRetention.file_path)
                .having(or_(checked.is_(None), checked <= now - _RETRY))
                .order_by(
                    checked.asc().nulls_first(),
                    func.min(FileRetention.marked_at),
                    FileRetention.file_path,
                )
                .limit(_BATCH)
            )
        )

    async def _candidate(
        self, path: str, now: datetime, *, lock_for: UUID | None = None
    ) -> Candidate | None:
        # Match the order of the library configuration writer. It can cancel
        # marks synchronously while a release lookup is in flight.
        if lock_for is None:
            library_guid = await self.db.scalar(
                select(FileRetention.library_guid)
                .where(
                    FileRetention.file_path == path, FileRetention.removed_at.is_(None)
                )
                .limit(1)
            )
        else:
            library_guid = lock_for
        if not library_guid:
            return None
        library = await self.db.get(
            Library,
            library_guid,
            with_for_update=lock_for is not None,
            populate_existing=True,
        )
        if not library or not library.enabled:
            return None
        category = library.type.upper()
        policy = await read_policy(self.db, category, lock=lock_for is not None)
        if not policy.days:
            return None
        files_query = (
            select(MediaFile, MediaItem.media_type)
            .join(MediaItem, MediaItem.guid == MediaFile.media_item_guid)
            .where(MediaFile.file_path == path)
        )
        marks_query = select(FileRetention).where(
            FileRetention.file_path == path, FileRetention.removed_at.is_(None)
        )
        if lock_for is not None:
            files_query = files_query.with_for_update(of=MediaFile)
            marks_query = marks_query.with_for_update()
        rows = (
            await self.db.execute(files_query.execution_options(populate_existing=True))
        ).all()
        marks = {
            m.file_guid: m
            for m in await self.db.scalars(
                marks_query.execution_options(populate_existing=True)
            )
        }
        # One physical path can represent multiple episodes. All references must
        # independently qualify, even a new reference added during the grace period.
        if not marks or set(marks) != {file.guid for file, _ in rows}:
            return None
        # A restore point depends on the active file until its grace period ends.
        if any(file.optimization for file, _ in rows) and await self.db.scalar(
            select(ArchivedFile.guid)
            .where(
                ArchivedFile.original == path, ArchivedFile.optimization.is_not(None)
            )
            .limit(1)
        ):
            return None
        if any(m.library_guid != library_guid for m in marks.values()):
            return None
        roots = await library_root_paths(library)
        for file, media_type in rows:
            if (
                category_for(media_type) != category
                or not eligible_path(file, category, roots)
                or not _reference_matches(marks[file.guid], file, policy, now)
            ):
                return None
        identity = await asyncio.to_thread(inspect_source, Path(path))
        if not identity or any(m.identity != identity for m in marks.values()):
            return None
        return Candidate(marks, [file for file, _ in rows], library, policy)

    async def _verify(self, group: Candidate) -> dict[UUID, VerifiedLink] | None:
        evidence = {}
        if group.policy.require_release:
            for file in group.files:
                proof = await verify_recovery(self.db, file)
                if not proof:
                    return None
                evidence[file.guid] = proof
        return evidence

    async def _remove(
        self,
        path: str,
        now: datetime,
        snapshot: Candidate,
        proofs: dict[UUID, VerifiedLink],
    ) -> int:
        lineage = await lock_lineage(self.db, snapshot.items)
        await claim_library_scan(self.db, snapshot.library.guid)
        current = await self._candidate(path, now, lock_for=snapshot.library.guid)
        if (
            not current
            or set(snapshot.marks) != set(current.marks)
            or current.items != snapshot.items
        ):
            return 0
        if await protected_items(self.db, current.items):
            return 0
        if current.policy.require_release:
            for file in current.files:
                proof = proofs.get(file.guid)
                if (
                    not proof
                    or proof.release_id != file.source_release_guid
                    or not await proof.still_allowed(self.db)
                ):
                    return 0
        if await media_in_use(self.db, lineage, path):
            return 0

        scanner = LibraryScanner(self.db)
        for file in current.files:
            mark = current.marks[file.guid]
            mark.metadata_snapshot = metadata_snapshot(file)
            mark.removed_at = datetime.now(UTC)
            await scanner.forget_file(file)
        await self.db.flush()
        identity = next(iter(current.marks.values())).identity
        await asyncio.to_thread(remove_source, Path(path), identity)
        await self.db.commit()
        return identity["file_size"]

    async def _process(self, path: str, now: datetime) -> int:
        claim = await self.db.execute(
            update(FileRetention)
            .where(
                FileRetention.file_path == path,
                FileRetention.removed_at.is_(None),
                or_(
                    FileRetention.checked_at.is_(None),
                    FileRetention.checked_at <= now - _RETRY,
                ),
            )
            .values(checked_at=now)
            .execution_options(synchronize_session=False)
        )
        await self.db.commit()
        if not claim.rowcount:
            return 0
        snapshot = await self._candidate(path, now)
        if not snapshot or await protected_items(self.db, snapshot.items):
            return 0
        # A probe may have completed during the grace period. Persist that
        # analysis even if the worker vanishes between unlink and commit.
        for file in snapshot.files:
            snapshot.marks[file.guid].metadata_snapshot = metadata_snapshot(file)
        await self.db.commit()
        # Release search must not hold any media or settings locks.
        async with asyncio.timeout(30):
            proofs = await self._verify(snapshot)
        if proofs is None:
            return 0
        return await self._remove(path, now, snapshot, proofs)

    async def run(self) -> dict[str, int]:
        now = datetime.now(UTC)
        results = {"checked": 0, "files_deleted": 0, "bytes_freed": 0, "deferred": 0}
        for path in await self._due_paths(now):
            results["checked"] += 1
            size = 0
            try:
                size = await self._process(path, now)
            except Exception as exc:
                # The provider may include credentials in a URL. Never log response bodies.
                logger.warning("Favorite cleanup deferred (%s)", type(exc).__name__)
            if size:
                results["files_deleted"] += 1
                results["bytes_freed"] += size
            else:
                await self.db.rollback()
                results["deferred"] += 1
        if results["files_deleted"]:
            await clear_rendered_layout_cache("favorite_file_removed")
        return results
