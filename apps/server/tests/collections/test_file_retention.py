"""Favorite expiry never scans user files or contacts any external indexer in these tests."""

import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy import func, select, update

from streamarr.modules.acquisition.services.release_search import ReleaseSearchService
from streamarr.modules.collections.services.list import (
    MEDIA_TYPE_TO_ITEM_TYPE,
    ListService,
)
from streamarr.modules.devices.models.device import Device
from streamarr.modules.downloads.clients.usenet_downloader import UsenetDownloader
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.services.download_control import DownloadControlService
from streamarr.modules.indexers.clients.nab import NabIndexer
from streamarr.modules.indexers.models.indexer import Indexer
from streamarr.modules.indexers.services.indexer import IndexerService
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.schemas.library import (
    FavoriteCleanupPolicy,
    MovieLibraryUpdate,
)
from streamarr.modules.libraries.services.library import LibraryConfigService
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.playback.models.media_marker import MarkerType, MediaMarker
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.playback.services import trickplay
from streamarr.modules.storage.models import FileRetention
from streamarr.modules.storage.services import media_usage
from streamarr.modules.storage.services import retention_cleanup as cleanup
from streamarr.modules.storage.services.favorite_retention import read_policy
from streamarr.modules.storage.services.recovery_check import _live_link
from streamarr.modules.storage.services.storage_cleanup import StorageCleanupService

pytestmark = pytest.mark.asyncio


async def _policy(db, kind="MOVIES", *, days=7, manual=True, verify=False):
    policy = FavoriteCleanupPolicy(
        days=days, include_manual=manual, require_release=verify
    )
    await LibraryConfigService(db).write_type_settings(
        f"plugin.{kind.lower()}", {"favorite_cleanup": policy.model_dump()}
    )


async def _source(
    db, root, kind=MediaType.MOVIES, name="Feature.mkv", *, library=None, parent=None
):
    now = datetime.now(UTC)
    category = category_for(kind)
    if library is None:
        library = Library(
            name=category,
            type=category,
            plugin_id=category.lower(),
            path=str(root),
            enabled=True,
            created_at=now,
            updated_at=now,
        )
        db.add(library)
    item = MediaItem(
        title="Feature",
        media_type=kind,
        availability_status=AvailabilityStatus.AVAILABLE,
        parent_guid=parent,
        poster_path="poster.jpg",
    )
    db.add(item)
    await db.flush()
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(b"fixture")
    file = MediaFile(
        media_item_guid=item.guid,
        library_guid=library.guid,
        file_path=str(path),
        file_size=path.stat().st_size,
        chromaprint_raw="fingerprint",
        probe_data='{"chapters": []}',
    )
    db.add(file)
    await db.commit()
    return SimpleNamespace(
        path=path,
        item=item.guid,
        file=file.guid,
        library=library,
        item_type=MEDIA_TYPE_TO_ITEM_TYPE[kind.value],
    )


@pytest_asyncio.fixture
async def movie(db_session, tmp_path):
    return await _source(db_session, tmp_path / "movies")


async def _favorite(db, user, source, desired):
    return await ListService(db).change_favorite(
        user.guid, source.item, source.item_type, desired
    )


async def _mark(db, user, source):
    assert await _favorite(db, user, source, True) == (True, True)
    assert await _favorite(db, user, source, False) == (False, True)


async def _expire(db):
    await db.execute(
        update(FileRetention).values(
            marked_at=datetime.now(UTC) - timedelta(days=8), checked_at=None
        )
    )
    await db.commit()


async def _count(db, table=FileRetention):
    return await db.scalar(select(func.count()).select_from(table))


async def test_default_off_strict_policy_and_no_retroactive_sweep(
    db_session, movie, test_user
):
    db = db_session
    assert (await read_policy(db, "MOVIES")).model_dump() == {
        "days": 0,
        "include_manual": False,
        "require_release": True,
    }
    for value in [-1, True, 1.5, 3651, "7"]:
        with pytest.raises(ValidationError):
            MovieLibraryUpdate(favorite_cleanup={"days": value})
    with pytest.raises(ValidationError):
        MovieLibraryUpdate(favorite_cleanup={"days": 3, "require_release": "false"})
    await _mark(db, test_user, movie)
    assert await _count(db) == 0
    await _policy(db, manual=False)
    await _mark(db, test_user, movie)
    assert await _count(db) == 0
    await _policy(db)
    assert await _favorite(db, test_user, movie, False) == (False, False)
    assert (await cleanup.FavoriteCleanup(db).run())["checked"] == 0
    assert movie.path.exists()


async def test_last_account_and_opt_out_cancel_the_timer(
    db_session, movie, test_user, test_user2
):
    db = db_session
    await _policy(db)
    assert (await read_policy(db, "MUSIC")).days == 0
    await _favorite(db, test_user, movie, True)
    await _favorite(db, test_user2, movie, True)
    await _favorite(db, test_user, movie, False)
    assert await _count(db) == 0
    await _favorite(db, test_user2, movie, False)
    assert await _count(db) == 1
    assert (await cleanup.FavoriteCleanup(db).run())["checked"] == 0
    await _favorite(db, test_user, movie, True)
    assert await _count(db) == 0
    await _favorite(db, test_user, movie, False)
    await _policy(db, manual=False)
    assert await _count(db) == 0
    await _policy(db)
    await _mark(db, test_user, movie)
    await _policy(db, days=0)
    await _policy(db)
    assert await _count(db) == 0
    assert movie.path.read_bytes() == b"fixture"


async def test_only_the_registered_media_file_expires(
    db_session, movie, test_user, tmp_path, monkeypatch
):
    db = db_session
    poster = movie.path.with_name("poster.jpg")
    poster.write_bytes(b"cover")
    subtitles = movie.path.with_suffix(".srt")
    subtitles.write_bytes(b"subtitles")
    marker = MediaMarker(
        media_item_guid=movie.item,
        marker_type=MarkerType.INTRO,
        start_seconds=4,
        end_seconds=10,
    )
    history = ViewingHistory(
        user_guid=test_user.guid,
        media_item_guid=movie.item,
        progress_seconds=930,
        duration_seconds=1800,
    )
    db.add_all([marker, history])
    await db.commit()
    monkeypatch.setattr(trickplay, "_root", lambda: tmp_path / "trickplay")
    sprites = trickplay.cache_dir(str(movie.path))
    sprites.mkdir(parents=True)
    (sprites / "sprite_000.webp").write_bytes(b"frames")
    (sprites / trickplay.COMPLETE_MARKER).touch()
    os.utime(sprites, (1, 1))
    await _policy(db)
    await _mark(db, test_user, movie)
    await _expire(db)
    file = await db.get(MediaFile, movie.file)
    file.chromaprint_raw = "newer-analysis"
    await db.commit()
    result = await StorageCleanupService(db).cleanup_expired_favorites()
    assert result == {"checked": 1, "files_deleted": 1, "bytes_freed": 7, "deferred": 0}
    db.expire_all()
    assert not movie.path.exists()
    assert poster.read_bytes() == b"cover"
    assert subtitles.read_bytes() == b"subtitles"
    assert await db.get(MediaFile, movie.file) is None
    item = await db.get(MediaItem, movie.item)
    assert item.availability_status == AvailabilityStatus.UNKNOWN
    assert item.poster_path == "poster.jpg"
    assert (await db.scalar(select(MediaMarker))).start_seconds == 4
    assert (await db.scalar(select(ViewingHistory))).progress_seconds == 930
    kept = await db.get(FileRetention, movie.file)
    assert (
        kept.removed_at
        and kept.metadata_snapshot["chromaprint_raw"] == "newer-analysis"
    )
    assert kept.metadata_snapshot["probe_data"] == '{"chapters": []}'
    assert kept.trickplay_key == sprites.name
    retained = frozenset([kept.trickplay_key])
    assert not trickplay.purge_orphans([], retained=retained)["deleted"]
    assert not trickplay.enforce_size_limit(1, now=time.time(), retained=retained)[
        "deleted"
    ]
    assert (sprites / "sprite_000.webp").read_bytes() == b"frames"
    assert (await cleanup.FavoriteCleanup(db).run())["checked"] == 0


async def test_protect_favorited_song_and_album_in_artist_tree(
    db_session, test_user, test_user2, tmp_path
):
    db = db_session
    artist = MediaItem(title="Artist", media_type=MediaType.ARTISTS)
    db.add(artist)
    await db.flush()
    album = MediaItem(
        title="Album", media_type=MediaType.ALBUMS, parent_guid=artist.guid
    )
    db.add(album)
    await db.flush()
    first = await _source(db, tmp_path, MediaType.SONGS, "one.flac", parent=album.guid)
    second = await _source(
        db,
        tmp_path,
        MediaType.SONGS,
        "two.flac",
        library=first.library,
        parent=album.guid,
    )
    await _policy(db, "music")
    root = SimpleNamespace(item=artist.guid, item_type="MUSIC")
    await _favorite(db, test_user2, second, True)
    await _mark(db, test_user, root)
    assert (await db.scalars(select(FileRetention.file_guid))).all() == [first.file]
    await _favorite(
        db, test_user, SimpleNamespace(item=album.guid, item_type="MUSIC"), True
    )
    assert await _count(db) == 0


async def test_shared_path_and_late_files(db_session, test_user, test_user2, movie):
    db = db_session
    await _policy(db)
    second = await _source(db, movie.path.parent, library=movie.library)
    await _favorite(db, test_user2, second, True)
    await _mark(db, test_user, movie)
    await _expire(db)
    assert (await cleanup.FavoriteCleanup(db).run())["deferred"] == 1
    assert movie.path.exists()
    await db.refresh(test_user2)
    await _favorite(db, test_user2, second, False)
    await _expire(db)
    assert (await cleanup.FavoriteCleanup(db).run())["files_deleted"] == 1
    assert not movie.path.exists()
    assert await _count(db, MediaFile) == 0
    assert await _count(db) == 2


@pytest.mark.parametrize(
    "reason",
    [
        "symlink",
        "replacement",
        "directory_link",
        "changed",
        "busy",
        "refavorite",
        "offline",
    ],
)
async def test_defer_unsafe_removal(
    db_session, movie, test_user, monkeypatch, tmp_path, reason
):
    db = db_session
    await _policy(db)
    await _mark(db, test_user, movie)
    await _expire(db)
    other = tmp_path / "other.mkv"
    other.write_bytes(b"private")
    if reason == "symlink":
        movie.path.unlink()
        movie.path.symlink_to(other)
    elif reason == "replacement":
        other.replace(movie.path)
    elif reason == "directory_link":
        moved = tmp_path / "other-folder"
        movie.path.parent.rename(moved)
        movie.path.parent.symlink_to(moved, target_is_directory=True)
    elif reason == "changed":
        movie.path.write_bytes(b"changed")
    elif reason == "busy":
        monkeypatch.setattr(
            media_usage, "reserved_media_ids", AsyncMock(return_value={str(movie.item)})
        )
    elif reason == "refavorite":

        async def changed_during_check(_self, _group):
            await _favorite(db, test_user, movie, True)
            return {}

        monkeypatch.setattr(cleanup.FavoriteCleanup, "_verify", changed_during_check)
    elif reason == "offline":
        monkeypatch.setattr(
            cleanup,
            "remove_source",
            lambda *_: (_ for _ in ()).throw(OSError("offline")),
        )
    result = await cleanup.FavoriteCleanup(db).run()
    assert not result["files_deleted"]
    assert movie.path.exists()
    assert await db.get(MediaFile, movie.file)
    assert (await db.scalar(select(FileRetention.removed_at))) is None
    if reason == "symlink":
        assert other.read_bytes() == b"private"


async def _with_origin(db, movie):
    indexer = Indexer(
        guid=uuid.uuid4(),
        label="test",
        type="newznab",
        host="https://indexer.invalid",
        api_key="fixture",
    )
    client = Downloader(
        guid=uuid.uuid4(),
        label="queue",
        type="usenet_downloader",
        host="https://queue.invalid",
    )
    release = MediaRelease(
        guid=uuid.uuid4(),
        title="Feature.2020.1080p",
        media_item_guid=movie.item,
        size=8192,
        indexer_guid=indexer.guid,
    )
    link = MediaReleaseLink(
        media_release_guid=release.guid,
        link_type="nzb",
        link="https://indexer.example.org/file",
    )
    db.add_all([indexer, client])
    await db.flush()
    db.add(release)
    await db.flush()
    db.add(link)
    file = await db.get(MediaFile, movie.file)
    file.source_release_guid = release.guid
    await db.commit()
    return release, link


@pytest.mark.parametrize(
    "case",
    [
        "exact",
        "other",
        "missing",
        "no_origin",
        "http",
        "timeout",
        "paused",
        "blocked",
        "blacklisted",
    ],
)
async def test_recovery_requires_live_exact_usable_release(
    db_session, test_user, movie, monkeypatch, case
):
    db = db_session
    if case != "no_origin":
        release, link = await _with_origin(db, movie)
        if case == "http":
            link.link = "http://indexer.example.org/file"
            await db.commit()
        hit = {
            "title": release.title,
            "indexer_id": str(release.indexer_guid),
            "size": release.size,
            "link": link.link,
            "link_type": link.link_type,
        }
        if case == "other":
            hit["title"] += ".alternate"
        if case == "blacklisted":
            link.blacklisted_reason = "broken"
            await db.commit()
    else:
        hit = {}
    search = AsyncMock(
        return_value=([(hit, None)], 1) if case != "missing" else ([], 0)
    )
    if case == "timeout":
        search.side_effect = TimeoutError()
    monkeypatch.setattr(ReleaseSearchService, "find_matches", search)
    status = SimpleNamespace(
        paused=case == "paused",
        wireguard=SimpleNamespace(
            enabled=True, state="blocked" if case == "blocked" else "connected"
        ),
    )
    monkeypatch.setattr(
        DownloadControlService, "status", AsyncMock(return_value=status)
    )
    await _policy(db, verify=True)
    await _mark(db, test_user, movie)
    await _expire(db)
    result = await cleanup.FavoriteCleanup(db).run()
    assert movie.path.exists() == (case != "exact")
    assert result["files_deleted"] == int(case == "exact")
    assert await _count(db, Download) == 0
    if case in {"no_origin", "blacklisted"}:
        search.assert_not_called()
    else:
        search.assert_awaited_once()


@pytest.mark.parametrize(
    ("kind", "name", "candidate"),
    [
        (MediaType.GAMES, "snes/Game.sfc", True),
        (MediaType.GAMES, "snes/saves/Game.srm", False),
        (MediaType.GAMES, "psx/bios/console.bin", False),
        (MediaType.GAMES, "pc/launcher.exe", False),
        (MediaType.MOVIES, "poster.jpg", False),
        (MediaType.MOVIES, "trickplay/sprite_001.webp", False),
        (MediaType.MOVIES, "../external.mkv", False),
        (MediaType.SONGS, "artist/track.flac", True),
        (MediaType.BOOKS, "Novel.epub", True),
        (MediaType.BOOKS, "Book.m4b", True),
    ],
)
async def test_manual_scope_is_limited_to_registered_media(
    db_session, test_user, tmp_path, kind, name, candidate
):
    db = db_session
    root = tmp_path / "media"
    root.mkdir()
    source = await _source(db, root, kind, name)
    await _policy(db, category_for(kind))
    await _mark(db, test_user, source)
    assert await _count(db) == int(candidate)
    await _expire(db)
    result = await cleanup.FavoriteCleanup(db).run()
    assert result["files_deleted"] == int(candidate)
    assert source.path.exists() == (not candidate)


async def test_new_show_files_do_not_inherit_pending_expiry(
    db_session, tmp_path, test_user
):
    db = db_session
    show = MediaItem(title="Series", media_type=MediaType.SHOWS)
    db.add(show)
    await db.flush()
    season = MediaItem(title="S01", media_type=MediaType.SEASONS, parent_guid=show.guid)
    db.add(season)
    await db.flush()
    one = await _source(
        db, tmp_path, MediaType.EPISODES, "Episode1.mkv", parent=season.guid
    )
    await _policy(db, "shows")
    await _mark(db, test_user, SimpleNamespace(item=show.guid, item_type="SHOW"))
    two = await _source(
        db,
        tmp_path,
        MediaType.EPISODES,
        "Episode2.mkv",
        library=one.library,
        parent=season.guid,
    )
    await _expire(db)
    assert (await cleanup.FavoriteCleanup(db).run())["files_deleted"] == 1
    assert not one.path.exists() and two.path.is_file()
    assert await db.get(MediaFile, two.file)


async def test_active_playback_and_changed_grace_period(db_session, movie, test_user):
    db = db_session
    await _policy(db)
    await _mark(db, test_user, movie)
    await _expire(db)
    await _policy(db, days=30)
    assert (await cleanup.FavoriteCleanup(db).run())["checked"] == 0
    await _policy(db, days=7)
    db.add(
        Device(
            user_id=test_user.guid,
            device_id="fixture",
            current_media_guid=movie.item,
            is_playing=True,
        )
    )
    await db.commit()
    assert (await cleanup.FavoriteCleanup(db).run())["deferred"] == 1
    assert movie.path.exists()


@pytest.mark.parametrize("peers", [None, "0", "4", "unknown"])
async def test_torrent_needs_reported_seeders_with_live_search(
    db_session, test_user, movie, monkeypatch, peers
):
    db = db_session
    release, link = await _with_origin(db, movie)
    release.size = 350_000_000
    link.link_type = "torrent"
    client = await db.scalar(select(Downloader))
    client.type = "torrent_downloader"
    db.add(
        MediaExternalId(
            media_item_guid=movie.item,
            media_type=MediaType.MOVIES,
            provider="tmdb",
            external_id="123",
        )
    )
    await db.commit()
    attrs = (
        [{"@attributes": {"name": "seeders", "value": peers}}]
        if peers is not None
        else []
    )
    hit = {
        "title": release.title,
        "indexer_id": str(release.indexer_guid),
        "link_type": link.link_type,
        "link": link.link,
        "size": release.size,
        "seeders": NabIndexer._seeders({"torznab:attr": attrs}),
    }
    search = AsyncMock(return_value=[hit])
    monkeypatch.setattr(IndexerService, "search_movies", search)
    status = SimpleNamespace(
        paused=False, wireguard=SimpleNamespace(enabled=False, state="direct")
    )
    monkeypatch.setattr(
        DownloadControlService, "status", AsyncMock(return_value=status)
    )
    await _policy(db, manual=False, verify=True)
    await _mark(db, test_user, movie)
    await _expire(db)
    result = await cleanup.FavoriteCleanup(db).run()
    search.assert_awaited_once()
    assert result["files_deleted"] == int(peers == "4")
    assert movie.path.exists() == (peers != "4")
    assert await _count(db, Download) == 0
    assert await _count(db, MediaRelease) == 1


async def test_late_monitor_job_cannot_resurrect_a_removed_favorite(
    db_session, movie, test_user, monkeypatch
):
    from streamarr.modules.collections.jobs import favorites_monitor

    @asynccontextmanager
    async def session():
        yield db_session

    monkeypatch.setattr(favorites_monitor.sessionmanager, "session", session)
    await _policy(db_session)
    await _mark(db_session, test_user, movie)
    result = await favorites_monitor.backfill_favorite_monitored_impl(
        str(movie.item), str(test_user.guid)
    )
    assert result["skipped"] == "favorite_removed"
    assert not (await db_session.get(MediaItem, movie.item)).monitored


async def test_other_maintenance_cannot_bypass_the_grace_period(
    db_session, test_user, movie
):
    db = db_session
    root = movie.path.parent.parent
    poster = movie.path.with_suffix(".jpg")
    poster.write_bytes(b"cover")
    await _policy(db)
    await _mark(db, test_user, movie)
    old = datetime.now(UTC) - timedelta(days=30)
    await db.execute(update(MediaFile).values(created_at=old))
    await db.commit()
    service = StorageCleanupService(db)
    await service.cleanup_rclone_retention(
        retention_days=1, mount_prefix=f"{root}/", orphan_min_age_hours=0
    )
    assert movie.path.exists()
    await _expire(db)
    assert (await service.cleanup_expired_favorites())["files_deleted"] == 1
    await service.cleanup_rclone_retention(
        retention_days=1, mount_prefix=f"{root}/", orphan_min_age_hours=0
    )
    assert poster.read_bytes() == b"cover"


async def test_disabled_indexer_during_check_cannot_authorize_removal(
    db_session, test_user, movie, monkeypatch
):
    db = db_session
    release, link = await _with_origin(db, movie)

    async def matches(_self, _item, **_kwargs):
        await db.execute(update(Indexer).values(enabled=False))
        return [
            (
                {
                    "title": release.title,
                    "indexer_id": str(release.indexer_guid),
                    "link_type": link.link_type,
                    "link": link.link,
                    "size": release.size,
                },
                None,
            )
        ], 1

    monkeypatch.setattr(ReleaseSearchService, "find_matches", matches)
    status = SimpleNamespace(
        paused=False, wireguard=SimpleNamespace(enabled=False, state="direct")
    )
    monkeypatch.setattr(
        DownloadControlService, "status", AsyncMock(return_value=status)
    )
    await _policy(db, manual=False, verify=True)
    await _mark(db, test_user, movie)
    await _expire(db)
    assert (await cleanup.FavoriteCleanup(db).run())["deferred"] == 1
    assert movie.path.exists()


@pytest.mark.parametrize("configured", [None, False, True])
async def test_ready_queue_alone_does_not_confirm_a_provider(configured, monkeypatch):
    client = UsenetDownloader("https://queue.invalid")
    request = AsyncMock(return_value={"status": "ok", "configured": configured})
    monkeypatch.setattr(client, "_request", request)
    try:
        if configured:
            await client.require_configured_provider()
        else:
            with pytest.raises(ValueError):
                await client.require_configured_provider()
        request.assert_awaited_once_with("GET", "/api/health")
    finally:
        await client.close()


@pytest.mark.parametrize(
    ("kind", "url", "eligible"),
    [
        ("nzb", "http://indexer.example.org/release", False),
        ("nzb", "https://127.0.0.1/file", False),
        ("nzb", "https://[::1]/file", False),
        ("nzb", "https://localhost/file", False),
        ("nzb", "https://example.internal/file", False),
        ("torrent", "https://source.example.org:0/file", False),
        ("torrent", "https://name@source.example.org/file", False),
        ("torrent", "https://source.example.org/file", True),
        ("magnet", "magnet:?xt=urn:btih:short", False),
        ("magnet", "magnet:?xt=urn:btmh:" + "0" * 64, False),
        ("magnet", "magnet:?xt=urn:btih:" + "a" * 40 + "&so=2", False),
        ("magnet", "magnet:?xt=urn:btih:" + "a" * 40, True),
    ],
)
async def test_recovery_rejects_unusable_links_without_fetching(kind, url, eligible):
    assert _live_link(url, kind, {"seeders": 1}) is eligible
