"""Generated 'Because you watched' rows retain their identity across rotations."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from streamarr.modules.collections.models.list import (
    List,
    ListItem,
    ListType,
    ListVisibility,
)
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.recommendations.services.recommendation import (
    RecommendationService,
)


async def _fixture(db, kind="SHOWS"):
    titles = [
        MediaItem(title=title, media_type=MediaType(kind))
        for title in ("Anchor", "Next", "Other")
    ]
    db.add_all(titles)
    await db.commit()
    service = RecommendationService(db)
    service._get_or_build_profile = AsyncMock(
        return_value=SimpleNamespace(genre_weights={"1": 1})
    )
    service._recent_anchors = AsyncMock(return_value=[titles[0]])
    service._watched_guids = AsyncMock(return_value=set())
    service.retrieve_by_anchor = AsyncMock(return_value=[t.guid for t in titles])
    service._score_candidates = AsyncMock(
        return_value=[SimpleNamespace(guid=titles[1].guid, score=1.0)]
    )
    return service, titles


@pytest.mark.parametrize("kind", ["MOVIES", "SHOWS"])
async def test_returning_anchor_reuses_hidden_list_and_replaces_items(
    db_session, test_user, test_user2, kind
):
    recs, (anchor, previous, current) = await _fixture(db_session, kind)
    owner = test_user.guid
    rebuild = recs.rebuild_because_you_watched_lists
    (first,) = await rebuild(owner, kind)
    (other,) = await rebuild(test_user2.guid, kind)
    assert first.context_item_guid == anchor.guid
    assert first.guid != other.guid
    assert (
        await db_session.scalar(
            select(ListItem.item_guid).where(ListItem.list_guid == first.guid)
        )
        == previous.guid
    )

    recs._recent_anchors.return_value = []
    assert await rebuild(owner, kind) == []
    await db_session.refresh(first)
    await db_session.refresh(other)
    assert first.deleted_at and other.deleted_at is None

    recs._recent_anchors.return_value = [anchor]
    recs._score_candidates.return_value = []
    assert await rebuild(owner, kind) == []
    assert first.deleted_at
    recs._score_candidates.return_value = [
        SimpleNamespace(guid=current.guid, score=1.0)
    ]
    (restored,) = await rebuild(owner, kind)
    assert restored.guid == first.guid and restored.deleted_at is None
    ids = await db_session.scalars(select(List.guid).where(List.owner_guid == owner))
    assert ids.all() == [first.guid]
    items = await db_session.scalars(
        select(ListItem.item_guid).where(ListItem.list_guid == first.guid)
    )
    assert items.all() == [current.guid]


@pytest.mark.parametrize(
    "protected",
    [
        "personal",
        "personal_deleted",
        "deleted",
        "manual",
        "public",
        "unrelated",
        "disabled",
        "wrong_title",
    ],
)
async def test_rebuild_ignores_protected_rows_even_with_the_same_source(
    db_session, test_user, protected
):
    recs, (anchor, other, _) = await _fixture(db_session)
    owner = test_user.guid
    (row,) = await recs.rebuild_because_you_watched_lists(owner, "SHOWS")
    if protected in ("personal", "personal_deleted"):
        row.list_type = ListType.USER
    if protected == "public":
        row.visibility = ListVisibility.PUBLIC
    if protected == "manual":
        row.auto_update = False
    if protected == "disabled":
        row.is_active = False
    if protected == "unrelated":
        row.context_item_guid = None
    if protected == "wrong_title":
        row.context_item_guid = other.guid
    if protected in ("deleted", "personal_deleted"):
        await ListService(db_session).delete(row)
    if protected == "personal_deleted":
        assert row.auto_update
    row.name = "Preserve"
    await db_session.commit()
    was_deleted = row.deleted_at is not None

    for anchors in ([], [anchor]):
        recs._recent_anchors.return_value = anchors
        assert await recs.rebuild_because_you_watched_lists(owner, "SHOWS") == []
        await db_session.refresh(row)
        assert row.name == "Preserve"
        assert (row.deleted_at is not None) == was_deleted
        assert row.item_count == 1


async def test_rotation_stays_within_one_media_type(db_session, test_user):
    movies, _ = await _fixture(db_session, "MOVIES")
    shows, _ = await _fixture(db_session, "SHOWS")
    (movie_row,) = await movies.rebuild_because_you_watched_lists(
        test_user.guid, "MOVIES"
    )
    (show_row,) = await shows.rebuild_because_you_watched_lists(test_user.guid, "SHOWS")
    movies._recent_anchors.return_value = []
    await movies.rebuild_because_you_watched_lists(test_user.guid, "MOVIES")
    await db_session.refresh(movie_row)
    await db_session.refresh(show_row)
    assert movie_row.deleted_at and show_row.deleted_at is None
