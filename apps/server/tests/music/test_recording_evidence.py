"""Unattended import must not select a song based on its file name alone."""

import hashlib
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from streamarr.modules.computing.services import runners
from streamarr.modules.downloads.services.download_status import is_transient_error
from streamarr.modules.libraries.types.music import MusicLibraryPlugin
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.settings.services.store import SettingsService
from tests.music.test_album_import import import_files, requires_probe
from tests.music.test_local_collection import collection

pytestmark = [pytest.mark.usefixtures("media_runner"), requires_probe]
RECORDING = "00000000-0000-4000-8000-000000000053"
EDITION = "00000000-0000-4000-8000-000000000054"
TRACK = "00000000-0000-4000-8000-000000000055"
ARTIST = "00000000-0000-4000-8000-000000000056"
GUEST = "00000000-0000-4000-8000-000000000057"
TAGS = {
    "title": "Calibration",
    "album": "Instrument test",
    "artist": "Lab",
    "album_artist": "Lab",
    "track": "3",
    "disc": "1",
    "MUSICBRAINZ_TRACKID": RECORDING,
    "MUSICBRAINZ_ALBUMID": EDITION,
    "MUSICBRAINZ_RELEASETRACKID": TRACK,
}


@pytest.fixture
async def selected(db_session, tmp_path):
    await collection(db_session, tmp_path / "library")
    await SettingsService(db_session).set("automation.import_mode", "register")
    artist = MediaItem(media_type=MediaType.ARTISTS, title="Lab")
    album = MediaItem(
        media_type=MediaType.ALBUMS,
        title="Instrument test",
        parent=artist,
        extra_data={"musicbrainz_release": EDITION, "musicbrainz_artist_ids": [ARTIST]},
    )
    track = MediaItem(
        media_type=MediaType.SONGS,
        title="Calibration",
        parent=album,
        sequence_number=3,
        extra_data={
            "musicbrainz_recording": RECORDING,
            "musicbrainz_track": TRACK,
            "musicbrainz_artist_ids": [ARTIST, GUEST],
            "isrcs": ["DEABC2300123", "DEABC2400123"],
            "disc_number": 1,
            "duration_ms": 3600,
        },
    )
    db_session.add(track)
    await db_session.commit()
    return track


def tone(path: Path, tags=None):
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-f",
        "lavfi",
        "-i",
        "sine=997:duration=3.6",
    ]
    for key, value in (TAGS if tags is None else tags).items():
        if value:
            command.extend(["-metadata", f"{key}={value}"])
    subprocess.run([*command, str(path)], check=True, timeout=10)
    return path


def damage(path):
    raw = path.read_bytes()
    path.write_bytes(raw[: len(raw) * 3 // 5])


def digest(path):
    return hashlib.sha256(path.read_bytes()).digest()


@pytest.mark.parametrize(
    ("scenario", "changes"),
    [
        ("tagged", {}),
        ("opaque_aac", {}),
        ("opaque_opus", {}),
        ("wrong_id", {"MUSICBRAINZ_TRACKID": TRACK}),
        ("wrong_artist_id", {"MUSICBRAINZ_ARTISTID": RECORDING}),
        ("other_album_credit", {"MUSICBRAINZ_ALBUMARTISTID": GUEST}),
        ("wrong_isrc", {"ISRC": "DEABC2400124"}),
        ("conflicting_track_tags", {"track_number": "6"}),
        ("conflicting_disc_tags", {"disc_number": "2"}),
        ("conflicting_album_ids", {"MusicBrainz Album Id": RECORDING}),
        ("same_names", {"MUSICBRAINZ_ARTISTID": f"{ARTIST}; {RECORDING}"}),
        (
            "multiple_credits",
            {
                "MUSICBRAINZ_ARTISTID": f"{ARTIST}; {GUEST}",
                "MusicBrainz Album Artist Id": ARTIST,
                "ISRC": "de-abc-24-00123",
                "track_number": "03/07",
            },
        ),
        ("wrong_track", {"MUSICBRAINZ_RELEASETRACKID": RECORDING}),
        ("wrong_edition", {"MUSICBRAINZ_ALBUMID": TRACK}),
        ("incorrect_position", {"disc": "4", "track": "1"}),
        ("wrong_album", {"album": "Other"}),
        ("wrong_artist", {"album_artist": "Other", "artist": "Other"}),
        ("other_length", {}),
        ("version", {"title": "Calibration (Live)"}),
        ("same_path", {}),
        ("second_path", {}),
        ("lesser_quality", {}),
        ("ungrounded_filename", {}),
        ("guest", {"title": "Calibration (feat. Guest)"}),
        (
            "ambiguous",
            {"disc": "", "MUSICBRAINZ_RELEASETRACKID": "", "MUSICBRAINZ_TRACKID": ""},
        ),
        ("corrupt", {}),
        ("conflicting_credit", {"artist": "Other"}),
        ("tie", {}),
    ],
)
async def test_selected_recording(db_session, tmp_path, selected, scenario, changes):
    if scenario == "ambiguous":
        db_session.add(
            MediaItem(
                media_type=MediaType.SONGS,
                title=selected.title,
                sequence_number=3,
                parent_guid=selected.parent_guid,
                extra_data={"disc_number": 2},
            )
        )
        await db_session.commit()
    if scenario == "other_length":
        selected.extra_data = {**selected.extra_data, "duration_ms": 90000}
        await db_session.commit()
    untagged = {
        "opaque_aac": "opaque.m4a",
        "opaque_opus": "opaque.opus",
        "ungrounded_filename": "Calibration.m4a",
    }
    path = tone(
        tmp_path / untagged.get(scenario, "fixture.flac"),
        {} if scenario in untagged else {**TAGS, **changes},
    )
    if scenario == "corrupt":
        damage(path)
    original = digest(path)
    inputs = [path]
    if scenario == "tie":
        inputs.append(shutil.copyfile(path, tmp_path / "also.flac"))
    result = await import_files(db_session, selected, inputs)
    repeat = scenario in {"same_path", "second_path", "lesser_quality"}
    accepted = repeat or scenario in {"tagged", "guest", "multiple_credits"}
    assert result["success"] is accepted
    assert digest(path) == original
    if repeat:
        second = path
        if scenario == "second_path":
            second = shutil.copyfile(path, tmp_path / "copy.flac")
        if scenario == "lesser_quality":
            second = tone(tmp_path / "compressed.m4a")
        kept = await import_files(db_session, selected, [second])
        assert (
            kept["success"]
            and kept["files_imported"] == 0
            and kept["tracks_kept"] == [str(selected.guid)]
        )
    files = list(await db_session.scalars(select(MediaFile)))
    assert len(files) == int(accepted)
    if files:
        assert files[0].file_path == str(path) and files[0].codec == "flac"
    assert selected.extra_data["musicbrainz_recording"] == RECORDING
    assert selected.extra_data["duration_ms"] == (
        90000 if scenario == "other_length" else 3600
    )


@pytest.mark.parametrize(
    ("catalog_credit", "tag_artist", "tag_title", "isrc", "accepted"),
    [
        ("Lab feat. Guest", "Lab", "Calibration (feat. Guest)", "DEABC2400123", True),
        ("Lab ft Guest", "Lab", "Calibration [featuring Guest]", "", True),
        ("Lab feat. Guest", "Lab", "Calibration (feat. Other)", "DEABC2400123", False),
        (
            "Lab feat. Guest",
            "Other",
            "Calibration (feat. Guest)",
            "DEABC2400123",
            False,
        ),
        ("Lab feat. Guest", "Lab", "Calibration (feat. Guest)", "DEABC2400124", False),
        ("Lab feat. Guest", "Lab", "Calibration (feat. Guest) (Live)", "", False),
        ("Lab feat. Guest", "Lab feat. Guest", "Calibration (feat. Other)", "", False),
        ("Lab feat. Guest", "Lab", "Calibration", "", False),
    ],
)
async def test_feature_moved_from_artist_to_track(
    db_session,
    tmp_path,
    selected,
    catalog_credit,
    tag_artist,
    tag_title,
    isrc,
    accepted,
):
    """Treat a guest credit as metadata without discarding the named artist."""
    selected.extra_data = {**selected.extra_data, "artist": catalog_credit}
    selected.description = catalog_credit
    await db_session.commit()
    # Store files often have an ISRC and position but no MusicBrainz tags.
    tags = {k: v for k, v in TAGS.items() if not k.startswith("MUSICBRAINZ")}
    path = tone(
        tmp_path / "credit.flac",
        {**tags, "title": tag_title, "artist": tag_artist, "ISRC": isrc},
    )
    result = await import_files(db_session, selected, [path])
    assert result["success"] is accepted
    assert selected.description == selected.extra_data["artist"] == catalog_credit
    assert selected.title == "Calibration"
    assert (await db_session.scalar(select(MediaFile)) is not None) is accepted


async def test_defer_when_check_cannot_run(db_session, tmp_path, selected, monkeypatch):
    dispatch = runners.dispatch

    async def busy(role, action, body, **options):
        if body["operation"]["kind"] == "check_audio":
            raise runners.Unavailable()
        return await dispatch(role, action, body, **options)

    monkeypatch.setattr(runners, "dispatch", busy)
    result = await import_files(db_session, selected, [tone(tmp_path / "track.flac")])
    assert not result["success"] and is_transient_error(result["error"])
    assert await db_session.scalar(select(MediaFile)) is None


async def test_declared_upgrade_still_needs_matching_quality(
    db_session, tmp_path, selected, monkeypatch
):
    from streamarr.modules.libraries.services import music_import

    source = tone(tmp_path / "first.m4a")
    assert (await import_files(db_session, selected, [source]))["success"]
    old = await db_session.scalar(select(MediaFile))
    decision = AsyncMock(return_value=True)
    monkeypatch.setattr(music_import, "is_upgrade_wanted", decision)
    context = {
        "media_item": selected,
        "release": MediaRelease(
            guid=uuid4(), title="Fixture.FLAC", release_metadata={"format": "flac"}
        ),
        "download": SimpleNamespace(is_upgrade=True, replaces_media_file_guid=old.guid),
    }
    awaitable = MusicLibraryPlugin().handle_completed_download
    result = await awaitable(
        db=db_session,
        download_context=context,
        files=[tone(tmp_path / "mislabelled.m4a")],
    )
    assert not result["files_imported"]
    assert [old] == list(await db_session.scalars(select(MediaFile)))
    decision.assert_awaited_once()
    decision.return_value = False
    actual = tone(tmp_path / "new.flac")
    result = await awaitable(db=db_session, download_context=context, files=[actual])
    assert not result["files_imported"]
    decision.return_value = True
    result = await awaitable(db=db_session, download_context=context, files=[actual])
    assert result["files_imported"] == 1
    assert set(await db_session.scalars(select(MediaFile.file_path))) == {
        str(actual),
        str(source),
    }


async def test_another_worker_populates_an_album_during_decode(
    db_session, tmp_path, monkeypatch
):
    from streamarr.modules.libraries.services import music_import

    await collection(db_session, tmp_path / "library")
    await SettingsService(db_session).set("automation.import_mode", "register")
    album = MediaItem(
        media_type=MediaType.ALBUMS,
        title="Instrument test",
        parent=MediaItem(media_type=MediaType.ARTISTS, title="Lab"),
    )
    db_session.add(album)
    await db_session.commit()
    pending = tone(tmp_path / "pending.flac")
    winner = shutil.copyfile(pending, tmp_path / "first.flac")
    verify = music_import.verified_audio

    async def concurrent_commit(path, measured_ms):
        if path == str(pending):
            assert (await import_files(db_session, album, [winner]))[
                "files_imported"
            ] == 1
        return await verify(path, measured_ms)

    monkeypatch.setattr(music_import, "verified_audio", concurrent_commit)
    result = await import_files(db_session, album, [pending])
    assert result["success"] and result["files_imported"] == 0
    assert (await db_session.scalars(select(MediaFile.file_path))).one() == str(winner)
    track = (
        await db_session.scalars(
            select(MediaItem).where(MediaItem.media_type == MediaType.SONGS)
        )
    ).one()
    assert result["tracks_kept"] == [str(track.guid)]


async def test_changed_file_is_held_without_marking_release_bad(
    db_session, tmp_path, selected, monkeypatch
):
    from streamarr.modules.downloads.services.download import DownloadService
    from streamarr.modules.libraries.services import music_import

    source = tone(tmp_path / "pending.flac")
    verify = music_import.verified_audio

    async def changed(path, measured_ms):
        ok = await verify(path, measured_ms)
        damage(Path(path))
        return ok

    monkeypatch.setattr(music_import, "verified_audio", changed)
    result = await import_files(db_session, selected, [source])
    assert not result["success"] and result["review_required"]
    service = DownloadService(db_session)
    monkeypatch.setattr(service, "mark_as_failed", AsyncMock())
    monkeypatch.setattr(service, "blacklist_download", AsyncMock())
    receipt = SimpleNamespace(is_upgrade=False)
    from streamarr.modules.downloads.services.importer import DownloadImporter

    outcome = await DownloadImporter(service).finish_import(
        receipt, selected, None, result
    )
    assert not outcome["blacklisted"]
    service.mark_as_failed.assert_awaited_once_with(receipt, outcome["error"])
    service.blacklist_download.assert_not_awaited()
    assert await db_session.scalar(select(MediaFile)) is None


@pytest.mark.parametrize(
    ("field", "conflict", "same"),
    [
        ("title", "Calibration (Radio Edit)", "calibration"),
        ("artist", "Other", "Lab"),
        ("MusicBrainz Track Id", TRACK, RECORDING),
        ("track", "5", "03/07"),
        ("discnumber", "2", "1/2"),
    ],
)
def test_container_tags_cannot_override_contradictory_audio_tags(field, conflict, same):
    from streamarr.modules.music.services.matching import TrackEvidence
    from streamarr.modules.music.services.tracks import tagged_track

    def evidence(value):
        probe = {"format": {"tags": TAGS}, "audio_streams": [{"tags": {field: value}}]}
        return TrackEvidence.from_probe(
            probe, tagged_track({"title": "Ignored"}, probe)
        )

    assert evidence(conflict) is None
    assert evidence(same) is not None
