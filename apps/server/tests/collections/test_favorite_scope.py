"""A favorite and its storage task must agree on the media tree they cover."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from streamarr.modules.collections.services import favorite
from streamarr.modules.collections.services.favorite import FavoriteService
from streamarr.modules.downloads import tasks
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType


def _item(kind, title, parent=None):
    return MediaItem(guid=uuid4(), media_type=kind, title=title, parent=parent)


async def test_book_favorite_is_independent_of_author_and_other_works(
    db_session, test_user
):
    author = _item(MediaType.AUTHORS, "Author")
    a = _item(MediaType.BOOKS, "First", author)
    b = _item(MediaType.BOOKS, "Second", author)
    chapter = _item(MediaType.AUDIOBOOK_CHAPTERS, "Chapter", a)
    db_session.add_all([author, a, b, chapter])
    await db_session.commit()
    favorites = FavoriteService(db_session)
    await favorites.change_for_item(a, test_user.guid, True)
    for item in (a, chapter):
        assert (await favorites.status_for_item(item, test_user.guid)).is_favorited
    for item in (b, author):
        assert not (await favorites.status_for_item(item, test_user.guid)).is_favorited
    rows = await favorites.list_favorites(test_user.guid, "books")
    assert [row.media_item_guid for row in rows.items] == [a.guid]
    await favorites.change_for_item(chapter, test_user.guid, False)
    assert not (await favorites.status_for_item(a, test_user.guid)).is_favorited


@pytest.mark.parametrize("admin", [False, True])
@pytest.mark.parametrize("kind", ["SHOWS", "MUSIC"])
async def test_permanent_favorite_copies_only_existing_files_in_scope(
    db_session, test_user, tmp_path, monkeypatch, kind, admin
):
    @asynccontextmanager
    async def session():
        yield db_session

    monkeypatch.setattr(tasks.sessionmanager, "session", session)
    enqueue = AsyncMock()
    monkeypatch.setattr(
        favorite,
        "worker_task",
        lambda key: enqueue if key == "promote_favorite_to_library" else AsyncMock(),
    )
    test_user.is_superuser = admin
    test_user.favorites_permanent = True
    root = tmp_path / "permanent"
    root.mkdir()
    db_session.add(
        Library(
            guid=uuid4(),
            name=kind,
            type=kind,
            plugin_id=kind.lower(),
            path=str(root),
            enabled=True,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
    )
    if kind == "SHOWS":
        selected = _item(MediaType.SHOWS, "Show")
        parent = _item(MediaType.SEASONS, "Season 1", selected)
        leaf, ext = MediaType.EPISODES, ".mkv"
    else:
        artist = _item(MediaType.ARTISTS, "Artist")
        selected = parent = _item(MediaType.ALBUMS, "Album", artist)
        leaf, ext = MediaType.SONGS, ".flac"
    for number in range(1, 4):
        item = _item(leaf, f"Part {number}", parent)
        item.sequence_number = number
        if number < 3:
            source = tmp_path / f"part{number}{ext}"
            source.write_bytes(bytes([number]))
            item.files.append(MediaFile(file_path=str(source), file_name=source.name))
        db_session.add(item)
    await db_session.commit()
    service = FavoriteService(db_session)
    clicked = item if kind == "SHOWS" else selected
    await service.change_for_item(clicked, test_user.guid, True)
    args = (str(selected.guid), str(test_user.guid))
    enqueue.kiq.assert_awaited_once_with(*args)

    promote = tasks.promote_favorite_to_library.original_func
    await service.change_for_item(selected, test_user.guid, False)
    await promote(*args)
    assert not list(root.iterdir())

    await service.change_for_item(selected, test_user.guid, True)
    test_user.favorites_permanent = False
    await db_session.commit()
    await promote(*args)
    assert not list(root.iterdir())

    test_user.favorites_permanent = True
    await db_session.commit()
    await promote(*args)
    await promote(*args)
    copies = list(root.rglob(f"*{ext}"))
    assert sorted(p.read_bytes() for p in copies) == [bytes([1]), bytes([2])]
    assert all((tmp_path / f"part{i}{ext}").is_file() for i in (1, 2))
