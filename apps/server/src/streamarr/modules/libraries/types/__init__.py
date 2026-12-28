"""Stateless library implementations shared by API and worker processes."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from streamarr.modules.libraries.types.base import LibraryBase
from streamarr.modules.libraries.types.categories import plugin_key_for

_libraries: Mapping[str, LibraryBase] = {}
_owners: dict[str, str] = {}


def register_libraries(*plugins: LibraryBase) -> None:
    """Bind the concrete implementations once, at application startup."""
    global _libraries, _owners
    if _libraries:
        raise RuntimeError("Libraries already registered")
    libraries: dict[str, LibraryBase] = {}
    owners: dict[str, str] = {}
    for plugin in plugins:
        kind = plugin.get_library_type()
        if kind in libraries:
            raise ValueError(f"Duplicate library type {kind}")
        libraries[kind] = plugin
        for item in plugin.get_media_item_types():
            name = item["name"]
            if name in owners:
                raise ValueError(f"Duplicate library owner for {name}")
            owners[name] = kind
    _libraries = MappingProxyType(libraries)
    _owners = owners


def get_registered_plugins() -> Mapping[str, LibraryBase]:
    if not _libraries:
        raise RuntimeError("Import streamarr.runtime.registry before using libraries")
    return _libraries


def get_plugin_instance(library_type: str) -> LibraryBase | None:
    return get_registered_plugins().get(library_type.upper())


def get_plugin_for_media_type(media_type: str) -> LibraryBase | None:
    """Resolve children such as episodes and tracks to their parent plugin."""
    return get_plugin_instance(plugin_key_for(media_type))


def get_all_media_item_types() -> list[str]:
    get_registered_plugins()
    return list(_owners)


def get_available_media_types() -> list[str]:
    return list(get_registered_plugins())


def get_media_item_types_for_library(library_type: str) -> list[dict[str, Any]]:
    plugin = get_plugin_instance(library_type)
    return plugin.get_media_item_types() if plugin else []


def get_library_type_for_media_item_type(media_type: str) -> str | None:
    get_registered_plugins()
    return _owners.get(media_type.upper())
