"""Imported sidecars stay inside the library entry and have bounded, verified content."""

import os
import uuid

import pytest
from PIL import Image

from streamarr.modules.artwork.services import artwork_storage as storage
from streamarr.modules.metadata.providers import local


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("STREAMARR_ARTWORK_DIR", str(tmp_path / "cache"))
    root = tmp_path / "movies"
    root.mkdir()
    return root


def test_local_cover_stores_only_verified_bytes_and_uses_actual_format(folder):
    uid = uuid.uuid4()
    art = folder / "poster.jpg"
    Image.new("RGB", (4, 3)).save(art, format="PNG")
    url = storage.store_local_artwork(uid, "poster", art)
    assert url.endswith(".png")
    asset = storage.artwork_storage_root() / url.split("/")[-1]
    assert asset.read_bytes() == art.read_bytes()
    stamp = art.stat()
    Image.new("RGB", (4, 3), "red").save(art, format="PNG")
    os.utime(art, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert storage.store_local_artwork(uid, "poster", art) != url


@pytest.mark.parametrize("kind", ["file", "parent"])
def test_scanner_ignores_linked_artwork_and_nfo(folder, kind):
    other = folder.parent / "other"
    other.mkdir()
    Image.new("RGB", (1, 1)).save(other / "poster.jpg")
    (other / "movie.nfo").write_text("<movie><title>unrelated</title></movie>")
    if kind == "parent":
        (folder / "entry").symlink_to(other, target_is_directory=True)
        folder /= "entry"
    else:
        for path in other.iterdir():
            (folder / path.name).symlink_to(path)
    assert (
        storage.store_local_artwork(uuid.uuid4(), "poster", folder / "poster.jpg")
        is None
    )
    assert not local.read_local_metadata(folder / "movie.mkv", "MOVIES").values
    assert not list(storage.artwork_storage_root().iterdir())


def test_large_malformed_and_nonregular_sidecars_are_skipped(folder, monkeypatch):
    uid = uuid.uuid4()
    poster = folder / "poster.jpg"
    poster.write_text("invalid image")
    assert storage.store_local_artwork(uid, "poster", poster) is None
    Image.new("RGB", (4, 3)).save(poster)
    monkeypatch.setattr(storage, "_MAX_IMAGE_BYTES", poster.stat().st_size - 1)
    assert storage.store_local_artwork(uid, "poster", poster) is None
    poster.unlink()
    os.mkfifo(poster)
    assert storage.store_local_artwork(uid, "poster", poster) is None
    assert not list(storage.artwork_storage_root().iterdir())
    (folder / "movie.nfo").write_text("<movie><title>Example</title></movie>")
    monkeypatch.setattr(local, "_MAX_NFO_BYTES", 12)
    assert not local.read_local_metadata(folder / "movie.mkv", "MOVIES").values
