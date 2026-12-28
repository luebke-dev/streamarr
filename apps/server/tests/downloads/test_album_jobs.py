"""One album at a time, independent of the song that first requested it."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.queries import has_active_download
from streamarr.modules.downloads.services.dispatch import reserve_download
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.media.models.media import (
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.playback.queries import current_download
from tests.downloads.album_jobs import offers, pending

pytestmark = pytest.mark.asyncio


async def test_song_join_cannot_dispatch_its_own_mirror_for_pending_album(
    db_session, monkeypatch
):
    db = db_session
    target, album, songs, links = await offers(db)
    original = await reserve_download(db, pending(target, links[0]))
    await db.commit()
    assert original.type == "ALBUMS" and original.title == album.title
    service = DownloadService(db)
    send = AsyncMock(return_value=str(original.guid))
    monkeypatch.setattr(service, "_submit", send)
    monkeypatch.setattr(service, "get_downloader_client", lambda _: AsyncMock())
    joined = await service.add_media_download(
        links[1].guid, [target], "music", priority=10
    )
    assert joined.guid == original.guid and joined.priority == 10
    send.assert_not_awaited()
    sent = await service.add_media_download(links[0].guid, [target], "music")
    send.assert_awaited_once()
    assert send.await_args.args[1] == links[0].link
    assert sent.guid == original.guid and sent.priority == 10
    assert sent.media_release_link_guid == links[0].guid
    assert (await current_download(db, songs[2].guid)).guid == original.guid
    assert (await current_download(db, album.guid)).guid == original.guid
    assert await has_active_download(db, songs[2].guid)
    assert await db.scalar(select(func.count()).select_from(Download)) == 1
    (row,) = await service.list_downloads()
    assert row["display_title"] == "Two-Tone Choir - Night Music"
    assert row["media_title"] == album.title
    assert row["media_item_guid"] == str(album.guid)
    assert row["type"] == "ALBUMS"


@pytest.mark.parametrize("phase", ["Paused", "Downloading", "Completed", "queued"])
async def test_both_legacy_and_pending_imports_covered_without_reviving_pauses(
    db_session, phase
):
    db = db_session
    target, album, songs, links = await offers(db)
    job = pending(target, links[2])
    job.status = phase
    db.add(job)
    await db.commit()
    assert await has_active_download(db, songs[0].guid, include_importing=True)
    found = await reserve_download(db, pending(target, links[1], 10))
    assert found.guid == job.guid and found.status == phase
    assert found.priority == (5 if phase in ("Completed", "Paused") else 10)
    assert (await DownloadService(db).list_downloads())[0]["media_item_guid"] == str(
        album.guid
    )
    found.status = DownloadStatus.FAILED
    await db.commit()
    assert not await current_download(db, songs[0].guid)
    assert not await has_active_download(db, songs[1].guid)


@pytest.mark.parametrize("kind", ["artist_song", "recording", None])
async def test_independent_singles_are_not_album_downloads(db_session, kind):
    db = db_session
    target, album, songs, links = await offers(db, kind=kind)
    if kind == "recording":
        links[0].link_type = "youtube"
    a = await reserve_download(db, pending(target, links[0]))
    await db.commit()
    assert await current_download(db, songs[1].guid) is None
    assert await current_download(db, album.guid) is None
    b = await reserve_download(db, pending(target, links[1]))
    await db.commit()
    assert a.guid != b.guid and a.type == b.type == "SONGS"
    rows = await DownloadService(db).list_downloads()
    assert {d["media_title"] for d in rows} == {s.title for s in songs[:2]}


async def test_album_id_is_the_scope_including_direct_album_grabs(db_session):
    db = db_session
    target, album, songs, links = await offers(db)
    _, other, others, alt = await offers(db)
    other.parent.title = "An unrelated artist"
    direct = MediaReleaseLink(
        link_type="torrent",
        link="https://example.test/album.torrent",
        release=MediaRelease(media_item_guid=album.guid, title=album.title),
    )
    db.add(direct)
    await db.flush()
    candidate = pending(target, direct)
    candidate.type = MediaType.ALBUMS.value
    a = await reserve_download(db, candidate)
    await db.commit()
    assert (await current_download(db, songs[0].guid)).guid == a.guid
    assert await current_download(db, others[0].guid) is None
    b = await reserve_download(db, pending(target, alt[0]))
    await db.commit()
    assert a.guid != b.guid
    a.status = DownloadStatus.IMPORTED
    await db.commit()
    assert await current_download(db, songs[1].guid) is None
    c = await reserve_download(db, pending(target, links[1]))
    assert c.guid not in (a.guid, b.guid)


async def test_import_miss_excludes_only_that_pack_for_that_song(db_session):
    from streamarr.modules.acquisition.services.auto_download import AutoDownloadService
    from streamarr.modules.downloads.album_scope import record_album_result
    from streamarr.modules.playback.queries import song_sources_failed

    db = db_session
    _, _, songs, links = await offers(db)
    original, mirror, other = [link.release for link in links]
    mirror.title = other.title = original.title
    original.size = mirror.size = other.size = 5000
    record_album_result(original, songs, {songs[0].guid, songs[2].guid})
    await db.commit()
    assert await song_sources_failed(db, songs[1].guid)
    assert not await song_sources_failed(db, songs[2].guid)
    assert not await song_sources_failed(db, songs[0].guid)
    alternate = MediaRelease(
        media_item_guid=songs[1].guid,
        title=original.title,
        size=6000,
        release_metadata={"match_type": "artist_album"},
    )
    alternate.links = [
        MediaReleaseLink(link_type="nzb", link="https://example.test/alternate.nzb")
    ]
    db.add(alternate)
    await db.commit()
    assert not await song_sources_failed(db, songs[1].guid)
    await db.refresh(songs[1], ["releases"])
    for release in songs[1].releases:
        await db.refresh(release, ["links"])
    allowed = await AutoDownloadService(db)._usable_releases(
        songs[1], None, {"nzb"}, set()
    )
    assert [r.guid for r in allowed] == [alternate.guid]
    record_album_result(original, songs, {song.guid for song in songs})
    await db.commit()
    assert "unmatched_tracks" not in original.release_metadata
