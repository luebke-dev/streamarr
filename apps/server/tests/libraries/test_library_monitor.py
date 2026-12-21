"""A slow library mount must not stop task consumption or transcode recovery."""

import asyncio
import threading
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from streamarr.modules.libraries import tasks
from streamarr.modules.libraries.jobs import library_monitor as monitor


async def test_monitor_matches_roots_and_children_but_not_sibling_prefixes(tmp_path):
    movies = tmp_path / "movies"
    archive = tmp_path / "movies-old"
    nested = movies / "new"
    nested.mkdir(parents=True)
    archive.mkdir()
    existing = archive / "existing.mp4"
    existing.write_bytes(b"fixture")
    roots = {
        "movies": [str(movies)],
        "archive": [str(archive)],
        "shared": [str(movies)],
    }
    async with monitor._watching(roots) as (observer, handlers):
        # A playback read must not schedule an import. Only mutating events count.
        assert existing.read_bytes() == b"fixture"
        (nested / "new.mp4").write_bytes(b"part")
        for guid in ("movies", "shared"):
            assert await asyncio.to_thread(handlers[guid].pending.wait, 4)
        assert not handlers["archive"].pending.is_set()
        existing.rename(archive / "renamed.mp4")
        assert await asyncio.to_thread(handlers["archive"].pending.wait, 4)
    assert not observer.is_alive()


async def test_unchanged_roots_keep_one_observer_and_one_scan_per_batch(monkeypatch):
    roots = {"movies": ["/a", "/b"]}
    handler = monitor._LibraryChanges()
    for _ in range(50):
        handler.pending.set()

    @asynccontextmanager
    async def watching(_roots):
        yield SimpleNamespace(is_alive=lambda: True, emitters=()), {"movies": handler}

    configured = AsyncMock(side_effect=[roots, roots, {}])
    enqueue = AsyncMock()
    monkeypatch.setattr(monitor, "_configured_roots", configured)
    monkeypatch.setattr(monitor, "_watching", watching)
    monkeypatch.setattr(monitor, "_BATCH_SECONDS", 0)
    monkeypatch.setattr(monitor, "_REFRESH_SECONDS", 0)
    monkeypatch.setattr(tasks.scan_changed_library, "kiq", enqueue)

    await asyncio.wait_for(monitor._monitor_roots(roots), timeout=1)
    assert configured.await_count == 3
    enqueue.assert_awaited_once_with("movies")


@pytest.mark.parametrize("fail", [False, True])
async def test_slow_setup_does_not_block_loop_or_leak_threads(monkeypatch, fail):
    started = asyncio.Event()
    release = threading.Event()
    calls = []
    loop = asyncio.get_running_loop()
    main_thread = threading.get_ident()

    class SlowObserver:
        def schedule(self, *_args, **_kwargs):
            pass

        def start(self):
            assert threading.get_ident() != main_thread
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
            calls.append("registered")
            if fail:
                raise OSError("mount unavailable")

        def stop(self):
            assert threading.get_ident() != main_thread
            calls.append("stop")

        def is_alive(self):
            return not fail

        def join(self):
            calls.append("join")

    monkeypatch.setattr(monitor, "Observer", SlowObserver)

    async def run():
        async with monitor._watching({"shows": ["/media"]}):
            pytest.fail("unexpectedly entered monitor")

    job = asyncio.create_task(run())
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        if not fail:
            job.cancel()
            await asyncio.sleep(0)
        assert not calls
    finally:
        release.set()
    with pytest.raises(OSError if fail else asyncio.CancelledError):
        await asyncio.wait_for(job, timeout=2)
    assert calls == (["registered", "stop"] if fail else ["registered", "stop", "join"])
