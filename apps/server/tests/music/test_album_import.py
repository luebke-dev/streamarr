"""Import verified tracks without replacing other discs, albums or files."""

import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

from streamarr.modules.libraries.types.music import MusicLibraryPlugin
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.probing import MediaFileService
from streamarr.modules.settings.services.store import SettingsService
from tests.music.test_local_collection import collection

requires_probe = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg"
)


def audio(path, title, disc, *, artist="Actor", album="Sounds"):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={disc * 330}:duration=0.25",
            "-metadata",
            f"artist={artist}",
            "-metadata",
            f"album={album}",
            "-metadata",
            f"title={title}",
            "-metadata",
            "track=1/10",
            "-metadata",
            f"disc={disc}",
            str(path),
        ],
        check=True,
    )
    return path


async def import_files(db, target, files):
    return await MusicLibraryPlugin().handle_completed_download(
        db=db,
        download_context={"media_item": target},
        files=files,
    )


@requires_probe
@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["register", "hardlink", "library"])
async def test_two_discs_match_their_own_ids_and_protect_other_files(
    db_session, tmp_path, mode
):
    db = db_session
    root = tmp_path / "music"
    src = tmp_path / "download"
    library = await collection(db, root)
    await SettingsService(db).set("automation.import_mode", mode)
    artist = MediaItem(media_type=MediaType.ARTISTS, title="Actor")
    album = MediaItem(media_type=MediaType.ALBUMS, title="Sounds", parent=artist)
    songs = [
        MediaItem(
            media_type=MediaType.SONGS,
            title="Intro",
            parent=album,
            sequence_number=1,
            extra_data={"disc_number": i},
        )
        for i in [1, 2]
    ]
    db.add_all(songs)
    await db.commit()
    originals = [audio(src / f"part{i}.flac", "Intro", i) for i in [1, 2]]
    foreign = [
        audio(src / "not-here.flac", "Unlisted", 1),
        audio(src / "elsewhere.flac", "Intro", 1, album="Different"),
        audio(src / "third.flac", "Intro", 1, artist="Namesake"),
    ]
    linked = src / "alias.flac"
    linked.symlink_to(originals[0])
    old = root / "Actor" / "Sounds" / "01 - Intro.flac"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"untouched")

    assert not (await import_files(db, songs[1], [originals[0]]))["success"]
    assert not list(await db.scalars(select(MediaFile)))
    result = await import_files(
        db, songs[1], [*originals, *foreign, linked, originals[0]]
    )
    assert result["success"] and result["files_imported"] == 2
    assert set(result["tracks_imported"]) == {str(s.guid) for s in songs}
    assert old.read_bytes() == b"untouched"
    assert all(f.is_file() for f in foreign)
    for i, song in enumerate(songs):
        assert song.availability_status == AvailabilityStatus.AVAILABLE
        row = (
            await db.scalars(
                select(MediaFile).where(MediaFile.media_item_guid == song.guid)
            )
        ).one()
        path = Path(row.file_path)
        assert path.is_file() and row.codec == "flac" and row.duration == 0.25
        if mode == "register":
            assert path == originals[i]
        else:
            assert path.is_relative_to(root)
            assert row.library_guid == library.guid
            if mode == "hardlink":
                assert path.samefile(originals[i])
            else:
                assert not originals[i].exists()
    if mode == "register":
        db.expire_all()
        saved_album = (
            await db.scalars(
                select(MediaItem).where(MediaItem.media_type == MediaType.ALBUMS)
            )
        ).one()
        assert (await import_files(db, saved_album, originals))["success"]
        assert len(list(await db.scalars(select(MediaFile)))) == 2


@requires_probe
@pytest.mark.asyncio
async def test_populates_only_a_selected_empty_album(db_session, tmp_path):
    artist = MediaItem(media_type=MediaType.ARTISTS, title="Actor")
    album = MediaItem(media_type=MediaType.ALBUMS, title="Sounds", parent=artist)
    db_session.add(album)
    await db_session.commit()
    result = await import_files(
        db_session, album, [audio(tmp_path / "x.flac", "Song", 1)]
    )
    assert result["success"]
    song = (
        await db_session.scalars(
            select(MediaItem).where(MediaItem.media_type == MediaType.SONGS)
        )
    ).one()
    assert song.title == "Song" and song.parent_guid == album.guid
    assert song.sequence_number == 1
    assert not (
        await import_files(db_session, album, [audio(tmp_path / "y.flac", "Wrong", 1)])
    )["success"]


def test_bad_stream_field_does_not_make_audio_unusable():
    row = MediaFile()
    MediaFileService.apply_probe_data(
        row,
        {
            "format": {"duration": "nan", "bit_rate": "N/A", "size": "4521"},
            "audio_streams": [{"codec_name": "mp3"}],
        },
    )
    assert row.duration is None and row.bitrate is None
    assert row.codec == "mp3" and row.file_size == 4521
