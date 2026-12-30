from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from streamarr.modules.libraries.services.library_post_scan import PostScanEnqueuers, dispatch_post_scan
from streamarr.modules.libraries.services.library_scanner import LibraryReconcileResult


@pytest.mark.asyncio
async def test_post_scan_reuses_existing_pipelines_and_library_options():
    library = SimpleNamespace(
        type="MOVIES",
        settings={
            "options": {
                "metadata_providers": ["local", "tmdb"],
                "subtitle_download_enabled": True,
                "subtitle_languages": ["de", "en"],
                "trickplay_enabled": True,
            }
        },
    )
    result = LibraryReconcileResult(
        probe_file_guids=["file-1", "file-1"],
        media_item_guids=["item-1", "item-1"],
        search_item_guids={"item-1"},
    )
    enqueuers = PostScanEnqueuers(
        probe=AsyncMock(),
        metadata=AsyncMock(),
        subtitles=AsyncMock(),
        search_index=AsyncMock(),
    )

    counts = await dispatch_post_scan(library, result, enqueuers)

    assert counts == {
        "probes": 1,
        # Nothing was added, so there is nothing new to identify.
        "identify": 0,
        "metadata": 1,
        "subtitles": 1,
        "search": 1,
    }
    enqueuers.probe.assert_awaited_once_with("file-1")
    enqueuers.metadata.assert_awaited_once_with("item-1")
    enqueuers.subtitles.assert_awaited_once_with("item-1", ["de", "en"])
    enqueuers.search_index.assert_awaited_once_with(["item-1"])


@pytest.mark.asyncio
async def test_multiple_episodes_update_the_show_once_and_keep_episode_metadata_jobs():
    library = SimpleNamespace(type="SHOWS", settings={"options": {"metadata_providers": ["tmdb"]}})
    result = LibraryReconcileResult(
        media_item_guids=["episode-1", "episode-2"],
        search_item_guids={"show-1", "season-1", "episode-1", "episode-2"},
    )
    index, metadata = AsyncMock(), AsyncMock()
    counts = await dispatch_post_scan(
        library, result, PostScanEnqueuers(search_index=index, metadata=metadata)
    )
    assert counts["search"] == 1
    index.assert_awaited_once_with(["episode-1", "episode-2", "season-1", "show-1"])
    assert [call.args[0] for call in metadata.await_args_list] == ["episode-1", "episode-2"]


@pytest.mark.asyncio
async def test_game_scan_indexes_unique_ids_in_bounded_batches_without_igdb():
    library = SimpleNamespace(type="GAMES", settings={"options": {"metadata_providers": []}})
    guids = {f"game-{n}" for n in range(1001)}
    result = LibraryReconcileResult(added=1001, search_item_guids=guids)
    index = AsyncMock()
    counts = await dispatch_post_scan(library, result, PostScanEnqueuers(search_index=index))
    batches = [call.args[0] for call in index.await_args_list]
    assert counts["search"] == 3
    assert [len(batch) for batch in batches] == [500, 500, 1]
    assert [guid for batch in batches for guid in batch] == sorted(guids)


@pytest.mark.asyncio
async def test_post_scan_honours_disabled_processing_options():
    library = SimpleNamespace(
        type="MOVIES",
        settings={"options": {"trickplay_enabled": False}},
    )
    result = LibraryReconcileResult(
        probe_file_guids=["file-1"], media_item_guids=["item-1"]
    )
    enqueuers = PostScanEnqueuers(
        metadata=AsyncMock(), subtitles=AsyncMock()
    )

    await dispatch_post_scan(library, result, enqueuers)

    enqueuers.metadata.assert_not_awaited()
    enqueuers.subtitles.assert_not_awaited()
