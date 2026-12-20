"""Smart-collection builders.

A *builder* produces ``ExternalRef`` rows for a given ``builder_config``.
Most builders are thin adapters around a ``ListSource``; the special
``library_filter`` builder runs locally against streamarr's MediaItem table.
"""

from streamarr.modules.collections.smart.builders.base import (
    BuildResult,
    SmartCollectionBuilder,
)
from streamarr.modules.collections.smart.builders.library_filter import (
    LIBRARY_FILTER_TYPE,
    LibraryFilterBuilder,
)
from streamarr.modules.collections.smart.builders.list_source import (
    ListSourceBuilder,
)
from streamarr.modules.collections.smart.builders.registry import (
    build_builder,
    builder_types,
)

__all__ = [
    "BuildResult",
    "SmartCollectionBuilder",
    "LibraryFilterBuilder",
    "ListSourceBuilder",
    "LIBRARY_FILTER_TYPE",
    "build_builder",
    "builder_types",
]
