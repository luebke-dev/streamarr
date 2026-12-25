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
    assert storage.read_asset(uid, "poster", asset.name) == art.read_bytes()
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
    assert not local.read_local_metadata(
        folder / "movie.mkv", "MOVIES", root=folder
    ).values
    assert not list(storage.artwork_storage_root().iterdir())


def test_unchanged_artwork_is_not_written_twice(folder, monkeypatch):
    uid = uuid.uuid4()
    poster = folder / "poster.jpg"
    Image.new("RGB", (4, 3)).save(poster)
    url = storage.store_local_artwork(uid, "poster", poster)
    assert url
    with monkeypatch.context() as patch:
        patch.setattr(
            storage.os, "link", lambda *a, **kw: pytest.fail("republished artwork")
        )
        assert storage.store_local_artwork(uid, "poster", poster) == url
    saved = storage.artwork_storage_root() / url.rsplit("/", 1)[-1]
    saved.unlink()
    saved.symlink_to(poster)
    assert storage.store_local_artwork(uid, "poster", poster) is None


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
    assert not local.read_local_metadata(
        folder / "movie.mkv", "MOVIES", root=folder
    ).values


def test_stored_images_require_the_right_owner_kind_and_regular_file(folder):
    uid = uuid.uuid4()
    url = storage.store_upload(uid, "poster", "png", b"fixture")
    name = url.rsplit("/", 1)[-1]
    assert storage.read_asset(uid, "poster", name) == b"fixture"
    for owner, kind, candidate in [
        (uuid.uuid4(), "poster", name),
        (uid, "backdrop", name),
        (uid, "poster", "../" + name),
        (uid, "poster", name + ".txt"),
    ]:
        with pytest.raises(ValueError):
            storage.read_asset(owner, kind, candidate)
    target = storage.artwork_storage_root() / name
    target.unlink()
    source = folder / "elsewhere.png"
    source.write_bytes(b"other image")
    target.symlink_to(source)
    with pytest.raises(OSError):
        storage.read_asset(uid, "poster", name)
    storage.discard_upload(uid, "poster", url)
    assert source.read_bytes() == b"other image"


def test_tv_sidecars_must_belong_to_the_same_library(folder):
    subdir = folder / "season"
    subdir.mkdir()
    nfo = folder / "tvshow.nfo"
    nfo.write_text("<tvshow><title>Only inside the library</title></tvshow>")
    media = subdir / "example.mkv"
    assert local.read_local_metadata(media, "SHOWS", root=subdir).values == {}
    assert local.read_local_metadata(media, "SHOWS", root=folder).source_path == nfo
    assert not local.read_local_metadata(media, "MOVIES", root=folder / "other").values


@pytest.mark.asyncio
async def test_generic_local_provider_cannot_read_arbitrary_identifiers(folder):
    (folder / "movie.nfo").write_text("<movie><title>Fixture</title></movie>")
    provider = local.LocalMetadataProvider()
    path = str(folder / "movie.mkv")
    assert await provider.get_details(path) == {}
    assert (await provider.get_details(path, library_root=folder))["title"] == "Fixture"
