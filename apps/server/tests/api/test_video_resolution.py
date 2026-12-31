"""A cropped file must not offer a second download of its own quality."""

from types import SimpleNamespace

import pytest

from streamarr.modules.artwork.overlays.context import build_render_context
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.media.services.probing import MediaFileService


@pytest.mark.parametrize(
    ("width", "height", "label"),
    [
        (1920, 960, "1080p"),
        (1920, 800, "1080p"),
        (3840, 2080, "4K"),
        (3840, 1600, "4K"),
        (1280, 536, "720p"),
        (1280, 720, "720p"),
        (1440, 1080, "1080p"),
        (None, 960, "720p"),
        (1920, None, None),
    ],
)
def test_probe_and_overlay_preserve_dimensions(width, height, label):
    file = MediaFile()
    MediaFileService.apply_probe_data(
        file, {"video_streams": [{"height": height, "width": width}]}
    )
    assert (file.width, file.height) == (width, height)
    assert file.quality == label
    context = build_render_context(
        SimpleNamespace(files=[file], release_date=None, genres=[])
    )
    assert context["resolution.label"] == (label or "")
    assert context["resolution.height"] == (height or 0)
    assert context["resolution.width"] == (width or 0)


async def test_cropped_source_wins_over_the_same_download_quality(
    db_session, client, user_headers
):
    item = MediaItem(title="Example", media_type=MediaType.MOVIES)
    file = MediaFile(
        file_path="/videos/feature.mkv",
        width=1920,
        height=960,
        quality="720p",
        media_item=item,
    )
    release = MediaRelease(
        title="Example.2026.1080p.BluRay",
        release_metadata={"resolution": "1080p"},
        media_item=item,
    )
    db_session.add_all([file, release])
    await db_session.commit()
    base = f"/api/media/{item.guid}"
    streams = await client.get(base + "/streams", headers=user_headers)
    assert streams.status_code == 200
    options = streams.json()["quality_options"]
    assert [(o["source"], o["label"]) for o in options] == [
        ("file", "1080p"),
        ("transcode", "720p"),
        ("transcode", "480p"),
    ]
    assert options[0]["height"] == 1080
    assert options[0]["quality"] == "1080p"
    assert options[0]["file_guid"] == str(file.guid)
    sources = await client.get(base + "/media-sources", headers=user_headers)
    assert sources.status_code == 200
    detail = await client.get(base, params={"load_files": True}, headers=user_headers)
    assert detail.status_code == 200
    for data in (sources.json()["items"][0], detail.json()["files"][0]):
        assert data["quality"] == "1080p"
        assert (data["width"], data["height"]) == (1920, 960)
    await db_session.refresh(file)
    assert file.quality == "720p"


def test_named_release_quality_survives_display_normalization():
    from streamarr.modules.playback.services.media_streams import (
        MediaStreamOptionsService,
    )

    video = MediaFile(width=3840, height=1600, quality="webdl-2160p")
    option = MediaStreamOptionsService._file_quality_option(video, 0)
    assert option["quality"] == "webdl-2160p"
    assert (option["label"], option["height"]) == ("4K", 2160)


def test_overlay_uses_nominal_class_and_real_dimensions_of_the_same_episode():
    from uuid import uuid4

    first, second = uuid4(), uuid4()
    files = [
        MediaFile(media_item_guid=first, width=3840, height=1600),
        MediaFile(media_item_guid=first, width=1280, height=720),
        MediaFile(media_item_guid=second, width=1920, height=800),
    ]
    ctx = build_render_context(SimpleNamespace(files=[], genres=[]), descendants=files)
    assert ctx["resolution.label"] == "1080p"
    assert (ctx["resolution.width"], ctx["resolution.height"]) == (1920, 800)


async def test_streams_mark_requested_file_instead_of_first_row(
    db_session, client, user_headers
):
    item = MediaItem(title="Two sources", media_type=MediaType.MOVIES)
    files = [
        MediaFile(
            file_path=f"/videos/{width}.mkv",
            width=width,
            height=height,
            media_item=item,
        )
        for width, height in [(3840, 1740), (1920, 960)]
    ]
    db_session.add_all(files)
    await db_session.commit()
    for file in files:
        response = await client.get(
            f"/api/media/{item.guid}/streams",
            params={"media_source_id": str(file.guid)},
            headers=user_headers,
        )
        assert response.status_code == 200
        options = response.json()["quality_options"]
        assert [o["file_guid"] for o in options if o["is_current"]] == [str(file.guid)]
