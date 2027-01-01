"""Delivery validation shared by direct file and folder imports."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from streamarr.modules.downloads.services import import_files
from streamarr.modules.downloads.services.import_files import (
    completed_files,
    is_valid_media_file,
)
from streamarr.modules.libraries.types.video_helpers import is_import_video


@pytest.mark.parametrize("kind", ["MOVIES", "EPISODES"])
async def test_video_imports_use_scanner_formats_and_reject_samples(kind, tmp_path):
    from streamarr.modules.libraries.types.video_helpers import VIDEO_EXTENSIONS
    from streamarr.modules.media.services.media import MediaService

    videos = {tmp_path / f"clip{ext.upper()}" for ext in VIDEO_EXTENSIONS}
    ignored = {tmp_path / "clip.sample.m4v", tmp_path / "notes.txt"}
    for path in videos | ignored:
        path.write_bytes(b"fixture")
        assert is_import_video(path) == (path in videos)
        assert MediaService.is_valid_video_file(path) == (path in videos)
        assert await completed_files(path, kind, []) == (
            [path] if path in videos else []
        )
    assert set(await completed_files(tmp_path, kind, [])) == videos
    assert await completed_files(tmp_path, kind, ["clip.WEBM"]) == [
        tmp_path / "clip.WEBM"
    ]


@pytest.mark.parametrize(
    "extension", ["mkv", "mp4", "avi", "mov", "wmv", "mpg", "mpeg", "flv"]
)
def test_accept_video_formats(tmp_path, extension):
    path = tmp_path / f"Film.{extension}"
    path.touch()
    assert is_valid_media_file(path, "MOVIES")
    assert is_valid_media_file(path, "SHOWS")
    assert not is_valid_media_file(path, "MUSIC")


@pytest.mark.parametrize(
    "name",
    [
        "Sample.mkv",
        "movie.sample.mkv",
        "sample-movie.mkv",
        "notes.txt",
        "movie.nfo",
        "movie.srt",
    ],
)
def test_exclude_sidecars_and_samples(tmp_path, name):
    path = tmp_path / name
    path.touch()
    assert not is_import_video(path)
    assert not is_valid_media_file(path, "SHOWS")
    assert not is_valid_media_file(path, "MOVIES")


@pytest.mark.parametrize(
    "extension", ["mp3", "FLAC", "m4a", "aac", "ogg", "opus", "wav", "wma"]
)
async def test_music_extensions_are_routed_by_media_type(tmp_path, extension):
    path = tmp_path / f"Track.{extension}"
    path.touch()
    assert is_valid_media_file(path, "MUSIC")
    assert not is_valid_media_file(path, "MOVIES")
    assert await completed_files(path, "SONGS", []) == [path]


@pytest.mark.parametrize(
    ("library", "name"), [("MUSIC", "x.mp3"), ("MOVIES", "x.mkv"), ("BOOKS", "x.epub")]
)
def test_reject_missing_paths_directories_and_notes(tmp_path, library, name):
    path = tmp_path / name
    assert not is_valid_media_file(path, library)
    path.mkdir()
    assert not is_valid_media_file(path, library)
    notes = tmp_path / "release.txt"
    notes.touch()
    assert not is_valid_media_file(notes, library)


@pytest.mark.parametrize(
    ("kind", "name"),
    [("SONGS", "song.flac"), ("BOOKS", "title.epub"), ("GAMES", "file.n64")],
)
async def test_manifest_visits_only_reported_regular_files(
    tmp_path, monkeypatch, kind, name
):

    monkeypatch.setattr(import_files, "MOUNT_RETRY_DELAYS", ())
    root = tmp_path / "package"
    disc = root / "Disc 1"
    disc.mkdir(parents=True)
    file = disc / name
    file.touch()
    (root / "alias").symlink_to(disc, target_is_directory=True)
    (root / name).symlink_to(file)
    (root / ("other-" + name)).touch()
    (root / ("dir-" + name)).mkdir()

    def unexpected_scan(*_args):
        pytest.fail("A manifest should not trigger a recursive directory walk")

    monkeypatch.setattr(Path, "rglob", unexpected_scan)
    receipt = [
        f"Disc 1/{name}",
        name,
        f"alias/{name}",
        f"dir-{name}",
        f"missing-{name}",
        "../" + name,
        str(file),
    ]
    assert await completed_files(root, kind, receipt) == [file]
    assert await completed_files(root, kind, receipt[1:]) == []


async def test_reject_symlink_delivery_even_without_a_manifest(tmp_path, monkeypatch):

    monkeypatch.setattr(import_files, "MOUNT_RETRY_DELAYS", ())
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "test.mp4").touch()
    alias = tmp_path / "alias"
    alias.symlink_to(folder, target_is_directory=True)
    assert await completed_files(alias, "MOVIES", None) == []


async def test_folder_can_become_available_after_the_first_probe(tmp_path, monkeypatch):
    monkeypatch.setattr(import_files, "MOUNT_RETRY_DELAYS", (0,))
    folder = tmp_path / "delivery"
    file = folder / "test.mkv"

    probe = Mock(side_effect=([], [file]))
    assert await import_files.wait_for_mount(probe) == [file]
    assert probe.call_count == 2
