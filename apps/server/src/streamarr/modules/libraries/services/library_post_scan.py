"""Dispatch existing background capabilities after a library reconciliation."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from itertools import batched

from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.infrastructure.search.catalog import INDEX_BATCH_SIZE
from streamarr.modules.libraries.services.library_paths import (
    library_processing_options,
)
from streamarr.modules.libraries.services.library_scanner import LibraryReconcileResult

Enqueue = Callable[..., Awaitable[object]]


@dataclass(slots=True)
class PostScanEnqueuers:
    probe: Enqueue | None = None
    identify: Enqueue | None = None
    metadata: Enqueue | None = None
    subtitles: Enqueue | None = None
    search_index: Enqueue | None = None


async def dispatch_post_scan(
    library,
    result: LibraryReconcileResult,
    enqueuers: PostScanEnqueuers | None = None,
) -> dict[str, int]:
    """Fan out idempotent work according to the library's existing options."""
    if enqueuers is None:
        enqueuers = PostScanEnqueuers(
            probe=worker_task("probe_media_file").kiq,
            identify=worker_task("identify_scanned_media").kiq,
            metadata=worker_task("refresh_media_item_metadata").kiq,
            subtitles=worker_task("download_missing_subtitles").kiq,
            search_index=worker_task("streamarr.workers.search_index_worker:reindex_media_item").kiq,
        )
    options = library_processing_options(library)
    video_or_audio = library.type in {"MOVIES", "SHOWS", "MUSIC", "AUDIOBOOKS"}
    counts = {"probes": 0, "identify": 0, "metadata": 0, "subtitles": 0, "search": 0}

    if video_or_audio and enqueuers.probe:
        for file_guid in dict.fromkeys(result.probe_file_guids):
            await enqueuers.probe(file_guid)
            counts["probes"] += 1

    changed = list(dict.fromkeys(result.media_item_guids))
    games = library.type == "GAMES"
    providers = options.get("metadata_providers", ["igdb"] if games else []) or []
    if result.added and providers and enqueuers.identify:
        if games:
            # One batch resolves competing regional names together, and fills
            # metadata in the same pass. No individual lookups or TMDB scan.
            if changed and "igdb" in providers:
                await enqueuers.identify(game_ids=changed)
                counts["identify"] = 1
        else:
            await enqueuers.identify()
            counts["identify"] = 1

    if enqueuers.search_index:
        for batch in batched(sorted(result.search_item_guids), INDEX_BATCH_SIZE, strict=False):
            await enqueuers.search_index(list(batch))
            counts["search"] += 1

    for item_guid in changed:
        if not games and providers and enqueuers.metadata:
            await enqueuers.metadata(item_guid)
            counts["metadata"] += 1
        if options.get("subtitle_download_enabled") and enqueuers.subtitles:
            await enqueuers.subtitles(item_guid, options.get("subtitle_languages") or [])
            counts["subtitles"] += 1

    return counts
