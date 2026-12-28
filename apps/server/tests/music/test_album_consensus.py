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


def credited_edition(credit, label):
    songs, verified = album()
    for i, (_, evidence, _) in enumerate(verified.values()):
        evidence.tags["isrc"] = songs[i].extra_data["isrcs"][0]
        evidence.info["duration_ms"] = 300040
    songs[5].extra_data["artist"] = f"Lab feat. {credit}"
    evidence = verified[Path("6.flac")][1]
    evidence.tags["title"] = evidence.info["title"] = f"Test 6 {label}"
    return songs, verified


@pytest.mark.parametrize(
    ("credit", "label"),
    [
        ("Guest", "(feat. Guest) (2005 Remaster)"),
        ("Guest", "(feat. Guest & Lab)"),
        ("One, Two, Three", "(feat. K. One, Two & Three)"),
        ("One, Two, Full Name", "(feat. One, Two & Full N)"),
    ],
)
async def test_full_edition_preserves_canonical_guest_and_track(
    db_session, tmp_path, credit, label
):
    from streamarr.modules.libraries.services.music_import import (
        _identity,
        _plan_import,
    )
    from streamarr.modules.music.services.tracks import song_title_key

    songs, verified = credited_edition(credit, label)
    candidates = {song_title_key(s.title): [s] for s in songs}
    on_disk = {}
    for filename, (_, evidence, probe) in verified.items():
        path = tmp_path / filename
        path.write_bytes(b"fixture")
        on_disk[path] = (_identity(path), evidence, probe)
    path = tmp_path / "6.flac"
    e = on_disk[path][1]
    assert not e.matches(songs[5], "Lab")
    matches = await complete_album(db_session, on_disk, songs, "Lab")
    assert matches == {path: songs[5].guid}
    plan = _plan_import(
        on_disk,
        {},
        candidates,
        "Lab",
        allow_new=False,
        manual=False,
        corroborated=matches,
    )
    assert len(plan) == 6
    last = next(row for row in plan if row[0] == path)
    assert last[1] is songs[5]
    assert last[2]["artist"] == f"Lab feat. {credit}"
    assert e.info["artist"] == "Lab"
    assert not await complete_album(db_session, {path: on_disk[path]}, songs, "Lab")


@pytest.mark.parametrize(
    ("credit", "label"),
    [
        ("Guest", "(feat. Other)"),
        ("Guest", "(feat. Guest & Other)"),
        ("One, Two, Three", "(feat. One, Two & Four)"),
        ("One, Two, Full Name", "(feat. One, Two & Full M)"),
        ("Full Name", "(feat. Full N)"),
        ("Guest", "(feat. Guest) (Remix)"),
        ("Guest", "(feat. Guest) (Live)"),
        ("Guest", "(feat. Guest) (2005 Remaster) (Live)"),
    ],
)
async def test_corroboration_rejects_another_credit_or_version(
    db_session, credit, label
):
    songs, verified = credited_edition(credit, label)
    assert not await complete_album(db_session, verified, songs, "Lab")


@pytest.mark.parametrize(
    "conflict", ["timing", "isrc", "artist", "anchor", "recording"]
)
async def test_credit_variations_require_a_uniformly_confirmed_edition(
    db_session, conflict
):
    songs, verified = credited_edition("Guest", "(feat. Guest) (2005 Remaster)")
    first, last = verified[Path("1.flac")][1], verified[Path("6.flac")][1]
    if conflict == "timing":
        first.info["duration_ms"] = 300101
    elif conflict == "isrc":
        first.tags["isrc"] = "ZZZZZ2600921"
    elif conflict == "artist":
        last.tags["artist"] = last.info["artist"] = "Someone Else"
    elif conflict == "recording":
        last.tags["musicbrainztrackid"] = str(uuid4())
        songs[5].extra_data["musicbrainz_recording"] = str(uuid4())
    else:
        for index in (1, 2):
            track = verified[Path(f"{index}.flac")][1]
            track.tags["title"] = track.info["title"] = f"Test {index} (2005 Remaster)"
    assert not await complete_album(db_session, verified, songs, "Lab")


@pytest.mark.parametrize(
    ("lead", "guests", "accept"),
    [
        ("Lab", "Guest & Lab", True),
        ("Lab", "Lab & Guest", True),
        ("Lab", "Guest & Someone", False),
        ("Lab", "Guest & Lab & Someone", False),
        ("Other", "Guest & Lab", False),
    ],
)
async def test_collective_requires_the_full_listed_credit_and_album_artist(
    db_session, lead, guests, accept
):
    songs, verified = credited_edition("Guest", f"(feat. {guests})")
    evidence = verified[Path("6.flac")][1]
    evidence.tags["artist"] = evidence.info["artist"] = "Duo"
    evidence.tags["albumartist"] = lead
    matches = await complete_album(db_session, verified, songs, "Lab")
    assert (matches.get(Path("6.flac")) == songs[5].guid) is accept
