"""Worker-process filesystem monitor that only triggers canonical scans."""

from __future__ import annotations

import asyncio
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from watchdog.events import (
    DirCreatedEvent,
    DirDeletedEvent,
    DirMovedEvent,
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import worker_task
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


# Opening files for playback and scanning must never trigger another scan.
_WRITES = (
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    DirCreatedEvent,
    DirDeletedEvent,
    DirMovedEvent,
)
_BATCH_SECONDS = 1.5
_REFRESH_SECONDS = 300


class _LibraryChanges(FileSystemEventHandler):
    """One flag per library, even when a whole tree is moved into several roots."""

    def __init__(self) -> None:
        super().__init__()
        self.pending = threading.Event()

    def on_any_event(self, event) -> None:
        self.pending.set()


def _stop_observer(observer) -> None:
    observer.stop()
    if observer.is_alive():
        observer.join()


@asynccontextmanager
async def _watching(roots: dict[str, list[str]]):
    observer = Observer()
    handlers = {guid: _LibraryChanges() for guid in roots}
    for guid, paths in roots.items():
        for path in paths:
            observer.schedule(
                handlers[guid], path, recursive=True, event_filter=_WRITES
            )

    # Recursive registration can take seconds on network storage. Keep Redis
    # heartbeats running and never stop a half-started observer on cancellation.
    start = asyncio.create_task(asyncio.to_thread(observer.start))
    try:
        await asyncio.shield(start)
        yield observer, handlers
    finally:
        await asyncio.gather(start, return_exceptions=True)
        await asyncio.to_thread(_stop_observer, observer)


async def _monitor_roots(roots: dict[str, list[str]]) -> None:
    loop = asyncio.get_running_loop()
    async with _watching(roots) as (observer, handlers):
        refresh_at = loop.time() + _REFRESH_SECONDS
        while observer.is_alive() and all(t.is_alive() for t in observer.emitters):
            await asyncio.sleep(_BATCH_SECONDS)
            for guid, handler in handlers.items():
                if handler.pending.is_set():
                    handler.pending.clear()
                    await worker_task("scan_changed_library").kiq(guid)
            if loop.time() >= refresh_at:
                if await _configured_roots() != roots:
                    return
                refresh_at = loop.time() + _REFRESH_SECONDS


async def monitor_library_changes() -> None:
    """Keep live watches until the configured roots change or a watch dies."""
    while True:
        try:
            roots = await _configured_roots()
            if any(roots.values()):
                await _monitor_roots(roots)
            else:
                await asyncio.sleep(30)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning(
                "Realtime library monitor failed; scheduled scan remains active",
                exc_info=True,
            )
            await asyncio.sleep(10)
