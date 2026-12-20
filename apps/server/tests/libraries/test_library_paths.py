from types import SimpleNamespace

from streamarr.modules.libraries.services.library_paths import (
    library_processing_options,
    library_root_paths,
    parse_library_settings,
)


async def test_library_roots_are_canonical_and_deduplicated(tmp_path):
    primary = tmp_path / "movies"
    secondary = tmp_path / "archive"
    library = SimpleNamespace(
        path=str(primary),
        settings={
            "media_folders": [str(primary / "."), str(secondary), str(secondary)]
        },
    )

    assert await library_root_paths(library) == [str(primary), str(secondary)]


def test_library_options_support_json_settings():
    library = SimpleNamespace(
        path="/library/movies",
        settings='{"options":{"trickplay_enabled":false}}',
    )

    assert parse_library_settings(library.settings)["options"]
    assert library_processing_options(library) == {"trickplay_enabled": False}


async def test_storage_roots_are_batched_and_empty_settings_stay_disabled(tmp_path):
    from unittest.mock import AsyncMock

    from streamarr.infrastructure.storage.roots import (
        configured_paths,
        get_allowed_roots,
    )

    font = tmp_path / "fonts" / "sample.ttf"
    service = SimpleNamespace(
        get_many=AsyncMock(
            return_value={
                "downloads.path": "",
                "plugin.books.library_path": str(tmp_path / "books"),
                "subtitles.fallback_font_path": str(font),
            }
        )
    )
    paths = await configured_paths(service)
    service.get_many.assert_awaited_once()
    assert "downloads" not in paths
    assert paths["music_library"] == "/library/music"
    roots = await get_allowed_roots(service)
    assert tmp_path / "books" in roots
    assert font.parent in roots
    assert all(str(root) != "/downloads" for root in roots)


async def test_file_stats_use_one_background_scan_per_library(tmp_path, monkeypatch):
    from pathlib import Path
    from threading import get_ident

    from streamarr.modules.libraries.types.books import BookLibraryPlugin
    from streamarr.modules.libraries.types.games import GameLibraryPlugin
    from streamarr.modules.libraries.types.movies import MovieLibraryPlugin
    from streamarr.modules.libraries.types.music import MusicLibraryPlugin
    from streamarr.modules.libraries.types.shows import ShowLibraryPlugin

    base = tmp_path / "group" / "collection"
    base.mkdir(parents=True)
    (base / "ignored.txt").write_bytes(b"something else")
    (base / "episode.MKV").write_bytes(b"one")
    (base / "game.z64").write_bytes(b"game")
    (base / "song.flac").write_bytes(b"album")
    (base / "title.epub").write_bytes(b"ebook")
    (base / "title.m4b").write_bytes(b"audio")
    caller = get_ident()
    scans = []
    rglob = Path.rglob

    def track_thread(*args, **kwargs):
        scans.append(get_ident())
        return rglob(*args, **kwargs)

    monkeypatch.setattr(Path, "rglob", track_thread)
    for plugin in (
        BookLibraryPlugin(),
        GameLibraryPlugin(),
        MovieLibraryPlugin(),
        MusicLibraryPlugin(),
        ShowLibraryPlugin(),
    ):
        stats = await plugin.get_library_stats(str(tmp_path))
        if isinstance(plugin, BookLibraryPlugin):
            assert stats["ebook_count"] >= 1
            assert stats["audiobook_count"] >= 1
            assert (
                stats["ebook_count"] + stats["audiobook_count"] == stats["file_count"]
            )
        if isinstance(plugin, ShowLibraryPlugin):
            assert stats["show_count"] == 1
        if isinstance(plugin, MusicLibraryPlugin):
            assert stats["artist_count"] == stats["album_count"] == 1
        if isinstance(plugin, (ShowLibraryPlugin, MovieLibraryPlugin)):
            assert stats["file_types"] == {".mkv": 1}
            assert stats["total_size"] == 3
        if isinstance(plugin, GameLibraryPlugin):
            assert stats["file_types"] == {".z64": 1}
            assert stats["total_size"] == 4
    assert len(scans) == 5
    assert caller not in scans
