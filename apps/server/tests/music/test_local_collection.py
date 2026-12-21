"""Scan real and untagged audio into the same library used by the player."""

import asyncio
import shutil
import subprocess
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.libraries.services.library_scanner import LibraryScanner
from streamarr.modules.libraries.types.music import MusicLibraryPlugin
from streamarr.modules.media.models.genre import Genre
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.music.services.local_lyrics import local_lyrics
from streamarr.modules.playback.services.availability import check_availability
from streamarr.shared.extra_data import load_extra_data


pytestmark = pytest.mark.usefixtures("media_runner")


async def collection(db, root):
    now = datetime.now(UTC)
    library = Library(
        name="Music",
        type="MUSIC",
        plugin_id="music",
        path=str(root),
        enabled=True,
        created_at=now,
        updated_at=now,
    )
    db.add(library)
    await db.flush()
    return library


async def scan(db, library):
    entries = await MusicLibraryPlugin().scan_library(library.path)
    return await LibraryScanner(db).reconcile(library, entries)


async def items(db, kind):
    return list(await db.scalars(select(MediaItem).where(MediaItem.media_type == kind)))


@pytest.mark.asyncio
async def test_disc_positions_survive_scan_and_repair_collapsed_tracks(
    db_session, tmp_path
):
    library = await collection(db_session, tmp_path)
    root = tmp_path / "Artist" / "Album"
    (root / "CD 2").mkdir(parents=True)
    files = [
        root / "01 - First.mp3",
        root / "02 - Second.mp3",
        root / "CD 2" / "01 - Third.mp3",
        root / "2-02 - Fourth.mp3",
    ]
    for path in files:
        path.write_bytes(b"untagged")
    # Old versions treated the first track on every disc as the same song.
    artist = MediaItem(media_type=MediaType.ARTISTS, title="Artist")
    album = MediaItem(media_type=MediaType.ALBUMS, parent=artist, title="Album")
    first = MediaItem(
        media_type=MediaType.SONGS, title="First", parent=album, sequence_number=1
    )
    db_session.add(first)
    await db_session.flush()
    for path in files[::2]:
        db_session.add(MediaFile(file_path=str(path), media_item_guid=first.guid))
    await db_session.flush()

    await scan(db_session, library)
    again = await scan(db_session, library)
    assert again.added == again.removed == again.updated == 0
    tracks = await LibraryService(db_session).get_children(album.guid)
    assert [
        (load_extra_data(t)["disc_number"], t.sequence_number, t.title) for t in tracks
    ] == [(1, 1, "First"), (1, 2, "Second"), (2, 1, "Third"), (2, 2, "Fourth")]
    assert tracks[0].guid == first.guid
    assert [t.files[0].file_path for t in tracks] == [str(path) for path in files]
    assert all(t.availability_status == AvailabilityStatus.AVAILABLE for t in tracks)
    files[2].unlink()
    assert (await scan(db_session, library)).removed == 1
    assert first.availability_status == AvailabilityStatus.AVAILABLE
    assert tracks[2].availability_status == AvailabilityStatus.UNKNOWN


@pytest.mark.asyncio
async def test_same_track_numbers_and_non_latin_artists_do_not_collide(
    db_session, tmp_path
):
    library = await collection(db_session, tmp_path)
    for name in ("アーティスト", "小乐团"):
        directory = tmp_path / name / "Live"
        directory.mkdir(parents=True)
        for title in ("01 - Intro", "01 - Alternative", "1979"):
            (directory / f"{title}.flac").write_bytes(b"audio")
    await scan(db_session, library)
    assert len(await items(db_session, MediaType.ARTISTS)) == 2
    albums = await items(db_session, MediaType.ALBUMS)
    assert len(albums) == 2
    for album in albums:
        children = await LibraryService(db_session).get_children(album.guid)
        assert [t.title for t in children] == ["Alternative", "Intro", "1979"]
        assert children[-1].sequence_number is None


@pytest.mark.asyncio
@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg"
)
async def test_tags_and_file_probe_used_once_across_compilation_and_rescan(
    db_session, tmp_path, monkeypatch
):
    library = await collection(db_session, tmp_path)
    for i, codec in enumerate(["flac", "mp3"], 1):
        await asyncio.to_thread(
            subprocess.run,
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={330 * i}:duration=0.25",
                "-metadata",
                f"artist=Artist {i}",
                "-metadata",
                "album_artist=Ensemble",
                "-metadata",
                f"title=Song {i}",
                "-metadata",
                "album=Sampler",
                "-metadata",
                f"lyrics=Test line {i}",
                "-metadata",
                "genre=Electronic; House",
                "-metadata",
                f"track={i}/10",
                "-metadata",
                "disc=2/3",
                "-metadata",
                "date=2022",
                str(tmp_path / f"random{i}.{codec}"),
            ],
            check=True,
        )
    result = await scan(db_session, library)
    assert result.probe_file_guids == []
    assert [a.title for a in await items(db_session, MediaType.ARTISTS)] == ["Ensemble"]
    (album,) = await items(db_session, MediaType.ALBUMS)
    assert album.title == "Sampler"
    assert album.release_date.year == 2022
    for guid in (album.guid, album.parent_guid):
        genres = (
            select(Genre.name)
            .select_from(MediaItem)
            .join(MediaItem.genres)
            .where(MediaItem.guid == guid)
        )
        assert set(await db_session.scalars(genres)) == {"Electronic", "House"}
    tracks = await LibraryService(db_session).get_children(album.guid)
    assert [(t.sequence_number, t.title) for t in tracks] == [
        (1, "Song 1"),
        (2, "Song 2"),
    ]
    for i, t in enumerate(tracks, 1):
        data = load_extra_data(t)
        assert data["artist"] == f"Artist {i}"
        assert data["disc_number"] == 2
        assert data["duration_ms"] > 200
        assert t.files[0].duration > 0.2
        assert t.files[0].codec in ("flac", "mp3")
        assert (await check_availability(db_session, t, t.guid)).status == "available"
    monkeypatch.setattr(
        "asyncio.create_subprocess_exec", lambda *_a, **_kw: pytest.fail("re-probed")
    )
    for i, track in enumerate(tracks, 1):
        assert "lyrics" not in load_extra_data(track)
        assert await local_lyrics(db_session, track.guid) == {
            "lyrics": f"Test line {i}",
            "source": "embedded",
            "synced": False,
        }
    again = await scan(db_session, library)
    assert not again.media_item_guids and not again.probe_file_guids
    assert len(await items(db_session, MediaType.SONGS)) == 2


@pytest.mark.asyncio
@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg"
)
@pytest.mark.parametrize("codec", ["flac", "mp3"])
async def test_album_reuses_attached_cover_on_all_tracks(
    db_session, tmp_path, monkeypatch, codec
):
    import json
    from unittest.mock import AsyncMock

    from streamarr.modules.computing.services.media_probe import extract_cover

    root = tmp_path / "music"
    covers = tmp_path / "covers"
    monkeypatch.setenv("STREAMARR_ARTWORK_DIR", str(covers))
    library = await collection(db_session, root)
    folder = root / "The Artists" / "Album"
    folder.mkdir(parents=True)
    for position in range(1, 4):
        args = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.25"]
        if position != 1:
            args.extend(
                [
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=red:s=64x64:d=0.1",
                    "-map",
                    "0:a",
                    "-map",
                    "1:v",
                    "-frames:v",
                    "1",
                    "-c:v",
                    "png",
                    "-threads:v",
                    "1",
                    "-disposition:v",
                    "attached_pic",
                    "-metadata:s:v",
                    "comment=Cover (front)",
                ]
            )
        await asyncio.to_thread(
            subprocess.run,
            [*args, str(folder / f"0{position} - Track {position}.{codec}")],
            check=True,
        )

    read_cover = AsyncMock(wraps=extract_cover)
    monkeypatch.setattr(
        "streamarr.modules.libraries.services.music_collection.extract_cover",
        read_cover,
    )
    await scan(db_session, library)
    (album,) = await items(db_session, MediaType.ALBUMS)
    (artist,) = await items(db_session, MediaType.ARTISTS)
    assert album.poster_path and "-poster-embedded-" in album.poster_path
    assert album.poster_path == artist.poster_path
    (image,) = list(covers.glob("*.png"))
    assert image.read_bytes().startswith(b"\x89PNG")
    children = await LibraryService(db_session).get_children(album.guid)
    assert len(children) == 3
    assert all(song.poster_path == album.poster_path for song in children)
    assert all(
        not json.loads(song.files[0].probe_data)["video_streams"] for song in children
    )
    await scan(db_session, library)
    read_cover.assert_awaited_once()

    # A folder cover takes over, including on tracks whose old album image
    # would otherwise now be served at a stale, unregistered URL.
    shutil.copyfile(image, folder / "cover.png")
    await scan(db_session, library)
    assert "-poster-local-" in album.poster_path
    assert all(song.poster_path == album.poster_path for song in children)
    read_cover.assert_awaited_once()
