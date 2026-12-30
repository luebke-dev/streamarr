"""Download expiry and duplicate cleanup share the same favorite/file safeguards."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from streamarr.modules.collections.services import favorite
from streamarr.modules.collections.services.favorite import FavoriteService
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.playback.services import trickplay
from streamarr.modules.settings.models.setting import Setting
from streamarr.modules.storage.services.storage_cleanup import StorageCleanupService
from streamarr.modules.users.models.group import Group, UserGroupLink


def _item(kind=MediaType.MOVIES, parent=None):
    return MediaItem(guid=uuid4(), media_type=kind, title="Example", parent=parent)


def _file(item, path, *, days=8, data=b"test"):
    if not path.exists():
        path.write_bytes(data)
    row = MediaFile(
        guid=uuid4(),
        file_path=str(path),
        file_name=path.name,
        file_size=path.stat().st_size,
        created_at=datetime.now(UTC) - timedelta(days=days),
    )
    item.files.append(row)
    return row.guid


async def _clean(service, folder, kind):
    if kind == "duplicates":
        result = await service.cleanup_library_duplicates(str(folder))
    else:
        result = await service.cleanup_rclone_retention(mount_prefix=str(folder))
    assert not result["errors"]
    return result


@pytest.mark.parametrize("kind", ["expiry", "duplicates"])
@pytest.mark.parametrize("media", ["movie", "show", "album"])
async def test_favorite_after_playback_during_cleanup(
    db_session, test_superuser, monkeypatch, tmp_path, media, kind
):
    """The favorite commits after the initial scan but before the file lock."""
    db = db_session
    db.add(Setting(key="favorites.permanent", value=True))
    if media == "show":
        root = _item(MediaType.SHOWS)
        leaf = _item(MediaType.EPISODES, _item(MediaType.SEASONS, root))
    elif media == "album":
        root = _item(MediaType.ALBUMS, _item(MediaType.ARTISTS))
        leaf = _item(MediaType.SONGS, root)
    else:
        root = leaf = _item()
    selected = root if media == "album" else leaf
    path = tmp_path / ("song.flac" if media == "album" else "video.mkv")
    file_id = _file(leaf, path)
    if kind == "duplicates":
        _file(leaf, path.with_stem("larger"), data=b"larger")
    db.add(leaf)
    await db.flush()
    user = test_superuser.guid
    history = ViewingHistory(
        user_guid=user,
        media_item_guid=leaf.guid,
        progress_seconds=1800,
        duration_seconds=1800,
        is_completed=True,
    )
    db.add(history)
    await db.commit()
    service = StorageCleanupService(db)
    scan = service._collect_protected_lineage
    maker = async_sessionmaker(db.bind, expire_on_commit=False)
    promote = AsyncMock()
    monkeypatch.setattr(
        favorite,
        "worker_task",
        lambda name: promote if name == "promote_favorite_to_library" else AsyncMock(),
    )

    async def click_after_scan(*args, **kwargs):
        initial = await scan(*args, **kwargs)
        assert not initial
        async with maker() as api:
            chosen = await api.get(MediaItem, selected.guid)
            status, changed = await FavoriteService(api).change_for_item(
                chosen, user, True
            )
            assert changed and status.is_favorited
        return initial

    monkeypatch.setattr(service, "_collect_protected_lineage", click_after_scan)
    await _clean(service, tmp_path, kind)
    promote.kiq.assert_awaited_once_with(str(root.guid), str(user))
    assert path.read_bytes() == b"test"
    assert await db.get(MediaFile, file_id)
    assert await db.scalar(select(ViewingHistory.is_completed))


@pytest.mark.parametrize("kind", ["expiry", "duplicates"])
async def test_other_item_cannot_remove_a_shared_favorite(
    db_session, test_user, tmp_path, kind
):
    db_session.add(Setting(key="favorites.permanent", value=True))
    a, b = _item(), _item()
    shared = tmp_path / "both.mkv"
    _file(a, shared)
    _file(b, shared)
    if kind == "duplicates":
        _file(b, tmp_path / "higher.mkv", data=b"larger")
    db_session.add_all([a, b])
    await db_session.commit()
    await FavoriteService(db_session).change_for_item(a, test_user.guid, True)
    await _clean(StorageCleanupService(db_session), tmp_path, kind)
    assert shared.read_bytes() == b"test"
    refs = await db_session.scalars(
        select(MediaFile.guid).where(MediaFile.file_path == str(shared))
    )
    assert len(refs.all()) == 2


@pytest.mark.parametrize("direct,keep", [(None, True), (False, False), (True, True)])
async def test_group_storage_before_monitor_runs(
    db_session, test_user, tmp_path, monkeypatch, direct, keep
):
    monkeypatch.setattr(trickplay, "_root", lambda: tmp_path / "cache")
    test_user.favorites_permanent = direct
    group = Group(guid=uuid4(), name="Storage", favorites_permanent=True)
    item = _item()
    path = tmp_path / "file.mkv"
    _file(item, path)
    db_session.add_all([group, item])
    await db_session.flush()
    db_session.add(UserGroupLink(user_id=test_user.guid, group_id=group.guid))
    await db_session.commit()
    await FavoriteService(db_session).change_for_item(item, test_user.guid, True)
    result = await _clean(StorageCleanupService(db_session), tmp_path, "expiry")
    assert path.exists() is keep
    assert result["skipped_favorited"] == int(keep)


@pytest.mark.parametrize("second_age", [1, 8])
async def test_all_references_must_expire_together(
    db_session, tmp_path, monkeypatch, second_age
):
    monkeypatch.setattr(trickplay, "_root", lambda: tmp_path / "cache")
    a, b = _item(), _item()
    path = tmp_path / "both.mkv"
    _file(a, path)
    _file(b, path, days=second_age)
    db_session.add_all([a, b])
    await db_session.commit()
    result = await _clean(StorageCleanupService(db_session), tmp_path, "expiry")
    expired = int(second_age > 7)
    assert result["files_deleted"] == expired
    assert result["bytes_freed"] == expired * 4
    assert result["rows_deleted"] == expired * 2
    assert path.exists() is not bool(expired)


@pytest.mark.parametrize("change", ["new_reference", "new_file", "keeper_lost"])
async def test_stale_cleanup_snapshot_cannot_unlink_a_file(
    db_session, tmp_path, monkeypatch, change
):
    item = _item()
    path = tmp_path / "source.mkv"
    keeper = tmp_path / "larger.mkv"
    file_id = _file(item, path)
    if change == "keeper_lost":
        _file(item, keeper, data=b"larger")
    db_session.add(item)
    await db_session.commit()
    service = StorageCleanupService(db_session)
    scan = service._collect_protected_lineage

    async def change_after_scan(*args, **kwargs):
        initial = await scan(*args, **kwargs)
        if change == "new_reference":
            other = _item()
            _file(other, path, days=0)
            db_session.add(other)
            await db_session.commit()
        elif change == "new_file":
            path.write_bytes(b"replacement")
        else:
            keeper.unlink()
        return initial

    monkeypatch.setattr(service, "_collect_protected_lineage", change_after_scan)
    kind = "duplicates" if change == "keeper_lost" else "expiry"
    result = await _clean(service, tmp_path, kind)
    assert result["bytes_freed"] == 0
    assert path.is_file()
    assert await db_session.scalar(
        select(MediaFile.guid).where(MediaFile.guid == file_id)
    )


async def test_active_playback_can_finish_before_expiry(
    db_session, test_user, tmp_path
):
    from streamarr.modules.devices.models.device import Device

    item = _item()
    path = tmp_path / "watching.mkv"
    _file(item, path)
    db_session.add(item)
    await db_session.flush()
    db_session.add(
        Device(
            user_id=test_user.guid,
            device_id="viewer",
            is_playing=True,
            current_media_guid=item.guid,
        )
    )
    await db_session.commit()
    result = await _clean(StorageCleanupService(db_session), tmp_path, "expiry")
    assert result["files_deleted"] == 0
    assert path.read_bytes() == b"test"


async def test_mount_is_a_literal_directory_and_orphans_respect_nested_favorites(
    db_session, test_user, tmp_path
):
    db_session.add(Setting(key="favorites.permanent", value=True))
    mount = tmp_path / "mount_1"
    protected = mount / "series" / "episode.mkv"
    protected.parent.mkdir(parents=True)
    favorite = _item()
    _file(favorite, protected)
    db_session.add(favorite)
    for name in ("mount01", "mount_12"):
        sibling = tmp_path / name / "movie.mkv"
        sibling.parent.mkdir()
        item = _item()
        _file(item, sibling)
        db_session.add(item)
    await db_session.commit()
    await FavoriteService(db_session).change_for_item(favorite, test_user.guid, True)
    result = await StorageCleanupService(db_session).cleanup_rclone_retention(
        mount_prefix=str(mount), orphan_min_age_hours=0
    )
    assert not result["errors"]
    assert result["rows_deleted"] == result["orphan_dirs_deleted"] == 0
    assert len(list(tmp_path.rglob("*.mkv"))) == 3
