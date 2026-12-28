"""Exercise the admin-only, per-title archive and file history."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from streamarr.modules.acquisition.models.media_watch import ArchivedFile
from streamarr.modules.acquisition.services.events import record
from streamarr.modules.libraries.services.video_import import archive
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.storage.models import FileRetention

pytestmark = pytest.mark.asyncio
BASE = "/api/acquisition/item"


def _item(title, kind=MediaType.MOVIES, parent=None, number=None):
    return MediaItem(
        guid=uuid4(),
        media_type=kind,
        title=title,
        parent_guid=parent.guid if parent else None,
        sequence_number=number,
    )


async def test_history_admin_only_restore_scoped_to_item(
    client, db_session, admin_headers, user_headers, tmp_path
):
    db = db_session
    movie, other = _item("Movie"), _item("Unrelated")
    path = tmp_path / "example.mkv"
    path.write_bytes(b"fixture")
    source = MediaFile(
        media_item_guid=movie.guid, file_path=str(path), file_name=path.name
    )
    db.add_all([movie, other, source])
    await db.commit()
    assert await archive(db, source)
    stored = await db.scalar(select(ArchivedFile).filter_by(media_item_guid=movie.guid))
    url = f"{BASE}/{movie.guid}/history"
    action = f"/{stored.guid}/restore"
    for endpoint in [url, url + "?restorable=true"]:
        assert (await client.get(endpoint, headers=user_headers)).status_code == 403
    assert (await client.post(url + action, headers=user_headers)).status_code == 403
    assert (
        await client.post(
            f"{BASE}/{other.guid}/history" + action, headers=admin_headers
        )
    ).status_code == 404
    assert not path.exists()
    view = await client.get(url + "?restorable=true", headers=admin_headers)
    assert view.status_code == 200, view.text
    data = view.json()
    assert data["restorable"] == data["total"] == 1
    assert data["items"][0]["guid"] == str(stored.guid)
    assert data["items"][0]["name"] == path.name and str(tmp_path) not in view.text
    path.write_bytes(b"other")
    assert (await client.post(url + action, headers=admin_headers)).status_code == 409
    assert path.read_bytes() == b"other"
    path.unlink()
    assert (await client.post(url + action, headers=admin_headers)).status_code == 200
    assert path.read_bytes() == b"fixture"
    assert (await client.post(url + action, headers=admin_headers)).status_code == 404
    timeline = (await client.get(url, headers=admin_headers)).json()
    assert timeline["restorable"] == 0
    assert [row["event"] for row in timeline["items"]] == ["restore", "upgrade"]
    assert (
        await client.get(f"{BASE}/{uuid4()}/history", headers=admin_headers)
    ).status_code == 404


async def test_series_aggregates_events_and_ignores_pending_removals(
    client, db_session, admin_headers
):
    db = db_session
    show = _item("Example", MediaType.SHOWS)
    season = _item("Season", MediaType.SEASONS, show, 1)
    episode = _item("Pilot", MediaType.EPISODES, season, 2)
    outsider = _item("Another show", MediaType.SHOWS)
    db.add_all([show, season, episode, outsider])
    await db.flush()
    record(db, episode.guid, "download", "Download · Release.Example.1080p")
    record(db, episode.guid, "import", "Import · Release.Example.1080p")
    record(
        db,
        episode.guid,
        "optimize",
        "Saved 300 bytes",
        details={
            "name": "one.mkv",
            "transcoded": True,
            "saved_bytes": 300,
            "original_codec": "h264",
            "codec": "hevc",
            "audio_removed": 1,
            "subtitles_removed": 2,
            "internal": "private",
        },
    )
    record(db, outsider.guid, "download", "Download · Outsider")
    record(db, episode.guid, "request", "Private user message")
    for pending in (False, True):
        db.add(
            FileRetention(
                file_guid=uuid4(),
                media_item_guid=episode.guid,
                file_path="/archive/private/"
                + ("pending.mkv" if pending else "one.mkv"),
                marked_at=datetime.now(UTC) - timedelta(days=8),
                removed_at=None
                if pending
                else datetime.now(UTC) + timedelta(seconds=1),
                identity={},
                metadata_snapshot={"irrelevant": "private"},
            )
        )
    await db.commit()
    items = []
    for page in [1, 2, 3]:
        result = await client.get(
            f"{BASE}/{show.guid}/history",
            headers=admin_headers,
            params={"page": page, "per_page": 2},
        )
        assert result.status_code == 200, result.text
        assert result.json()["total"] == 4
        assert (
            "private" not in result.text.lower()
            and str(outsider.guid) not in result.text
        )
        items += result.json()["items"]
    assert {row["title"] for row in items} == {"Example · S1E2 · Pilot"}
    assert {row["event"] for row in items} == {
        "download",
        "import",
        "optimize",
        "favorite_cleanup",
    }
    assert len({row["guid"] for row in items}) == 4
    assert items[0]["event"] == "favorite_cleanup" and items[0]["name"] == "one.mkv"
    optimized = next(row for row in items if row["event"] == "optimize")
    assert (
        optimized["transcoded"]
        and optimized["codec"] == "hevc"
        and optimized["saved_bytes"] == 300
    )
    assert optimized["subtitles_removed"] == 2 and optimized["audio_removed"] == 1
    assert {row["name"] for row in items} == {"Release.Example.1080p", "one.mkv"}
    assert (
        await client.get(f"{BASE}/{show.guid}/history?page=0", headers=admin_headers)
    ).status_code == 422
    assert (
        await client.get(
            f"{BASE}/{show.guid}/history?per_page=101", headers=admin_headers
        )
    ).status_code == 422
