"""Check both stages of recording selection with synthetic catalog data."""

from types import SimpleNamespace

import pytest

from streamarr.modules.downloads.schemas.youtube import MusicSelection, SongHit
from streamarr.modules.downloads.services.youtube_music import (
    unique_hit,
    verified_credit,
)
from streamarr.modules.media.models.media import MediaType


def track(artist="Lab, Duo", duration=149866):
    return SimpleNamespace(
        title="Calibration",
        description=artist,
        media_type=MediaType.SONGS,
        extra_data={"duration_ms": duration},
    )


def candidate(**changes):
    return SongHit.model_validate(
        {
            "title": "Calibration",
            "source_id": "USERFIX1234",
            "artist": "Lab, Duo",
            "album": "Calibration",
            "duration_ms": 150000,
            **changes,
        }
    )


def confirm(hit, item=None, album="Instrument test", **changes):
    source_album = changes.pop("source_album", hit.album)
    result = MusicSelection.model_validate(
        {
            "hit": hit,
            "inspection": {
                "fingerprint": "f" * 64,
                "metadata": {
                    **hit.model_dump(),
                    "album": source_album,
                    "kind": "audio",
                    "track": "Calibration",
                    "audio_kbps": 128,
                    "channel": "Lab - Topic",
                    "channel_id": "UC123",
                    **changes,
                },
            },
        }
    )
    return verified_credit(item or track(), "Lab", album, result)


def test_same_named_single_can_supply_an_album_track():
    item = track()
    single = candidate()
    exact = candidate(album="Instrument test", source_id="ALBUMFIX001")
    unknown = candidate(album="", source_id="EMPTYFIX001")

    def select(*hits):
        return unique_hit(item, "Lab", "Instrument test", list(hits))

    assert select(single, unknown) == single
    assert select(single, exact) == select(exact, single) == exact
    assert select(single, candidate(source_id="OTHERFIX001")) is None
    assert select(single, candidate(artist="Another")) is None
    assert confirm(single) == {
        "artist": "Lab, Duo",
        "title": "Calibration",
        "album": "Instrument test",
    }
    assert confirm(single, duration_ms=151000) is None
    assert confirm(single, album="Instrument test", track="Calibration (Live)") is None
    assert confirm(single, **{"title": "Another - Calibration (Remix)"}) is None
    assert confirm(single, artist="Lab, Other") is None
    assert confirm(single, title="Another - Calibration") is None
    assert confirm(single, source_id="OTHERFIX001") is None
    for album in ("", "Calibration (Deluxe)", "New compilation"):
        assert confirm(single, source_album=album) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"title": "Calibration (Live)"},
        {"artist": "Another"},
        {"album": "Compilation"},
        {"album": "Calibration (Live)"},
        {"duration_ms": 151000},
    ],
)
def test_single_is_not_a_title_only_fallback(changes):
    assert unique_hit(track(), "Lab", "Instrument test", [candidate(**changes)]) is None


def test_collaborators_guest_and_ep_number():
    item = track("Lab x Duo feat. Guest", 202000)
    hit = candidate(
        album="Measurements 01", title="Calibration (feat. Guest)", duration_ms=203000
    )

    def select(*hits):
        return unique_hit(item, "Lab", "Measurements EP 01", list(hits))

    assert select(hit) == hit
    assert confirm(hit, item, "Measurements EP 01", title="Calibration") == {
        "artist": "Lab x Duo feat. Guest",
        "title": "Calibration",
        "album": "Measurements EP 01",
    }
    for changes in [
        {"artist": "Duo, Lab"},
        {"artist": "Lab, Other"},
        {"title": "Calibration (feat. Other)"},
        {"title": "Calibration"},
        {"album": "Measurements 02"},
        {"album": "Measurements Live 01"},
    ]:
        assert select(hit.model_copy(update=changes)) is None
    assert not confirm(
        hit, item, "Measurements EP 01", title="Calibration (feat. Other)"
    )
    assert not confirm(hit, item, "Measurements EP 01", artist="Lab, Duo feat. Other")
    assert not confirm(hit, item, "Measurements EP 01", track="Calibration (Remix)")
    assert not confirm(
        hit, item, "Measurements EP 01", track="Calibration (feat. Other)"
    )
