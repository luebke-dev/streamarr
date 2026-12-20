"""Worker-process filesystem monitor that only triggers canonical scans."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from watchfiles import awatch

from streamarr.core.database import sessionmanager
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.libraries.services.library_paths import library_root_paths
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)


async def _configured_roots() -> dict[str, list[str]]:
    async with sessionmanager.session() as db:
        enabled = bool(
            await SettingsService(db).get("automation.realtime_library_monitor", True)
        )
        if not enabled:
            return {}
        libraries = await LibraryService(db).list_libraries(enabled_only=True)
        roots = {
            str(library.guid): await library_root_paths(library)
            for library in libraries
        }
    return await asyncio.to_thread(_existing_roots, roots)


def _existing_roots(roots: dict[str, list[str]]) -> dict[str, list[str]]:
    return {
        guid: [root for root in paths if Path(root).is_dir()]
        for guid, paths in roots.items()
    }


def _affected_libraries(roots_by_library, changes) -> set[str]:
    paths = [Path(path).resolve(strict=False) for _, path in changes]
    return {
        guid
        for guid, roots in roots_by_library.items()
        if any(path.is_relative_to(root) for root in roots for path in paths)
    }


async def monitor_library_changes() -> None:
    """Watch roots in batches; errors simply fall back to scheduled scans."""
    while True:
        try:
            roots_by_library = await _configured_roots()
            watched_roots = sorted(
                {root for roots in roots_by_library.values() for root in roots}
            )
            if not watched_roots:
                await asyncio.sleep(30)
                continue
            async for changes in awatch(
                *watched_roots,
                debounce=1500,
                step=300,
                recursive=True,
                rust_timeout=300_000,
                yield_on_timeout=True,
            ):
                # Periodically rebuild the watcher so library/settings changes
                # take effect without restarting the worker.
                if not changes:
                    break
                affected = await asyncio.to_thread(
                    _affected_libraries, roots_by_library, changes
                )
                if affected:
                    from streamarr.modules.libraries.tasks import scan_changed_library

                    for library_guid in affected:
                        await scan_changed_library.kiq(library_guid)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning(
                "Realtime library monitor failed; scheduled scan remains active",
                exc_info=True,
            )
            await asyncio.sleep(10)
