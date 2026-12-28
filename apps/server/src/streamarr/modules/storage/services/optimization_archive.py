"""Journal the swap and recovery of a verified favorite using the existing trash."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.cache.control import clear_rendered_layout_cache
from streamarr.modules.acquisition.models.media_watch import ArchivedFile
from streamarr.modules.acquisition.services.events import record
from streamarr.modules.acquisition.services.quality_profile import QualityProfileService
from streamarr.modules.collections.services.favorite_scope import (
    lock_lineage,
    protected_items,
)
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.schemas.library import FavoriteOptimizationPolicy
from streamarr.modules.libraries.services.library_paths import library_root_paths
from streamarr.modules.libraries.services.library_scanner import (
    claim_library_scan,
    file_identity_key,
)
from streamarr.modules.libraries.services.video_import import archived_metadata
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.media.services.probing import MediaFileService, metadata_snapshot
from streamarr.modules.storage.services import optimization_files as files
from streamarr.modules.storage.services.favorite_retention import read_optimization
from streamarr.modules.storage.services.retention_cleanup import media_in_use
from streamarr.modules.storage.services.retention_files import (
    eligible_path,
    inspect_source,
    matches_registration,
    remove_source,
)


class Unavailable(ValueError):
    """The file is no longer safe to change. Leave the recovery copy alone."""


async def _library(
    db: AsyncSession, info: dict
) -> tuple[Library, FavoriteOptimizationPolicy]:
    library_id = UUID(info["library_guid"])
    await claim_library_scan(db, library_id)
    library = await db.get(
        Library, library_id, with_for_update=True, populate_existing=True
    )
    category = info["category"]
    if not library or not library.enabled or library.type.upper() != category:
        raise Unavailable("Library unavailable")
    policy = await read_optimization(db, category, lock=True)
    return library, policy


async def lock_source(
    db: AsyncSession, item_id: UUID, path: str, info: dict
) -> tuple[MediaFile, FavoriteOptimizationPolicy]:
    """Take locks in the same order as cleanup. One path must represent one item."""
    lineage = await lock_lineage(db, {item_id})
    library, policy = await _library(db, info)
    library_id = library.guid
    category = info["category"]
    rows = (
        await db.execute(
            select(MediaFile, MediaItem.media_type)
            .join(MediaItem, MediaItem.guid == MediaFile.media_item_guid)
            .where(MediaFile.file_path == path)
            .execution_options(populate_existing=True)
            .with_for_update(of=MediaFile)
        )
    ).all()
    if len(rows) != 1:
        raise Unavailable("Source missing or shared")
    file, media_type = rows[0]
    roots = await library_root_paths(library)
    if (
        str(file.guid) != info["file_guid"]
        or file.media_item_guid != item_id
        or file.library_guid not in (None, library_id)
        or category_for(media_type) != category
        or not eligible_path(file, category, roots)
        or not any(root != "/" and Path(path).is_relative_to(root) for root in roots)
    ):
        raise Unavailable("Source no longer belongs to this library")
    if await media_in_use(db, lineage, path):
        raise Unavailable("File is in use")
    return file, policy


async def wanted(
    db: AsyncSession, file: MediaFile, policy: FavoriteOptimizationPolicy, info: dict
) -> bool:
    return bool(
        policy.enabled
        and policy.model_dump(mode="json") == info["policy"]
        and await protected_items(db, {file.media_item_guid}, monitored=False)
    )


def _update_identity(file: MediaFile, identity: files.Identity) -> None:
    file.filesystem_device = identity["filesystem_device"]
    file.filesystem_inode = identity["filesystem_inode"]
    file.file_size = identity["file_size"]
    file.modified_ns = identity["modified_ns"]
    file.identity_key = file_identity_key(
        file.filesystem_device, file.filesystem_inode, file.file_size, file.modified_ns
    )


async def prepare(
    db: AsyncSession, file: MediaFile, info: dict, staged: files.Identity, probe: dict
) -> ArchivedFile:
    """Commit both identities before the first rename. Recovery can replay the step."""
    token = UUID(info["token"])
    path = Path(file.file_path)
    file, policy = await lock_source(db, file.media_item_guid, file.file_path, info)
    if (
        (file.optimization or {}).get("token") != info["token"]
        or not matches_registration(file, info["identity"])
        or not await wanted(db, file, policy, info)
    ):
        raise Unavailable("Obsolete optimization")
    entry = ArchivedFile(
        guid=token,
        media_item_guid=file.media_item_guid,
        original=file.file_path,
        stored=str(files.archive_path(path, token)),
        metadata_snapshot=metadata_snapshot(file),
        optimization={
            "state": "prepared",
            "file_guid": str(file.guid),
            "category": info["category"],
            "library_guid": info["library_guid"],
            "policy": info["policy"],
            "source": info["identity"],
            "copy": staged,
            "probe": probe,
            "transcoded": info["spec"]["video_codec"] != "copy",
            "audio_removed": len(info["spec"].get("remove_audio", [])),
            "subtitles_removed": len(info["spec"].get("remove_subtitles", [])),
        },
    )
    db.add(entry)
    file.optimization = {"state": "prepared", "token": token.hex}
    file.optimization_due_at = None
    await db.commit()
    return entry


def _check_path(entry: ArchivedFile) -> Path:
    stored = files.archive_path(Path(entry.original), entry.guid)
    if entry.stored != str(stored):
        raise Unavailable("Unexpected backup location")
    return stored


async def _discard_copy(
    db: AsyncSession, entry: ArchivedFile, expected: files.Identity
) -> None:
    # Only the generated copy can be discarded during a cancellation/restore.
    stored = _check_path(entry)
    if await asyncio.to_thread(inspect_source, stored):
        await asyncio.to_thread(remove_source, stored, expected)
    else:
        try:
            await asyncio.to_thread(stored.lstat)
        except FileNotFoundError:
            pass
        else:
            raise Unavailable("Recovery path changed")
    if (entry.optimization or {}).get("state") in {"ready", "superseded"}:
        record(
            db,
            entry.media_item_guid,
            "recovery_expired",
            f"Expired · {Path(entry.original).name}",
        )
    await db.delete(entry)
    await db.commit()


async def _restore(
    db: AsyncSession, entry: ArchivedFile, file: MediaFile, info: dict
) -> None:
    data = await archived_metadata(db, entry)
    original, copy = await asyncio.to_thread(
        files.exchange, Path(entry.original), entry.guid, info["copy"], info["source"]
    )
    for key, value in data.items():
        setattr(file, key, value)
    _update_identity(file, original)
    # A user undo must survive subsequent scheduler ticks.
    file.optimization = {"state": "restored"}
    file.optimization_due_at = None
    entry.optimization = {**info, "state": "restored", "copy": copy, "source": original}
    entry.restore_until = None
    record(
        db, file.media_item_guid, "restore", f"Restore · {Path(entry.original).name}"
    )
    await db.commit()
    await _discard_copy(db, entry, copy)
    await clear_rendered_layout_cache("favorite_restore")


async def _finish(
    db: AsyncSession,
    entry: ArchivedFile,
    file: MediaFile,
    policy: FavoriteOptimizationPolicy,
    info: dict,
) -> None:
    path = Path(entry.original)
    active = await asyncio.to_thread(inspect_source, path)
    # If the exchange already happened, finish recording it even if the
    # settings have changed since. Otherwise stop before touching the original.
    if (
        active is not None
        and active == info["source"]
        and (
            not matches_registration(file, active)
            or not await wanted(db, file, policy, info)
        )
    ):
        file.optimization = None
        file.optimization_due_at = None
        await _discard_copy(db, entry, info["copy"])
        return
    copy, source = await asyncio.to_thread(
        files.exchange, path, entry.guid, info["source"], info["copy"]
    )
    previous = file.quality
    MediaFileService.apply_probe_data(file, info["probe"])
    old = entry.metadata_snapshot
    resized = (old.get("height"), old.get("width")) != (file.height, file.width)
    if previous and (not info["transcoded"] or not resized):
        file.quality = previous
    else:
        file.quality_rank = (
            QualityProfileService(db).parse_file_quality(file, MediaType.MOVIES).rank
        )
    _update_identity(file, copy)
    saved = source["file_size"] - copy["file_size"]
    file.optimization = {
        "state": "optimized",
        "token": entry.guid.hex,
        "saved_bytes": saved,
        "transcoded": info["transcoded"],
        "policy": info["policy"],
    }
    file.optimization_due_at = None
    entry.restore_until = datetime.now(UTC) + timedelta(
        days=info["policy"]["restore_days"]
    )
    entry.optimization = {
        **{k: v for k, v in info.items() if k not in {"probe", "policy"}},
        "state": "ready",
        "source": source,
        "copy": copy,
        "saved_bytes": saved,
    }
    record(
        db,
        file.media_item_guid,
        "optimize",
        f"Saved {saved} bytes",
        details={
            "name": path.name,
            "saved_bytes": saved,
            "transcoded": info["transcoded"],
            "original_codec": old.get("codec"),
            "codec": file.codec,
            "audio_removed": info.get("audio_removed"),
            "subtitles_removed": info.get("subtitles_removed"),
        },
    )
    await db.commit()
    await clear_rendered_layout_cache("favorite_optimization")


async def remember_upgrade(
    db: AsyncSession, file: MediaFile, replacement: ArchivedFile
) -> None:
    """A later direct release moves the optimized file to the normal upgrade archive."""
    status = file.optimization or {}
    if status.get("state") in {"prepared", "running"}:
        raise Unavailable("An optimization is still pending")
    if status.get("state") != "optimized":
        return
    original = await db.get(
        ArchivedFile,
        UUID(status["token"]),
        with_for_update=True,
        populate_existing=True,
    )
    if original:
        info = original.optimization or {}
        if (
            info.get("state") != "ready"
            or info.get("file_guid") != str(file.guid)
            or original.media_item_guid != file.media_item_guid
            or original.original != file.file_path
            or await asyncio.to_thread(inspect_source, Path(file.file_path))
            != info["copy"]
        ):
            raise Unavailable("Recovery copy is busy or has changed")
        original.optimization = {
            **info,
            "state": "superseded",
            "upgrade": replacement.guid.hex,
        }
    replacement.metadata_snapshot = {
        **replacement.metadata_snapshot,
        "optimization": status,
    }


async def _superseded(
    db: AsyncSession, original: ArchivedFile, *, restore: bool
) -> None:
    """Only retire the original when the verified copy is still in the upgrade archive."""
    info = original.optimization or {}
    stored = _check_path(original)
    await lock_lineage(db, {original.media_item_guid})
    library, policy = await _library(db, info)
    if not restore and not policy.enabled:
        return
    path = Path(original.original)
    roots = await library_root_paths(library)
    if ".." in path.parts or not any(
        root != "/" and path.is_relative_to(root) for root in roots
    ):
        raise Unavailable("Original outside the library")
    if await media_in_use(db, {original.media_item_guid}, original.original):
        raise Unavailable("Media is active")
    if restore:
        if await asyncio.to_thread(inspect_source, stored) != info["source"]:
            raise Unavailable("Original changed")
        return
    saved = await db.get(ArchivedFile, UUID(info["upgrade"]), populate_existing=True)
    if (
        not saved
        or saved.media_item_guid != original.media_item_guid
        or saved.original != original.original
        or not files.same_file(
            await asyncio.to_thread(inspect_source, _check_path(saved)), info["copy"]
        )
    ):
        raise Unavailable("Upgrade archive changed")
    await _discard_copy(db, original, info["source"])


async def finish_upgrade_restore(
    db: AsyncSession, file: MediaFile, archived: ArchivedFile
) -> None:
    """Restore the association with an original after undoing an ordinary upgrade."""
    status = file.optimization or {}
    if status.get("state") != "optimized":
        return
    original = await db.get(
        ArchivedFile,
        UUID(status["token"]),
        with_for_update=True,
        populate_existing=True,
    )
    if not original:
        return
    info = original.optimization or {}
    identity = await asyncio.to_thread(inspect_source, Path(file.file_path))
    if (
        info.get("upgrade") != archived.guid.hex
        or info.get("state") != "superseded"
        or original.media_item_guid != file.media_item_guid
        or not identity
        or not files.same_file(identity, info["copy"])
    ):
        raise Unavailable("Unexpected upgrade archive")
    _update_identity(file, identity)
    original.optimization = {
        **{k: v for k, v in info.items() if k != "upgrade"},
        "file_guid": str(file.guid),
        "state": "ready",
        "copy": identity,
    }


async def advance(db: AsyncSession, entry: ArchivedFile) -> None:
    info = entry.optimization
    if not info:
        return
    _check_path(entry)
    state = info["state"]
    expired = entry.restore_until and entry.restore_until.replace(
        tzinfo=UTC
    ) <= datetime.now(UTC)
    if state == "superseded":
        if expired:
            await _superseded(db, entry, restore=False)
        return
    file, policy = await lock_source(db, entry.media_item_guid, entry.original, info)
    if state == "restored":
        if (
            await asyncio.to_thread(inspect_source, Path(entry.original))
            != info["source"]
        ):
            raise Unavailable("Restored file has changed")
        await _discard_copy(db, entry, info["copy"])
        return
    if (file.optimization or {}).get("token") != entry.guid.hex:
        raise Unavailable("Optimization no longer current")
    if state == "prepared":
        await _finish(db, entry, file, policy, info)
    elif state == "restoring":
        await _restore(db, entry, file, info)
    elif state == "ready" and policy.enabled and expired:
        if (
            not matches_registration(file, info["copy"])
            or await asyncio.to_thread(inspect_source, Path(entry.original))
            != info["copy"]
        ):
            raise Unavailable("Optimized file has changed")
        await _discard_copy(db, entry, info["source"])


async def request_restore(db: AsyncSession, entry: ArchivedFile) -> bool:
    """Admin action. Restoring is allowed even after disabling the optimization policy."""
    info = entry.optimization or {}
    if info.get("state") == "superseded":
        await _superseded(db, entry, restore=True)
        return False  # The upgrade left a free path for the standard restore.
    if info.get("state") != "ready":
        raise Unavailable("Recovery already in progress")
    _check_path(entry)
    file, _ = await lock_source(db, entry.media_item_guid, entry.original, info)
    if (
        (file.optimization or {}).get("token") != entry.guid.hex
        or not matches_registration(file, info["copy"])
        or await asyncio.to_thread(inspect_source, Path(entry.original)) != info["copy"]
        or await asyncio.to_thread(inspect_source, Path(entry.stored)) != info["source"]
    ):
        raise Unavailable("File or recovery copy changed")
    entry.optimization = {**info, "state": "restoring"}
    await db.commit()
    await resume(db, entry.guid)
    return True


async def resume(db: AsyncSession, token: UUID) -> None:
    entry = await db.get(
        ArchivedFile, token, with_for_update=True, populate_existing=True
    )
    if entry:
        await advance(db, entry)
