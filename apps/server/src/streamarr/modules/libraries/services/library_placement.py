"""Place a registered file in its library using the plugin's folder and file names."""

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.libraries.services.library_paths import (
    place,
    safe_library_child_path,
)
from streamarr.modules.libraries.types.base import LibraryBase, get_import_mode
from streamarr.modules.media.models.media import MediaFile

logger = logging.getLogger(__name__)


def _place_file(
    src: Path, root: Path, folders: tuple[str, ...], stem: str, link: bool
) -> Path:
    if src.is_symlink() or not src.is_file():
        raise ValueError("Source unavailable")
    if src.resolve().is_relative_to(root.resolve()):
        return src
    directory = safe_library_child_path(root, *folders)
    if directory is None or not stem:
        raise ValueError("Invalid library target")
    dest = safe_library_child_path(directory, f"{stem}{src.suffix}")
    if dest is None:
        raise ValueError("Refused to write outside library folder")
    directory.mkdir(parents=True, exist_ok=True)
    return place(src, dest, link)


async def promote_file(
    db: AsyncSession,
    plugin: LibraryBase,
    media_file: MediaFile,
    folders: tuple[str, ...],
    stem: str,
) -> dict[str, Any]:
    """Record provenance only after a successful copy or hardlink. Keep the source."""
    # Favorite promotion and normal import can meet at the same registration.
    # A previous owner may have moved or removed it while we waited.
    current_path = await db.scalar(
        select(MediaFile.file_path)
        .where(MediaFile.guid == media_file.guid)
        .with_for_update()
    )
    if not current_path or current_path != media_file.file_path:
        return {"success": False, "error": "Source changed before placement"}
    library = await LibraryService(db).get_library_by_type(plugin.get_library_type())
    root = Path(
        library.path if library and library.path else await plugin.get_default_path()
    )
    src = Path(media_file.file_path)
    try:
        dest = await asyncio.to_thread(
            _place_file,
            src,
            root,
            folders,
            stem,
            await get_import_mode(db) == "hardlink",
        )
    except (ValueError, OSError) as exc:
        logger.warning(
            "Keeping original file %s after placement failed: %s", media_file.guid, exc
        )
        return {"success": False, "error": "Cannot place file in the library"}
    if src == dest:
        return {"success": True, "already_in_library": True}

    media_file.file_path = str(dest)
    media_file.file_name = dest.name
    media_file.imported_at = datetime.now(UTC).replace(tzinfo=None)
    media_file.library_root = str(root)
    if library is not None:
        media_file.library_guid = library.guid
    await db.commit()
    return {"success": True, "file_path": str(dest)}
