"""One quality decision for the selected edition, including renamed imports."""

from uuid import uuid4

import pytest

from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.playback.services.play import resolve_play_action
from streamarr.modules.playback.services.source_selection import quality_warning


@pytest.mark.parametrize("kind", [MediaType.MOVIES, MediaType.EPISODES])
async def test_selected_file_preserves_the_download_approval_only_for_that_start(
    db_session,
    tmp_path,
    kind,
):
    item = MediaItem(guid=uuid4(), title="Fixture", media_type=kind)
    release = MediaRelease(
        guid=uuid4(),
        media_item_guid=item.guid,
        title="Original",
        release_metadata={"source": "cam"},
    )

    def edition(name, rank, origin=None):
        path = tmp_path / name
        path.touch()
        return MediaFile(
            media_item_guid=item.guid,
            file_path=str(path),
            quality_rank=rank,
            source_release_guid=origin,
            probe_data='{"video_streams":[{"codec_name":"h264"}]}',
        )

    hd = edition("Fixture.WEB-DL.ts", 100)
    low = edition("Renamed.mkv", 10, release.guid)
    other = edition("Fixture.HDTS.mkv", 5)
    db_session.add_all([item, release, hd, low, other])
    await db_session.commit()

    async def open_file(file=None, approved=None):
        return await resolve_play_action(
            db_session,
            item,
            item.guid,
            media_source_id=file.guid if file else None,
            intent="local_only",
            confirmed_quality=approved,
        )

    best = await open_file()
    assert best.status == "ready" and best.file is hd
    for prior in (None, other.guid):
        ask = await open_file(low, prior)
        assert ask.status == "confirm_quality"
        assert ask.quality_warning == {
            "kind": "cam",
            "source_id": str(release.guid),
            "download": False,
        }
        assert ask.file_path is None
    assert (await open_file(low, release.guid)).status == "ready"
    assert (await open_file(low)).status == "confirm_quality"
    assert (await open_file(other, release.guid)).quality_warning == {
        "kind": "low_quality",
        "source_id": str(other.guid),
        "download": False,
    }
    assert (await open_file(other, other.guid)).status == "ready"


@pytest.mark.parametrize(
    ("name", "metadata", "expected"),
    [
        ("Film.HQCAM.720p", {}, "cam"),
        ("Film.1080p", {"source": "hdcam"}, "cam"),
        ("Film.2026", {"is_low_quality": True}, "low_quality"),
        ("Film.HDTS.720p", {}, "low_quality"),
        ("Film.BluRay-TSCC", {"source": "bluray"}, None),
        ("Camera.2026", {}, None),
    ],
)
async def test_quality_signals_apply_only_to_video(name, metadata, expected):
    offer = MediaRelease(guid=uuid4(), title=name, release_metadata=metadata)
    warning = await quality_warning(None, MediaType.MOVIES, offer, None)
    if expected:
        assert warning == {
            "source_id": str(offer.guid),
            "kind": expected,
            "download": True,
        }
    else:
        assert warning is None
    assert await quality_warning(None, MediaType.SONGS, offer, None) is None
    assert await quality_warning(None, MediaType.GAMES, offer, None) is None
