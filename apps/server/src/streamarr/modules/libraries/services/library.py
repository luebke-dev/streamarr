"""Library service for managing media libraries and unified media operations."""

import asyncio
import json
import logging
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Unpack

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload
from sqlalchemy.orm.interfaces import ORMOption
from sqlmodel import col

from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.services.library_filters import (
    MediaFilters,
    apply_media_filters,
    trailer_metadata_clause,
)
from streamarr.modules.libraries.services.library_paths import (
    library_root_paths,
    parse_library_settings,
)
from streamarr.modules.libraries.types import get_registered_plugins
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.media.services.normalizers import _trailer_candidates
from streamarr.modules.settings.services.store import SettingsService
from streamarr.shared.age_rating import CatalogLimit

logger = logging.getLogger(__name__)

# Full eager-load for detail pages that read files/releases/external_ids.
# Public so other services (api/v1/media.py, api/v1/users.py, worker.py)
# can import the same shape instead of redefining selectinload chains.
MEDIA_ITEM_LOAD_OPTIONS = (
    selectinload(MediaItem.genres),
    selectinload(MediaItem.platforms),
    selectinload(MediaItem.files),
    selectinload(MediaItem.releases).selectinload(MediaRelease.links),
    selectinload(MediaItem.external_ids),
)

# Slim eager-load for list endpoints that serialize MediaItemSummary
# (needs genres + platforms, skips files/releases/external_ids).
MEDIA_ITEM_SLIM_LOAD_OPTIONS = (
    selectinload(MediaItem.genres),
    selectinload(MediaItem.platforms),
)

# Search cards need stable provider identities, but no file, release or link objects.
MEDIA_ITEM_SEARCH_LOAD_OPTIONS = (
    selectinload(MediaItem.genres),
    selectinload(MediaItem.external_ids),
)

# Internal aliases so the existing private references inside this file
# keep working without a sweeping per-line rename.
_MEDIA_ITEM_LOAD_OPTIONS = MEDIA_ITEM_LOAD_OPTIONS
_MEDIA_ITEM_SLIM_LOAD_OPTIONS = MEDIA_ITEM_SLIM_LOAD_OPTIONS


def _probe_folder_path(path_str: str) -> dict[str, Any]:
    """Blocking filesystem probe for a single path.

    Runs the ``exists``/``is_dir``/``os.access`` syscalls off the event loop
    (via ``asyncio.to_thread``) so a slow mount does not stall the worker.
    """
    path_obj = Path(path_str).expanduser()
    exists = path_obj.exists()
    is_directory = path_obj.is_dir()
    parent = path_obj.parent
    parent_exists = parent.exists()
    return {
        "path": str(path_obj),
        "name": path_obj.name,
        "exists": exists,
        "is_directory": is_directory,
        "is_readable": exists and is_directory and os.access(path_obj, os.R_OK),
        "is_writable": exists and is_directory and os.access(path_obj, os.W_OK),
        "parent_exists": parent_exists,
        "parent_writable": parent_exists and os.access(parent, os.W_OK),
    }


def _list_directory_entries(directory: str, root: str) -> list[dict[str, Any]]:
    """Blocking directory walk used by the library folder browser.

    Returns plain dicts; the router turns them into response models. Runs off
    the event loop via ``asyncio.to_thread``.
    """
    root_path = Path(root)
    entries: list[dict[str, Any]] = []
    for child in sorted(
        Path(directory).iterdir(),
        key=lambda path: (not path.is_dir(), path.name.lower()),
    ):
        try:
            stat = child.stat()
        except OSError:
            continue
        is_directory = child.is_dir()
        entries.append(
            {
                "name": child.name,
                "relative_path": str(child.relative_to(root_path)),
                "path": str(child),
                "is_directory": is_directory,
                "size_bytes": None if is_directory else stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            }
        )
    return entries


class LibraryService:
    """Service for managing media libraries."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self._plugin_classes = get_registered_plugins()
        # Lazily-created shared MediaService (same session) so the unified
        # media operations below delegate to a single canonical implementation
        # instead of duplicating create/read/delete logic.
        self._media_service: MediaService | None = None

    @property
    def media(self) -> MediaService:
        """Shared MediaService bound to the same session (canonical impl)."""
        if self._media_service is None:
            self._media_service = MediaService(self.db)
        return self._media_service

    def get_plugin(self, library_type: str, config: dict | None = None):
        """Get the plugin instance for a specific library type.

        Args:
            library_type: Library type string (e.g., 'MOVIES', 'SHOWS', 'AUDIOBOOKS')
            config: Optional plugin configuration

        Returns:
            Plugin instance for the library type, or None if not found
        """
        plugin_class = self._plugin_classes.get(library_type)
        if not plugin_class:
            return None

        # Return an instance of the plugin class
        return plugin_class()

    async def create_library(
        self,
        name: str,
        type: str,  # Changed from LibraryType enum to string
        plugin_id: str,
        path: str | None = None,
        enabled: bool = True,
        settings: dict | None = None,
        description: str | None = None,
    ) -> Library:
        """
        Create a new library.

        Args:
            name: Library name
            type: Library type
            plugin_id: Plugin identifier
            path: Library path (defaults to plugin default)
            enabled: Whether library is enabled
            settings: Library-specific settings
            description: Optional description

        Returns:
            The created library
        """
        plugin = self.get_plugin(type)
        if not plugin:
            raise ValueError(f"No plugin found for library type: {type}")

        # Use default path if not provided
        if not path:
            path = await plugin.get_default_path()

        # Validate path
        if not await plugin.validate_path(path):
            raise ValueError(f"Invalid library path: {path}")

        # Create library directory if it doesn't exist
        await plugin.initialize_library(path)

        library = Library(
            guid=uuid.uuid4(),
            name=name,
            type=type,
            plugin_id=plugin_id,
            path=path,
            enabled=enabled,
            settings=json.dumps(settings) if settings else None,
            description=description,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )

        self.db.add(library)
        await self.db.commit()
        await self.db.refresh(library)

        logger.info("Created library: %s (%s) at %s", name, type, path)
        return library

    async def get_library(self, library_guid: uuid.UUID) -> Library | None:
        """Get a library by GUID."""
        result = await self.db.execute(
            select(Library).where(Library.guid == library_guid)
        )
        library = result.scalar_one_or_none()
        if library and not self._has_library_plugin(library.type):
            return None
        return library

    def _has_library_plugin(self, library_type: str) -> bool:
        # Existing IDs can refer to an older subtype such as AUDIOBOOKS (BOOKS).
        return (
            category_for(library_type) or library_type.upper()
        ) in self._plugin_classes

    async def get_library_by_type(
        self, library_type: str, *, include_disabled: bool = False
    ) -> Library | None:
        """Prefer the oldest active row when legacy databases have duplicates."""
        if not self._has_library_plugin(library_type):
            return None
        query = select(Library).where(Library.type == library_type.upper())
        if not include_disabled:
            query = query.where(Library.enabled)
        result = await self.db.execute(
            query.order_by(
                Library.enabled.desc(), Library.created_at, Library.guid
            ).limit(1)
        )
        return result.scalars().first()

    async def list_libraries(self, enabled_only: bool = False) -> list[Library]:
        """Only offer libraries with a registered plugin, including during setup."""
        query = select(Library).where(Library.type.in_(self._plugin_classes))
        if enabled_only:
            query = query.where(Library.enabled)
        query = query.order_by(Library.created_at)

        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def update_library(
        self,
        library_guid: uuid.UUID,
        name: str | None = None,
        path: str | None = None,
        enabled: bool | None = None,
        settings: dict | None = None,
        description: str | None = None,
    ) -> Library | None:
        """Update a library."""
        library = await self.get_library(library_guid)
        if not library:
            return None

        # Validate new path if provided
        if path and path != library.path:
            plugin = self.get_plugin(library.type)
            if plugin and not await plugin.validate_path(path):
                raise ValueError(f"Invalid library path: {path}")
            library.path = path

        if name is not None:
            library.name = name
        if enabled is not None:
            library.enabled = enabled
        if settings is not None:
            library.settings = json.dumps(settings)
        if description is not None:
            library.description = description

        library.updated_at = datetime.now(UTC)

        if enabled is not None or path:
            await LibraryConfigService(self.db).write_type_settings(
                f"plugin.{library.type.lower()}",
                {"enable_library": enabled, "library_path": path or None},
                row=library,
            )
        else:
            await self.db.commit()
        await self.db.refresh(library)

        logger.info("Updated library: %s (%s)", library.name, library.type)
        return library

    async def delete_library(self, library_guid: uuid.UUID) -> bool:
        """Delete a library."""
        library = await self.get_library(library_guid)
        if not library:
            return False

        await self.db.delete(library)
        await self.db.commit()

        logger.info("Deleted library: %s (%s)", library.name, library.type)
        return True

    async def get_library_stats(self, library_guid: uuid.UUID) -> dict | None:
        """Get statistics for a library."""
        library = await self.get_library(library_guid)
        if not library:
            return None

        plugin = self.get_plugin(library.type)
        if not plugin:
            return None

        stats = await plugin.get_library_stats(library.path)
        stats["library_name"] = library.name
        stats["library_type"] = library.type
        stats["enabled"] = library.enabled

        return stats

    async def initialize_default_libraries(self) -> list[Library]:
        """Register missing storage slots without creating folders or starting scans."""
        if self.db.get_bind().dialect.name == "postgresql":
            # Serialize concurrent API starts until this transaction completes.
            await self.db.execute(
                text(
                    "SELECT pg_advisory_xact_lock(hashtext('streamarr.modules.libraries.types'))"
                )
            )
        existing = await self.list_libraries()
        known = {row.type.upper() for row in existing}
        settings = SettingsService(self.db)
        # Read explicit keys, since built-in defaults predate fixed libraries
        # and would otherwise activate every type on a fresh install.
        from streamarr.modules.settings.models.setting import Setting

        keys = [
            f"plugin.{kind.lower()}.{field}"
            for kind in self._plugin_classes
            for field in ("library_path", "enable_library", "enabled")
        ]
        rows = await self.db.scalars(select(Setting).where(col(Setting.key).in_(keys)))
        stored = {item.key: item.value for item in rows}
        changes = {}
        active = {row.type for row in existing if row.enabled}
        for row in existing:
            if row.type in active and not row.enabled:
                continue
            prefix = f"plugin.{row.type.lower()}"
            if False in (
                stored.get(f"{prefix}.enabled"),
                stored.get(f"{prefix}.enable_library"),
            ):
                row.enabled = False
            if not row.enabled and stored.get(f"{prefix}.enabled") is not False:
                changes[f"{prefix}.enabled"] = False
        created = []
        for kind, plugin_class in self._plugin_classes.items():
            if kind in known:
                continue
            prefix = f"plugin.{kind.lower()}"
            path = stored.get(f"{prefix}.library_path")
            flags = (
                stored.get(f"{prefix}.enable_library"),
                stored.get(f"{prefix}.enabled"),
            )
            enabled = True in flags and False not in flags
            try:
                plugin = plugin_class()
                row = Library(
                    name=plugin.get_name(),
                    type=kind,
                    plugin_id=kind.lower(),
                    path=path or await plugin.get_default_path(),
                    enabled=enabled,
                    created_at=datetime.now(UTC),
                    updated_at=datetime.now(UTC),
                )
            except Exception:
                logger.exception("Could not load library defaults for %s", kind)
                continue
            self.db.add(row)
            created.append(row)
            changes[f"{prefix}.enabled"] = enabled
        if changes:
            await settings.set_many(changes)
        else:
            await self.db.commit()
        return created

    # ==================== Library settings / serialization ====================

    @staticmethod
    def parse_settings(raw_settings: Any) -> dict:
        """Parse a library's ``settings`` blob (dict or JSON string) into a dict."""
        return parse_library_settings(raw_settings)

    @staticmethod
    def serialize_library(library: Library, *, is_admin: bool) -> dict:
        """Serialize a library to a response dict.

        Filesystem ``path`` and the raw ``settings`` blob are only exposed to
        admins; non-admins get ``None`` for both. Centralizing this here keeps
        the authorization masking identical across every endpoint that returns
        a library.
        """
        lib_type = (
            library.type.value if hasattr(library.type, "value") else str(library.type)
        )
        return {
            "guid": library.guid,
            "name": library.name,
            "type": lib_type,
            "plugin_id": library.plugin_id,
            "path": library.path if is_admin else None,
            "enabled": library.enabled,
            "settings": library.settings if is_admin else None,
            "description": library.description,
            "created_at": library.created_at.isoformat(),
            "updated_at": library.updated_at.isoformat(),
        }

    async def list_visible_libraries(
        self,
        *,
        enabled_only: bool = False,
        include_disabled: bool = False,
        is_admin: bool = False,
    ) -> list[Library]:
        """List libraries, filtering out admin-disabled types for non-admins.

        A library type is hidden when ``plugin.<type>.enable_library`` is false,
        unless an admin explicitly requests ``include_disabled``.
        """
        libraries = await self.list_libraries(
            enabled_only=enabled_only or not (include_disabled and is_admin)
        )
        if include_disabled and is_admin:
            return libraries

        keys = [
            f"plugin.{getattr(lib.type, 'value', lib.type).lower()}.enable_library"
            for lib in libraries
        ]
        enabled = await SettingsService(self.db).get_many(
            list(dict.fromkeys(keys)), default=True
        )
        return [lib for lib, key in zip(libraries, keys, strict=True) if enabled[key]]

    async def replace_settings(self, library: Library, settings: dict) -> Library:
        """Persist a rebuilt ``settings`` blob for a library (mutate + commit).

        Central choke point for the folder/policy/options endpoints so the raw
        ``library.settings = json.dumps(...)`` + ``db.commit()`` no longer lives
        in the router.
        """
        library.settings = json.dumps(settings, sort_keys=True)
        library.updated_at = datetime.now()
        await self.db.commit()
        await self.db.refresh(library)
        return library

    async def probe_path(self, path_str: str) -> dict[str, Any]:
        """Filesystem facts for a single path (offloaded to a thread)."""
        return await asyncio.to_thread(_probe_folder_path, path_str)

    async def media_folder_status(self, library: Library) -> list[dict[str, Any]]:
        """Configured media folders with existence/type flags, FS work threaded."""
        paths = await library_root_paths(library)
        probes = (
            await asyncio.gather(
                *(asyncio.to_thread(_probe_folder_path, path) for path in paths)
            )
            if paths
            else []
        )
        return [
            {
                "path": path,
                "exists": probe["exists"],
                "is_directory": probe["is_directory"],
                "primary": index == 0,
            }
            for index, (path, probe) in enumerate(zip(paths, probes, strict=True))
        ]

    async def list_directory_entries(
        self, directory: Path, root: Path
    ) -> list[dict[str, Any]]:
        """List a directory's children (offloaded to a thread)."""
        return await asyncio.to_thread(
            _list_directory_entries, str(directory), str(root)
        )

    # ==================== Unified Media Operations ====================

    async def create_media_item(
        self,
        title: str,
        media_type: MediaType | None = None,
        library_guid: uuid.UUID | None = None,
        commit: bool = True,
        **kwargs: Any,
    ) -> MediaItem:
        """
        Create a new media item.

        Args:
            title: Media title
            media_type: Media type (required unless library_guid provided for backwards compat)
            library_guid: Deprecated, ignored. Use media_type instead.
            commit: Commit immediately, or only flush for caller-owned UoW
            **kwargs: Additional media fields

        Returns:
            The created media item
        """
        # Determine media type (LibraryService-specific backwards-compat:
        # resolve the type from a library_guid when not given explicitly).
        if media_type is None:
            if library_guid is None:
                raise ValueError("media_type must be provided")
            library = await self.get_library(library_guid)
            if not library:
                raise ValueError(f"Library not found: {library_guid}")
            # library.type is already a string, convert it to MediaType enum
            media_type = MediaType(library.type)

        # Delegate persistence to the canonical MediaService implementation.
        return await self.media.create_media_item(
            media_type=media_type,
            title=title,
            commit=commit,
            **kwargs,
        )

    async def get_media_item(
        self,
        item_guid: uuid.UUID,
        load_files: bool = False,
        load_releases: bool = False,
        load_external_ids: bool = False,
    ) -> MediaItem | None:
        """Get media item by GUID with optional eager loading."""
        query = select(MediaItem).where(MediaItem.guid == item_guid)
        query = query.options(*_MEDIA_ITEM_SLIM_LOAD_OPTIONS)

        if load_files:
            query = query.options(selectinload(MediaItem.files))
        if load_releases:
            # Eager load releases and their links to avoid lazy loading issues
            query = query.options(
                selectinload(MediaItem.releases).selectinload(MediaRelease.links)
            )
        if load_external_ids:
            query = query.options(selectinload(MediaItem.external_ids))

        result = await self.db.execute(query)
        return result.scalars().first()

    async def get_disabled_media_types(self) -> set[str]:
        """Hide retired types even if an old database still has the library enabled."""
        disabled = await self.db.scalars(
            select(Library.type).where(Library.enabled.is_(False))
        )
        available = self._plugin_classes.keys() - set(disabled)
        return {kind.value for kind in MediaType if category_for(kind) not in available}

    async def _visible_media(
        self,
        query,
        allowed_media_types,
        max_age,
        media_type=None,
        include_disabled_libraries=False,
    ):
        # Exclude items from disabled libraries
        if not include_disabled_libraries:
            disabled_types = await self.get_disabled_media_types()
            if disabled_types:
                query = query.where(MediaItem.media_type.notin_(disabled_types))

        if max_age is not None:
            from streamarr.shared.age_rating import age_filter_clause

            query = query.where(age_filter_clause(max_age))

        if media_type:
            query = query.where(
                MediaItem.media_type.in_(media_type)
                if isinstance(media_type, tuple)
                else MediaItem.media_type == media_type
            )
        if allowed_media_types is not None:
            query = query.where(MediaItem.media_type.in_(allowed_media_types))

        return query

    async def _local_metadata_query(self, allowed_media_types, max_age):
        query = await self._visible_media(
            select(MediaItem), allowed_media_types, max_age
        )
        # Traverse only accessible ancestors. UNION also terminates cycles
        # in malformed parent relationships. Apply the cursor last.
        visible = query.with_only_columns(
            MediaItem.guid, MediaItem.parent_guid
        ).subquery()
        tree = (
            select(visible.c.guid, visible.c.parent_guid)
            .where(visible.c.guid.in_(select(MediaFile.media_item_guid)))
            .cte("local_tree", recursive=True)
        )
        tree = tree.union(
            select(visible.c.guid, visible.c.parent_guid).join(
                tree, visible.c.guid == tree.c.parent_guid
            )
        )
        return query.where(MediaItem.guid.in_(select(tree.c.guid)))

    async def local_metadata_versions(self, allowed_media_types, max_age, language):
        """Stable UUID ranges avoid invalidating the whole library on an insertion."""
        from hashlib import sha256

        from streamarr.modules.metadata.models.media_translation import (
            MediaItemTranslation as Translation,
        )

        query = await self._local_metadata_query(allowed_media_types, max_age)
        query = (
            query.with_only_columns(
                MediaItem.guid, MediaItem.updated_at, Translation.updated_at
            )
            .outerjoin(
                Translation,
                (Translation.media_item_guid == MediaItem.guid)
                & (Translation.language == (language or "en").split("-")[0].lower()),
            )
            .order_by(MediaItem.guid)
        )
        hashes = [sha256() for _ in range(16)]
        for guid, updated, translated in await self.db.execute(query):
            digest = hashes[guid.int >> 124]
            digest.update(guid.bytes)
            digest.update(f"{updated}/{translated}".encode())
        return [digest.hexdigest() for digest in hashes]

    async def local_metadata_page(
        self, allowed_media_types, max_age, bucket, after, limit
    ):
        query = await self._local_metadata_query(allowed_media_types, max_age)
        if bucket is not None:
            query = query.where(
                MediaItem.guid.between(
                    uuid.UUID(int=bucket << 124),
                    uuid.UUID(int=((bucket + 1) << 124) - 1),
                )
            )
        if after is not None:
            query = query.where(MediaItem.guid > after)
        query = (
            query.options(*_MEDIA_ITEM_SLIM_LOAD_OPTIONS)
            .order_by(MediaItem.guid)
            .limit(limit)
        )
        return list((await self.db.scalars(query)).all())

    async def _filtered_media(
        self, query, filters: MediaFilters, *, rank_lists: bool = False
    ):
        query = await self._visible_media(
            query,
            filters.get("allowed_media_types"),
            filters.get("max_age"),
            filters.get("media_type"),
            filters.get("include_disabled_libraries", False),
        )
        return apply_media_filters(query, filters, rank_lists=rank_lists)

    async def _ordered_media(
        self, filters: MediaFilters, order_by: str, order_desc: bool
    ):
        rank_lists = order_by == "list"
        query = await self._filtered_media(
            select(MediaItem), filters, rank_lists=rank_lists
        )
        if not rank_lists:
            order_field = (
                MediaItem.release_date
                if order_by == "year"
                else getattr(MediaItem, order_by, MediaItem.created_at)
            )
            query = query.order_by(order_field.desc() if order_desc else order_field)
        return query.order_by(MediaItem.guid)

    async def list_media_items(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        order_by: str = "created_at",
        order_desc: bool = True,
        load_options: tuple[ORMOption, ...] = MEDIA_ITEM_LOAD_OPTIONS,
        **filters: Unpack[MediaFilters],
    ) -> list[MediaItem]:
        """Browse visible items with stable pagination across equal sort keys."""
        query = await self._ordered_media(filters, order_by, order_desc)
        query = query.options(*load_options).limit(limit).offset(offset)
        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def trailer_page(
        self,
        *,
        limit: int,
        offset: int,
        order_by: str = "created_at",
        order_desc: bool = True,
        load_options: tuple[ORMOption, ...] = MEDIA_ITEM_SLIM_LOAD_OPTIONS,
        with_facets: bool = False,
        **filters: Unpack[MediaFilters],
    ) -> tuple[list[MediaItem], dict[MediaType, int]]:
        """Validate trailer metadata before pagination. Load relationships only for the page."""
        selected = filters.get("media_type")
        if with_facets:
            filters["media_type"] = None
        kinds = (
            selected
            if isinstance(selected, tuple)
            else (selected,)
            if selected
            else None
        )
        query = await self._ordered_media(filters, order_by, order_desc)
        # A key alone is insufficient. "videos" can contain only behind-the-scenes clips.
        candidates = await self.db.stream_scalars(
            query.where(trailer_metadata_clause(self.db.get_bind().dialect.name))
            .options(
                load_only(MediaItem.guid, MediaItem.media_type, MediaItem.extra_data)
            )
            .execution_options(yield_per=256)
        )
        counts: dict[MediaType, int] = {}
        page_ids: list[uuid.UUID] = []
        matched = 0
        try:
            async for item in candidates:
                if not _trailer_candidates(item):
                    continue
                counts[item.media_type] = counts.get(item.media_type, 0) + 1
                if kinds is not None and item.media_type not in kinds:
                    continue
                if offset <= matched < offset + limit:
                    page_ids.append(item.guid)
                matched += 1
        finally:
            await candidates.close()
        if not page_ids:
            return [], counts
        result = await self.db.scalars(
            query.where(MediaItem.guid.in_(page_ids)).options(*load_options)
        )
        return list(result.all()), counts

    async def count_media_items(self, **filters: Unpack[MediaFilters]) -> int:
        """Count the same visible items before applying pagination."""
        query = await self._filtered_media(select(func.count(MediaItem.guid)), filters)
        result = await self.db.execute(query)
        return result.scalar() or 0

    async def count_by_media_type(
        self, **filters: Unpack[MediaFilters]
    ) -> dict[MediaType, int]:
        """One pass over the same visible rows for all type tabs."""
        query = await self._filtered_media(
            select(MediaItem.media_type, func.count(MediaItem.guid)), filters
        )
        result = await self.db.execute(query.group_by(MediaItem.media_type))
        return dict(result.tuples().all())

    async def search_media_items(
        self,
        query_string: str,
        library_guid: uuid.UUID | None = None,
        media_type: MediaType | None = None,
        limit: int = 50,
        slim: bool = False,
        allowed_media_types: list[MediaType] | None = None,
        max_age: CatalogLimit = None,
    ) -> list[MediaItem]:
        """
        Search media items by title.

        Args:
            query_string: Search query
            library_guid: Optional filter by library
            media_type: Optional filter by type
            limit: Max results
            slim: If True, only load genres (skip files, releases, external_ids)
            allowed_media_types: User-visible media types to include
            max_age: User parental-control maximum age
        """
        if library_guid is not None:
            library = await self.get_library(library_guid)
            if not library:
                return []
            from streamarr.modules.libraries.types import (
                get_media_item_types_for_library,
            )

            types = {
                item["name"] for item in get_media_item_types_for_library(library.type)
            }
            allowed_media_types = [
                kind
                for kind in MediaType
                if kind.value in types
                and (allowed_media_types is None or kind in allowed_media_types)
            ]
            if not allowed_media_types:
                return []
        return await self.list_media_items(
            search_term=query_string,
            title_only=True,
            media_type=media_type,
            limit=limit,
            load_options=MEDIA_ITEM_SLIM_LOAD_OPTIONS
            if slim
            else MEDIA_ITEM_LOAD_OPTIONS,
            allowed_media_types=allowed_media_types,
            max_age=max_age,
        )

    async def update_media_item(
        self,
        item_guid: uuid.UUID,
        commit: bool = True,
        **kwargs: Any,
    ) -> MediaItem | None:
        """Update media item fields."""
        return await self.media.update(item_guid, commit=commit, **kwargs)

    async def delete_media_item(
        self,
        item_guid: uuid.UUID,
        *,
        commit: bool = True,
    ) -> bool:
        """Delete media item (cascades to files, releases, etc.).

        Delegates to the canonical ``MediaService.delete``.
        """
        return await self.media.delete(item_guid, commit=commit)

    async def get_children(
        self,
        parent_guid: uuid.UUID,
        order_by_sequence: bool = True,
    ) -> list[MediaItem]:
        """
        Get child media items (e.g., seasons of a show, episodes of a season).

        Delegates to the canonical ``MediaService.get_children`` but eager-loads
        the full detail relations LibraryService callers expect.

        Args:
            parent_guid: Parent media item GUID
            order_by_sequence: Order by sequence_number if True
        """
        return await self.media.get_children(
            parent_guid,
            order_by_sequence=order_by_sequence,
            load_options=_MEDIA_ITEM_LOAD_OPTIONS,
        )

    async def get_music_tracks_bulk(
        self,
        items: list[MediaItem],
        user,
        permissions,
        *,
        order_by_sequence: bool = True,
        local_only: bool = False,
    ) -> dict[uuid.UUID, list[MediaItem]]:
        """Resolve albums and artists in two bulk lookups, including visibility at every level."""
        from streamarr.modules.media.services.media_access import can_read_media
        from streamarr.modules.music.services.tracks import album_order

        visible = [item for item in items if can_read_media(user, permissions, item)]
        artists = [
            item.guid for item in visible if item.media_type == MediaType.ARTISTS
        ]
        albums = {item.guid for item in visible if item.media_type == MediaType.ALBUMS}
        discographies = await self.get_children_bulk(artists, order_by_sequence=False)
        for artist, children in discographies.items():
            ordered = sorted(
                (
                    child
                    for child in children
                    if child.media_type == MediaType.ALBUMS
                    and can_read_media(user, permissions, child)
                ),
                key=lambda album: (
                    -(album.release_date.year if album.release_date else 0),
                    album.title.casefold(),
                    str(album.guid),
                ),
            )
            discographies[artist] = ordered
            albums.update(album.guid for album in ordered)

        tracks = {
            item.guid: [item] for item in visible if item.media_type == MediaType.SONGS
        }
        children_by_album = await self.get_children_bulk(
            list(albums), order_by_sequence=False, local_only=local_only
        )
        for album, songs in children_by_album.items():
            tracks[album] = [
                song
                for song in songs
                if song.media_type == MediaType.SONGS
                and can_read_media(user, permissions, song)
            ]
            if order_by_sequence:
                tracks[album].sort(key=album_order)
        for artist, records in discographies.items():
            tracks[artist] = [
                song for record in records for song in tracks.get(record.guid, ())
            ]
        return tracks

    async def get_children_bulk(
        self,
        parent_guids: list[uuid.UUID],
        order_by_sequence: bool = True,
        *,
        local_only: bool = False,
    ) -> dict[uuid.UUID, list[MediaItem]]:
        """Fetch children for multiple parents in one query, grouped by parent_guid."""
        if not parent_guids:
            return {}
        query = select(MediaItem).where(MediaItem.parent_guid.in_(parent_guids))
        if local_only:
            query = query.where(MediaItem.files.any()).options(
                selectinload(MediaItem.external_ids)
            )
        else:
            query = query.options(*_MEDIA_ITEM_LOAD_OPTIONS)
        if order_by_sequence:
            query = query.order_by(MediaItem.parent_guid, MediaItem.sequence_number)

        result = await self.db.execute(query)
        grouped: dict[uuid.UUID, list[MediaItem]] = {pg: [] for pg in parent_guids}
        for item in result.scalars().all():
            if item.parent_guid is not None:
                grouped[item.parent_guid].append(item)
        return grouped

    async def get_by_external_id(
        self,
        provider: str,
        external_id: str,
        media_type: MediaType | None = None,
    ) -> MediaItem | None:
        """Get media item by external ID (e.g., TMDB ID).

        Delegates to the canonical ``MediaService.get_by_external_id`` with the
        full detail eager-load LibraryService callers expect.
        """
        return await self.media.get_by_external_id(
            provider,
            external_id,
            media_type=media_type,
            load_options=_MEDIA_ITEM_LOAD_OPTIONS,
        )

    async def add_external_id(
        self,
        media_item_guid: uuid.UUID,
        provider: str,
        external_id: str,
    ) -> MediaExternalId:
        """Add external ID mapping (TMDB, IGDB, etc.).

        Delegates to the canonical ``MediaService.add_external_id`` (add +
        commit, no refresh) — behaviourally identical to the previous inline
        implementation.
        """
        return await self.media.add_external_id(media_item_guid, provider, external_id)

    async def scan_library_for_media(
        self,
        library_guid: uuid.UUID,
    ) -> list[dict[str, Any]]:
        """
        Scan library path for media files using library plugin.

        Args:
            library_guid: Library to scan

        Returns:
            List of discovered media files
        """
        discovered_files, _ = await self.scan_library_with_result(library_guid)
        return discovered_files

    async def scan_library_with_result(
        self,
        library_guid: uuid.UUID,
    ):
        """Discover and reconcile one library, returning files and counters."""
        from streamarr.modules.libraries.services.library_scanner import (
            LibraryReconcileResult,
            LibraryScanner,
            claim_library_scan,
        )

        await claim_library_scan(self.db, library_guid)
        library = await self.get_library(library_guid)
        if not library:
            raise ValueError(f"Library not found: {library_guid}")

        plugin = self.get_plugin(library.type)
        if not plugin:
            raise ValueError(f"No plugin found for library type: {library.type}")

        discovered_files: list[dict[str, Any]] = []
        combined = LibraryReconcileResult()
        scan_id = uuid.uuid4()
        scanner = LibraryScanner(self.db)
        for root in await library_root_paths(library):
            logger.info("Scanning library: %s at %s", library.name, root)
            root_files = await plugin.scan_library(root)
            root_result = await scanner.reconcile(
                library,
                root_files,
                root_path=root,
                scan_id=scan_id,
            )
            discovered_files.extend(root_files)
            for field_name in ("discovered", "added", "updated", "removed", "skipped"):
                setattr(
                    combined,
                    field_name,
                    getattr(combined, field_name) + getattr(root_result, field_name),
                )
            combined.probe_file_guids.extend(root_result.probe_file_guids)
            combined.media_item_guids.extend(root_result.media_item_guids)

        combined.probe_file_guids = list(dict.fromkeys(combined.probe_file_guids))
        combined.media_item_guids = list(dict.fromkeys(combined.media_item_guids))
        logger.info("Found %s media files in %s", len(discovered_files), library.name)
        return discovered_files, combined

    async def match_media_with_metadata(
        self,
        library_guid: uuid.UUID,
        file_info: dict[str, Any],
    ) -> dict[str, Any] | None:
        """
        Match a media file to external metadata using library plugin.

        Args:
            library_guid: Library the file belongs to
            file_info: File information

        Returns:
            Matched metadata or None
        """
        library = await self.get_library(library_guid)
        if not library:
            return None

        plugin = self.get_plugin(library.type)
        if not plugin:
            return None

        return await plugin.match_media(file_info)

    async def create_media_release(
        self,
        media_item_guid: uuid.UUID,
        title: str,
        **kwargs: Any,
    ) -> MediaRelease:
        """Create a media release entry.

        Delegates to the canonical ``MediaService.create_media_release``
        (add + commit + refresh) — behaviourally identical.
        """
        return await self.media.create_media_release(media_item_guid, title, **kwargs)

    async def update_availability_status(
        self,
        item_guid: uuid.UUID,
        status: AvailabilityStatus,
    ) -> MediaItem | None:
        """Update availability status.

        Delegates to the canonical ``MediaService.update_availability_status``.
        """
        return await self.media.update_availability_status(item_guid, status)

    async def rescore_releases(
        self,
        media_item: MediaItem,
        releases: list[MediaRelease],
    ) -> list[MediaRelease]:
        """
        Re-score releases using current scoring rules.

        This should be called when retrieving releases to ensure
        scores reflect current preferences and rules.

        Args:
            media_item: The media item the releases belong to
            releases: List of releases to re-score

        Returns:
            List of releases with updated scores
        """
        if not releases:
            return releases

        # Get the library plugin for this media type
        library_type = (
            media_item.media_type.value
            if hasattr(media_item.media_type, "value")
            else str(media_item.media_type)
        )
        plugin = self.get_plugin(library_type)

        if (
            not plugin
            or not hasattr(plugin, "score_release")
            or not hasattr(plugin, "extract_release_metadata")
        ):
            logger.debug("No scoring plugin available for %s", library_type)
            return releases

        # Load scoring config from settings for this media type
        scoring_preferences: dict[str, Any] | None = None
        try:
            settings_service = SettingsService(self.db)
            config_key = f"scoring.config.{library_type.lower()}"
            scoring_preferences = await settings_service.get(config_key, None)
        except Exception as e:
            logger.warning("Could not load scoring config for %s: %s", library_type, e)

        # Inject allowed_languages from library settings into scoring preferences
        try:
            settings_service = SettingsService(self.db)
            raw_allowed = await settings_service.get(
                f"plugin.{library_type.lower()}.allowed_languages", []
            )
            if isinstance(raw_allowed, list) and raw_allowed:
                if scoring_preferences is None:
                    scoring_preferences = {}
                scoring_preferences.setdefault("allowed_languages", raw_allowed)
        except Exception as e:
            logger.warning(
                "Could not load allowed_languages for %s: %s", library_type, e
            )

        # Inject codec preferences from the requesting user's quality_preferences.
        # These are stored on the User model as quality_preferences JSON and include:
        #   supported_video_codecs, supported_audio_codecs,
        #   codec_match_bonus, codec_mismatch_penalty
        # Only inject if not already present in scoring_preferences.
        # Re-score each release
        updated = False
        for release in releases:
            try:
                # Always re-parse metadata to pick up any parser improvements
                # (e.g. new 4K/UHD synonym support, HDR pattern fixes)
                metadata = await plugin.extract_release_metadata(release.title)
                # Inject publish_date for age-based scoring
                if hasattr(release, "publish_date") and release.publish_date:
                    metadata["publish_date"] = release.publish_date.isoformat()

                # Calculate new score
                new_score = await plugin.score_release(metadata, scoring_preferences)
                new_score_int = int(new_score)

                # Only persist when the score actually changes so pure GETs
                # (detail/releases) don't write to the DB on every request.
                if release.score != new_score_int:
                    release.release_metadata = metadata
                    release.score = new_score_int
                    updated = True

            except Exception as e:
                logger.warning("Error scoring release %s: %s", release.title, e)
                continue

        # Commit changes if any
        if updated:
            try:
                await self.db.commit()
            except Exception as e:
                logger.error("Error committing release score updates: %s", e)
                await self.db.rollback()

        return releases


class LibraryConfigService:
    """Persistence for per-library-type plugin settings (``plugin.<type>.*``).

    Centralizes the ``settings_service.set(...)`` fan-out that the per-type
    config endpoints previously duplicated one key at a time, so adding a new
    per-type setting no longer requires touching every type's update handler.
    """

    def __init__(self, db: AsyncSession):
        self.db = db
        self.settings = SettingsService(db)

    async def read_naming(self, prefix: str, schema: dict[str, Any]) -> dict[str, Any]:
        """Resolve templates and options in one batch, preserving false options."""
        defaults = {**schema.get("defaults", {}), **schema.get("options", {})}
        keys = {key: f"{prefix}.naming.{key}" for key in defaults}
        values = await self.settings.get_many(list(keys.values()))
        return {
            key: value if (value := values.get(setting)) is not None else defaults[key]
            for key, setting in keys.items()
        }

    async def read_type_settings(
        self, prefix: str, defaults: dict[str, Any]
    ) -> dict[str, Any]:
        """Read plugin keys together and prefer the scanner's actual storage row."""
        row = await LibraryService(self.db).get_library_by_type(
            prefix.removeprefix("plugin."), include_disabled=True
        )
        keys = {*defaults, "enable_library", "enabled", "library_path"}
        stored = await self.settings.get_many([f"{prefix}.{key}" for key in keys])
        values = {
            key: value
            if (value := stored.get(f"{prefix}.{key}")) is not None
            else default
            for key, default in defaults.items()
        }
        values["library_path"] = (
            row.path if row is not None else stored.get(f"{prefix}.library_path")
        )
        values["enable_library"] = (
            (row is None or row.enabled)
            and stored.get(f"{prefix}.enabled") is not False
            and stored.get(f"{prefix}.enable_library") is not False
        )
        return values

    async def write_type_settings(
        self, prefix: str, values: dict[str, Any], *, row: Library | None = None
    ) -> None:
        """Persist ``plugin.<prefix>.<key>`` for each non-``None`` value.

        ``None`` values are skipped (partial update semantics), matching the
        ``if update.<field> is not None`` guards the handlers used before.
        """
        if row is None and ("library_path" in values or "enable_library" in values):
            row = await LibraryService(self.db).get_library_by_type(
                prefix.removeprefix("plugin."), include_disabled=True
            )
        updates = {f"{prefix}.{k}": v for k, v in values.items() if v is not None}
        naming = updates.pop(f"{prefix}.naming", None)
        if naming:
            updates.update(
                {
                    f"{prefix}.naming.{key}": value
                    for key, value in naming.items()
                    if value is not None
                }
            )
        enabled = values.get("enable_library")
        path = values.get("library_path")
        if enabled is not None:
            # Permissions still consume the original plugin key.
            updates[f"{prefix}.enabled"] = enabled
        if row is not None and (enabled is not None or path is not None):
            if path is not None:
                row.path = path
            if enabled is not None:
                row.enabled = enabled
            row.updated_at = datetime.now(UTC)
        if values.get("favorite_cleanup") is not None:
            from streamarr.modules.storage.services.favorite_retention import (
                policy_changing,
            )

            await policy_changing(
                self.db, prefix.removeprefix("plugin."), values["favorite_cleanup"]
            )
        if values.get("favorite_optimization") is not None:
            from streamarr.modules.storage.services.favorite_retention import (
                optimization_changing,
            )

            await optimization_changing(
                self.db, prefix.removeprefix("plugin."), values["favorite_optimization"]
            )
        await self.settings.set_many(updates)
