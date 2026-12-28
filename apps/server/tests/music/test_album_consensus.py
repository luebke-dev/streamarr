"""Check edition-specific ISRCs only against a complete, verified album."""

from pathlib import Path
from uuid import uuid4

import pytest

from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.music.services.album_evidence import complete_album
from streamarr.modules.music.services.matching import TrackEvidence

pytestmark = pytest.mark.asyncio


def album():
    songs = []
    verified = {}
    for i in range(1, 7):
        code = f"ZZTST26000{i:02}"
        title = f"Test {i}"
        extra = {
            "artist": "Lab",
            "disc_number": 1,
            "duration_ms": 300000,
            "isrcs": [code],
        }
        song = MediaItem(
            guid=uuid4(),
            media_type=MediaType.SONGS,
            title=title,
            sequence_number=i,
            extra_data=extra,
        )
        tags = {
            "artist": "Lab",
            "title": title,
            "track": str(i),
            "disc": "1",
            "albumartist": "Lab",
            "album": "Lab album",
            "isrc": code if i != 6 else "ZZEDT2600006",
        }
        info = {**tags, "duration_ms": 304100 if i == 5 else 300250, "disc_number": 1}
        evidence = TrackEvidence(tags, info, i, 1)
        verified[Path(f"{i}.flac")] = (None, evidence, {})
        songs.append(song)
    return songs, verified


async def test_two_thirds_confirmed_plus_unique_edition_and_padding(db_session):
    songs, verified = album()
    for song, (_, evidence, _) in zip(songs, verified.values(), strict=True):
        assert evidence.matches(song, "Lab") == (song.sequence_number <= 4)
    assert await complete_album(db_session, verified, songs, "Lab") == {
        Path("5.flac"): songs[4].guid,
        Path("6.flac"): songs[5].guid,
    }


@pytest.mark.parametrize(
    "conflict",
    [
        "artist",
        "title",
        "edition",
        "recording",
        "code",
        "duration",
        "disc",
        "subset",
        "duplicate",
        "unassigned",
        "weak",
        "partial",
    ],
)
async def test_complete_album_never_overrides_conflicting_evidence(
    db_session, conflict
):
    songs, verified = album()
    path = Path("6.flac")
    e = verified[path][1]
    if conflict in ("artist", "title"):
        e.tags[conflict] = "other"
    elif conflict == "edition":
        e.tags["musicbrainzreleasetrackid"] = str(uuid4())
        songs[5].extra_data["musicbrainz_track"] = str(uuid4())
    elif conflict == "recording":
        e.tags["musicbrainztrackid"] = str(uuid4())
        songs[5].extra_data["musicbrainz_recording"] = str(uuid4())
    elif conflict == "code":
        other = MediaItem(
            media_type=MediaType.SONGS,
            title="Wrong",
            extra_data={"isrcs": [e.tags["isrc"]]},
        )
        db_session.add(other)
        await db_session.commit()
    elif conflict == "duration":
        e.info["duration_ms"] = 301080
    elif conflict == "disc":
        verified[path] = (None, TrackEvidence(e.tags, e.info, 6, 2), {})
    elif conflict == "subset":
        del verified[Path("1.flac")]
    elif conflict == "duplicate":
        e.tags["isrc"] = verified[Path("1.flac")][1].tags["isrc"]
    elif conflict == "unassigned":
        e.tags.pop("isrc")
    elif conflict == "weak":
        verified[Path("1.flac")][1].tags["isrc"] = "ZZNEW2600001"
    else:
        verified[path] = (None, TrackEvidence(e.tags, e.info, None, None), {})
    assert not await complete_album(db_session, verified, songs, "Lab")
