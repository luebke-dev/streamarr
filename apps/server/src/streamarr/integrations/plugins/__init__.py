"""Compatibility facade for the legacy plugin registry namespace."""

from streamarr.integrations.plugins.registry import (
    get_plugin_class,
    get_registered_plugins,
    get_registry,
)

__all__ = ["get_plugin_class", "get_registry", "get_registered_plugins"]
