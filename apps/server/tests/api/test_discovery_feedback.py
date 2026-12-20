import pytest
from sqlalchemy import select

from streamarr.modules.collections.models.list import List, ListItem, ListItemType
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.models.person import Person
from streamarr.modules.media.services.person import PersonService
from streamarr.modules.recommendations.models.recommendation import UserProfileVector
from streamarr.modules.recommendations.services.recommendation import (
    RecommendationService,
)


async def test_exclude_and_restore(
    client, db_session, test_user, test_user2, user_headers, monkeypatch
):
    item = MediaItem(title="Hidden movie", media_type=MediaType.MOVIES)
    db_session.add(item)
    await db_session.commit()
    url = f"/api/media/{item.guid}/recommendation"
    assert (await client.get(url, headers=user_headers)).json() == {"hidden": False}
    service = RecommendationService(db_session)

    async def similar(*_args, **_kwargs):
        return [item.guid]

    monkeypatch.setattr(service, "retrieve_similar_item", similar)
    lists = ListService(db_session)
    recs = await lists.get_or_create_system_list(
        test_user.guid, update_source="rec:for_you:movies"
    )
    await lists.replace_items(recs.guid, [(item.guid, ListItemType.MOVIE, 0)])
    for hidden in [True, True, False]:
        resp = await client.put(url, params={"hidden": hidden}, headers=user_headers)
        assert resp.status_code == 200, resp.text
        assert (await client.get(url, headers=user_headers)).json() == {
            "hidden": hidden
        }
        assert bool(await service.get_similar_items(item, test_user.guid)) != hidden
        assert await service.get_similar_items(item, test_user2.guid)
        if hidden:
            assert not await db_session.scalar(
                select(ListItem).where(ListItem.list_guid == recs.guid)
            )
            assert not await service._score_candidates(
                test_user.guid, UserProfileVector(), [item.guid]
            )


async def test_person_priority_and_literal_search(db_session):
    db_session.add_all([Person(name=n) for n in ["A Lee", "Lee", "Lee Jones", "100%"]])
    await db_session.commit()
    service = PersonService(db_session)
    assert [p.name for p in await service.search(" lee ")] == [
        "Lee",
        "Lee Jones",
        "A Lee",
    ]
    assert [p.name for p in await service.search("%")] == ["100%"]


async def test_hidden_titles_do_not_train_positive_genre_weights(db_session, test_user):
    from streamarr.modules.media.models.genre import Genre

    item = MediaItem(
        title="Liked film", media_type=MediaType.MOVIES, genres=[Genre(name="Western")]
    )
    db_session.add(item)
    await db_session.commit()
    await ListService(db_session).set_liked(
        user_guid=test_user.guid, media_item=item, liked=True
    )
    service = RecommendationService(db_session)
    profile = await service.build_user_profile(test_user.guid, "MOVIES")
    assert list(profile.genre_weights.values()) == [1.0]
    await service.set_excluded(test_user.guid, item, True)
    profile = await service.build_user_profile(test_user.guid, "MOVIES")
    assert profile.genre_weights == {}


async def test_episode_history_and_votes_are_distinct_title_signals(
    db_session, test_user, test_user2
):
    from streamarr.modules.media.models.genre import Genre
    from streamarr.modules.playback.models.viewing_history import ViewingHistory

    owner = test_user.guid
    show, liked, untouched = [
        MediaItem(title=title, media_type=MediaType.SHOWS, genres=[Genre(name=title)])
        for title in ("Drama", "Comedy", "Western")
    ]
    db_session.add_all([show, liked, untouched])
    await db_session.flush()
    season = MediaItem(
        title="Season", media_type=MediaType.SEASONS, parent_guid=show.guid
    )
    db_session.add(season)
    await db_session.flush()
    for parent in (season, season, show):
        episode = MediaItem(
            title="Ep", media_type=MediaType.EPISODES, parent_guid=parent.guid
        )
        db_session.add(episode)
        await db_session.flush()
        db_session.add(
            ViewingHistory(
                user_guid=owner, media_item_guid=episode.guid, progress_seconds=60
            )
        )
    db_session.add(ViewingHistory(user_guid=owner, media_item_guid=untouched.guid))
    await db_session.commit()
    await ListService(db_session).set_liked(
        user_guid=owner, media_item=liked, liked=True
    )
    service = RecommendationService(db_session)
    assert await service._watched_guids(owner, "SHOWS") == {show.guid}
    assert [a.guid for a in await service._recent_anchors(owner, "SHOWS")] == [
        show.guid
    ]
    assert {
        a.guid
        for a in await service._recent_anchors(owner, "SHOWS", include_votes=True)
    } == {show.guid, liked.guid}
    assert not await service._recent_anchors(
        test_user2.guid, "SHOWS", include_votes=True
    )
    profile = await service.build_user_profile(owner, "SHOWS")
    assert len(profile.genre_weights) == 2
    assert all(0.45 < w < 0.55 for w in profile.genre_weights.values())
    await service.set_excluded(owner, show, True)
    assert not await service._recent_anchors(owner, "SHOWS")


async def test_scoring_handles_naive_dates_and_respects_exclusions(
    db_session, test_user
):
    from datetime import datetime

    from streamarr.modules.media.models.genre import Genre

    genre = Genre(name="Drama")
    anchor, other, hidden = [
        MediaItem(
            title=name,
            media_type=MediaType.MOVIES,
            genres=[genre],
            cast=[],
            release_date=datetime(2020, 1, 1),
            extra_data=language,
        )
        for name, language in [
            ("Anchor", "{}"),
            ("Other", '{"original_language":"de"}'),
            ("Hidden", "invalid"),
        ]
    ]
    db_session.add_all([anchor, other, hidden])
    await db_session.commit()
    service = RecommendationService(db_session)
    await service.set_excluded(test_user.guid, hidden, True)
    profile = UserProfileVector(language_weights={"de": 1.0})
    scored = await service._score_candidates(
        test_user.guid,
        profile,
        [hidden.guid, anchor.guid, other.guid],
        anchor=anchor,
        friend_hits={other.guid: 3},
    )
    assert [row.guid for row in scored] == [other.guid, anchor.guid]


@pytest.mark.parametrize(
    ("kind", "category"),
    [
        (MediaType.MOVIES, ListItemType.MOVIE),
        (MediaType.SHOWS, ListItemType.SHOW),
        (MediaType.SEASONS, ListItemType.SHOW),
        (MediaType.EPISODES, ListItemType.EPISODE),
        (MediaType.GAMES, ListItemType.GAME),
        (MediaType.ARTISTS, ListItemType.MUSIC),
        (MediaType.ALBUMS, ListItemType.MUSIC),
        (MediaType.SONGS, ListItemType.MUSIC),
        (MediaType.AUTHORS, ListItemType.BOOK),
        (MediaType.BOOKS, ListItemType.BOOK),
        (MediaType.AUDIOBOOK_CHAPTERS, ListItemType.AUDIOBOOK),
    ],
)
async def test_two_thumb_states_for_each_catalog_type(
    client, db_session, test_user, user_headers, kind, category
):
    """Feedback addresses this item, independent of playable files and parents."""
    parent_type = {
        MediaType.SEASONS: MediaType.SHOWS,
        MediaType.EPISODES: MediaType.SEASONS,
        MediaType.ALBUMS: MediaType.ARTISTS,
        MediaType.SONGS: MediaType.ALBUMS,
        MediaType.BOOKS: MediaType.AUTHORS,
        MediaType.AUDIOBOOK_CHAPTERS: MediaType.BOOKS,
    }.get(kind)
    parent = None
    if parent_type:
        parent = MediaItem(title="Parent", media_type=parent_type)
        db_session.add(parent)
        await db_session.flush()
    item = MediaItem(
        title="Title", media_type=kind, parent_guid=parent.guid if parent else None
    )
    db_session.add(item)
    await db_session.commit()
    url = f"/api/media/{item.guid}"

    async def verify(liked, hidden):
        result = await client.get(url + "/user-data", headers=user_headers)
        assert result.status_code == 200, result.text
        data = result.json()
        assert data["is_liked"] == liked
        assert data["is_recommendation_hidden"] == hidden
        assert bool(data["liked_at"]) == liked
        assert not data["is_played"]
        votes = (
            await db_session.execute(
                select(
                    List.update_source,
                    List.item_count,
                    ListItem.item_type,
                    ListItem.item_guid,
                )
                .outerjoin(ListItem, ListItem.list_guid == List.guid)
                .where(
                    List.owner_guid == test_user.guid,
                    List.update_source.in_(
                        [
                            ListService.LIKED_MEDIA_UPDATE_SOURCE,
                            ListService.EXCLUDED_MEDIA_UPDATE_SOURCE,
                        ]
                    ),
                )
            )
        ).all()
        assert sum(count for _, count, _, _ in votes) == int(liked or hidden)
        assert all(
            (guid == item.guid and entry_type == category) if count else guid is None
            for _, count, entry_type, guid in votes
        )

    await verify(False, False)
    for vote in ("up", "down", "down", "up", "up", "clear", "down", "restore"):
        if vote in ("down", "restore"):
            response = await client.put(
                url + "/recommendation",
                params={"hidden": vote == "down"},
                headers=user_headers,
            )
        else:
            send = client.delete if vote == "clear" else client.post
            response = await send(url + "/like", headers=user_headers)
        assert response.status_code == 200, response.text
        await verify(vote == "up", vote == "down")


async def test_removing_exclusion_clears_superseded_like_but_keeps_new_vote(
    client, db_session, test_user, user_headers
):
    item = MediaItem(title="Movie", media_type=MediaType.MOVIES)
    db_session.add(item)
    await db_session.commit()
    lists = ListService(db_session)
    for source in (lists.LIKED_MEDIA_UPDATE_SOURCE, lists.EXCLUDED_MEDIA_UPDATE_SOURCE):
        votes = await lists.get_or_create_system_list(
            test_user.guid, update_source=source
        )
        await lists.replace_items(votes.guid, [(item.guid, ListItemType.MOVIE, 0)])

    url = f"/api/media/{item.guid}/recommendation"
    assert await lists.get_media_feedback(test_user.guid, item.guid) == (None, True)
    cleared = await client.put(url, params={"hidden": False}, headers=user_headers)
    assert cleared.json() == {"is_liked": False, "hidden": False}
    assert await lists.get_media_feedback(test_user.guid, item.guid) == (None, False)

    await lists.set_liked(user_guid=test_user.guid, media_item=item, liked=True)
    duplicate = await client.put(url, params={"hidden": False}, headers=user_headers)
    assert duplicate.json() == {"is_liked": True, "hidden": False}


@pytest.mark.parametrize("kind", [MediaType.PHOTOS, MediaType.HOME_VIDEOS])
async def test_personal_files_do_not_accept_votes(
    client, db_session, user_headers, admin_headers, kind
):
    item = MediaItem(title="Personal", media_type=kind)
    db_session.add(item)
    await db_session.commit()
    url = f"/api/media/{item.guid}"
    for headers, status in ((user_headers, 403), (admin_headers, 422)):
        assert (await client.post(url + "/like", headers=headers)).status_code == status
        response = await client.put(
            url + "/recommendation?hidden=true", headers=headers
        )
        assert response.status_code == status
    assert not await db_session.scalar(
        select(ListItem).where(ListItem.item_guid == item.guid)
    )


async def test_feedback_is_private_and_does_not_change_favorites(
    db_session, test_user, test_user2
):
    item = MediaItem(title="Game", media_type=MediaType.GAMES)
    db_session.add(item)
    await db_session.commit()
    lists = ListService(db_session)
    service = RecommendationService(db_session)
    favorite, _ = await lists.change_favorite(test_user.guid, item.guid, "GAME", True)
    assert favorite
    await lists.set_liked(user_guid=test_user2.guid, media_item=item, liked=True)
    await service.set_excluded(test_user.guid, item, True)
    await lists.set_liked(user_guid=test_user.guid, media_item=item, liked=False)
    assert await lists.get_media_feedback(test_user.guid, item.guid) == (None, True)
    positive, excluded = await lists.get_media_feedback(test_user2.guid, item.guid)
    assert positive and not excluded
    assert await db_session.scalar(
        select(ListItem.guid).where(
            ListItem.list_guid.in_(lists.favorites_id(test_user.guid)),
            ListItem.item_guid == item.guid,
        )
    )
