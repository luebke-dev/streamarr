"""Replay history retains individual runs without changing resume or sharing account data."""

from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import select

from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.playback.services.viewing_history import ViewingHistoryService
from streamarr.modules.users.services.user import UserService

BASE = "/api/viewing-history"


async def _report(client, headers, item, position, session, event="progress"):
    response = await client.post(
        f"{BASE}/{item.guid}/{event}",
        headers=headers,
        json={
            "client_session_id": session,
            "position_seconds": position,
            "duration_seconds": 200,
        },
    )
    assert response.status_code == 200
    return response.json()["history"]


async def _history(client, headers, **filters):
    result = await client.get(BASE, headers=headers, params=filters)
    assert result.status_code == 200
    return result.json()


@pytest.mark.parametrize("kind", [MediaType.MOVIES, MediaType.EPISODES])
async def test_history_separates_replays_not_device_changes(
    client, db_session, test_user, user_headers, kind
):
    item = MediaItem(media_type=kind, title="Another day")
    db_session.add(item)
    await db_session.commit()
    first = await _report(client, user_headers, item, 0, "tv", "playing")
    await _report(client, user_headers, item, 57, "tv")
    again = await _report(client, user_headers, item, 57, "phone", "playing")
    assert again["guid"] == first["guid"]
    await _report(client, user_headers, item, 198, "phone")
    await _report(client, user_headers, item, 200, "phone", "stopped")
    done = (await _history(client, user_headers))["items"][0]
    assert done["is_completed"]

    second = await _report(client, user_headers, item, 0, "next", "playing")
    assert second["guid"] != first["guid"]
    await _report(client, user_headers, item, 47, "next")
    await _report(client, user_headers, item, 200, "phone", "stopped")
    await _report(client, user_headers, item, 55, "next", "stopped")
    result = await _history(client, user_headers, per_page=1)
    assert result["total"] == 2 and result["total_pages"] == 2
    latest = result["items"][0]
    assert (latest["guid"], latest["play_number"], latest["play_count"]) == (
        second["guid"],
        2,
        2,
    )
    assert latest["progress_seconds"] == 55
    earlier = (await _history(client, user_headers, per_page=1, page=2))["items"][0]
    assert earlier["guid"] == first["guid"]
    assert earlier["play_number"] == 1 and earlier["play_count"] == 2
    assert earlier["last_watched_at"] == done["last_watched_at"]
    assert earlier["progress_seconds"] == 200
    assert (await _history(client, user_headers, status="completed"))["total"] == 1
    assert (await _history(client, user_headers, status="in_progress"))["total"] == 1
    assert (await _history(client, user_headers, current_only=True))["total"] == 1
    status = await client.get(f"/api/media/{item.guid}/user-data", headers=user_headers)
    assert status.json()["playback_position_seconds"] == 55
    stats = (await client.get(BASE + "/stats", headers=user_headers)).json()
    assert stats == await UserService(db_session).get_user_stats(test_user.guid)
    assert stats["total_watched"] == 2 and stats["total_watch_time_seconds"] == 255
    assert stats["completed_content"] == stats["in_progress_content"] == 1
    if kind == MediaType.MOVIES:
        assert stats["total_movies_watched"] == 1
    else:
        assert stats["total_episodes_watched"] == 1
    # Delete one play. Earlier plays stay in history without becoming active again.
    result = await client.delete(f"{BASE}/{second['guid']}", headers=user_headers)
    assert result.status_code == 204
    assert (await _history(client, user_headers, current_only=True))["items"] == []
    assert (await _history(client, user_headers))["items"][0]["guid"] == first["guid"]


async def test_personal_ranks_count_runs_and_exclude_partial_or_other_users(
    db_session, test_user, test_user2, user_headers, client
):
    artist = MediaItem(title="Band", media_type=MediaType.ARTISTS)
    album = MediaItem(title="Day", media_type=MediaType.ALBUMS, parent=artist)
    first, second = [
        MediaItem(media_type=MediaType.SONGS, title=name, parent=album)
        for name in ("Loop", "Once")
    ]
    db_session.add_all([first, second])
    await db_session.flush()
    for track in (first, second):
        db_session.add(
            MediaFile(
                file_path=f"/private/{track.guid}.flac", media_item_guid=track.guid
            )
        )
    # Previous versions only retained the last position. It is still a valid play.
    db_session.add(
        ViewingHistory(
            user_guid=test_user.guid,
            media_item_guid=first.guid,
            is_completed=True,
            progress_seconds=10,
            duration_seconds=10,
            last_watched_at=datetime(2023, 1, 1),
        )
    )
    db_session.add(
        ViewingHistory(
            user_guid=test_user2.guid, media_item_guid=second.guid, is_completed=True
        )
    )
    await db_session.commit()

    async def report(track, play, pos, fresh=True):
        row = await client.post(
            BASE,
            headers=user_headers,
            json={
                "content_type": "music",
                "song_guid": str(track.guid),
                "playback_id": play,
                "from_start": fresh,
                "progress_seconds": pos,
                "duration_seconds": 10,
            },
        )
        assert row.status_code == 200
        return row.json()["guid"]

    key = str(uuid4())
    replay = await report(first, key, 10)
    assert await report(first, key, 10) == replay
    await report(second, str(uuid4()), 10)
    current = await report(first, str(uuid4()), 3)
    assert current != replay
    assert await report(first, key, 10) == replay
    history = await _history(client, user_headers, content_guid=first.guid)
    assert history["total"] == 3
    assert history["items"][0]["progress_seconds"] == 3
    assert [row["play_number"] for row in history["items"]] == [3, 2, 1]
    assert history["items"][-1]["last_watched_at"].startswith("2023-01-01")
    url = f"/api/media/artists/{artist.guid}/top-tracks"
    ranked = await client.get(url, headers=user_headers)
    assert [row["title"] for row in ranked.json()["tracks"]] == ["Loop", "Once"]
    assert (
        await client.delete(f"{BASE}/{replay}", headers=user_headers)
    ).status_code == 204
    ranked = await client.get(url, headers=user_headers)
    assert [row["title"] for row in ranked.json()["tracks"]] == ["Once", "Loop"]


async def test_new_game_launch_and_rejoin_have_distinct_meanings(db_session, test_user):
    game = MediaItem(title="Sport", media_type=MediaType.GAMES)
    db_session.add(game)
    await db_session.commit()
    service = ViewingHistoryService(db_session)
    keys = (test_user.guid, game.guid)
    await service.start_game(*keys, "a")
    await service.save_game_time(*keys, "a", 90)
    await service.start_game(*keys, "a")
    assert (await service.get_history_entry(*keys)).progress_seconds == 90
    await service.start_game(*keys, "b")
    await service.save_game_time(*keys, "b", 29)
    await service.save_game_time(*keys, "a", 120)
    rows = await db_session.scalars(
        select(ViewingHistory).where(ViewingHistory.media_item_guid == game.guid)
    )
    assert {row.is_current: row.progress_seconds for row in rows} == {
        True: 29,
        False: 90,
    }


async def test_seek_manual_changes_and_preferences_do_not_count_as_replays(
    db_session, user_headers, client
):
    movie = MediaItem(title="Example", media_type=MediaType.MOVIES)
    db_session.add(movie)
    await db_session.commit()
    await _report(client, user_headers, movie, 190, "same")
    await _report(client, user_headers, movie, 32, "same")
    await _report(client, user_headers, movie, 200, "same", "stopped")
    url = f"/api/media/{movie.guid}/user-data"
    for played in [False, True]:
        result = await client.put(
            url,
            headers=user_headers,
            json={"is_played": played, "selected_audio_language": "fr"},
        )
        assert result.status_code == 200
    assert (await _history(client, user_headers))["total"] == 1
    await _report(client, user_headers, movie, 2, "different", "playing")
    assert (await client.get(url, headers=user_headers)).json()[
        "selected_audio_language"
    ] == "fr"
    assert (await _history(client, user_headers))["total"] == 2
