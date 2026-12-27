"""Private weekly releases, selected from trusted catalog sources."""

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from streamarr.modules.collections.models.list import RELEASE_RADAR, List, ListItem
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.metadata.providers.recordings import NewRecording
from streamarr.modules.music.services.release_radar import (
    WeeklyReleases,
    refresh_listener,
    release_friday,
)
from streamarr.modules.playback.models.viewing_history import ViewingHistory

from .test_music_listening import collection


def source():
    return SimpleNamespace(
        artist_key="musicbrainz_artist",
        recording_key="musicbrainz_recording",
        artist_id=lambda value: value,
        new_recordings=AsyncMock(),
        catalog_recording=AsyncMock(),
    )


async def listens(db, user, song, days):
    for i, day in enumerate(days):
        db.add(
            ViewingHistory(
                user_guid=user.guid,
                media_item_guid=UUID(song),
                is_current=i == 0,
                playback_id=uuid4(),
                is_completed=day is not None,
                progress_seconds=60,
                last_watched_at=datetime.now(UTC) - timedelta(days=day or 1),
            )
        )
    await db.commit()


async def test_favorites_and_plays_contribute_to_one_private_weekly_playlist(
    db_session, client, user_headers, admin_headers, test_user, test_user2
):
    db = db_session
    a, first, songs = await collection(db)
    b, second, more = await collection(db, "Other")
    _, third, rare = await collection(db, "Rare")
    await listens(db, test_user, songs[0], [1, 2, 89])
    await listens(db, test_user, rare[0], [1, 2, 91, None])
    await listens(db, test_user2, rare[0], [1, 2, 5])
    await ListService(db).change_favorite(test_user.guid, b.guid, "MUSIC", True)
    await ListService(db).change_favorite(test_user.guid, UUID(rare[0]), "MUSIC", True)
    await ListService(db).change_favorite(test_user2.guid, a.guid, "MUSIC", True)
    now = datetime.now(UTC)
    friday = release_friday(now.date())
    artist_tracks = {first: songs[-1], second: more[2]}
    expected = []
    for artist, guid in artist_tracks.items():
        track = await db.get(MediaItem, UUID(guid))
        track.extra_data = {**track.extra_data, "musicbrainz_recording": artist}
        expected.append(guid)
    await db.commit()
    provider = source()
    provider.new_recordings.side_effect = lambda artist, start, end: [
        NewRecording(artist, "First", end, "album")
    ]
    week = WeeklyReleases({"test_source": provider}, friday)
    assert await refresh_listener(db, test_user, week, now) == 2
    assert {call.args[0] for call in provider.new_recordings.await_args_list} == {
        first,
        second,
    }
    assert third not in [
        call.args[0] for call in provider.new_recordings.await_args_list
    ]
    provider.catalog_recording.assert_not_awaited()
    assert await refresh_listener(db, test_user, week, now) is None
    provider.new_recordings.assert_awaited()
    assert provider.new_recordings.await_count == 2

    response = await client.get("/api/playlists", headers=user_headers)
    assert response.status_code == 200
    [playlist] = response.json()["items"]
    assert playlist["name"] == "Release Radar"
    assert playlist["update_source"] == RELEASE_RADAR
    assert playlist["visibility"] == "PRIVATE"
    pid = playlist["guid"]
    page = await client.get(
        "/api/lists",
        headers=user_headers,
        params={
            "owner": "me",
            "update_source": RELEASE_RADAR,
            "per_page": 1,
        },
    )
    assert [item["guid"] for item in page.json()["items"]] == [pid]
    queue = await client.get(f"/api/playlists/{pid}/queue", headers=user_headers)
    assert queue.status_code == 200
    assert [item["media_item_guid"] for item in queue.json()["items"]] == expected
    for url in (f"/api/lists/{pid}", f"/api/playlists/{pid}/queue"):
        assert (await client.get(url, headers=admin_headers)).status_code in (403, 404)
    for endpoint in ("lists", "playlists"):
        edited = await client.put(
            f"/api/{endpoint}/{pid}",
            headers=user_headers,
            json={"name": "Shared", "visibility": "public"},
        )
        assert edited.status_code == 403
    assert (
        await client.delete(f"/api/lists/{pid}", headers=user_headers)
    ).status_code == 403

    # An interruption keeps the prior playlist intact. A real empty week clears it, in place.
    saved = await db.get(List, UUID(pid))
    saved.last_auto_update = now - timedelta(days=8)
    await db.commit()
    provider.new_recordings.side_effect = ConnectionError
    with pytest.raises(ConnectionError):
        await refresh_listener(
            db, test_user, WeeklyReleases({"test": provider}, friday), now
        )
    assert (
        len(
            list(
                await db.scalars(
                    select(ListItem).where(ListItem.list_guid == saved.guid)
                )
            )
        )
        == 2
    )
    provider.new_recordings.side_effect = None
    provider.new_recordings.return_value = []
    assert (
        await refresh_listener(
            db, test_user, WeeklyReleases({"test": provider}, friday), now
        )
        == 0
    )
    await db.refresh(saved)
    assert saved.item_count == 0
    assert list(
        await db.scalars(select(List.guid).where(List.update_source == RELEASE_RADAR))
    ) == [UUID(pid)]


async def test_favorite_without_any_plays_uses_an_alternative_provider_and_local_ids(
    db_session, test_user, test_user2
):
    db = db_session
    artist, _, tracks = await collection(db)
    artist.extra_data = {"another_artist_id": "artist:42"}
    provider = source()
    provider.artist_key = "another_artist_id"
    provider.recording_key = "another_recording_id"
    for user in (test_user, test_user2):
        await ListService(db).change_favorite(user.guid, artist.guid, "MUSIC", True)
    now = datetime.now(UTC)
    friday = release_friday(now.date())
    entry = NewRecording("song:99", "First", friday, "album:9")
    provider.new_recordings.return_value = [entry]
    provider.catalog_recording.return_value = UUID(tracks[-1])
    week = WeeklyReleases({"another": provider}, friday)
    assert (
        await refresh_listener(db, test_user, WeeklyReleases({}, friday), now) is None
    )
    assert await refresh_listener(db, test_user, week, now) == 1
    provider.catalog_recording.assert_awaited_once_with(db, "artist:42", entry)
    assert await refresh_listener(db, test_user2, week, now) == 1
    provider.new_recordings.assert_awaited_once_with(
        "artist:42", friday - timedelta(days=6), friday
    )
    playlists = list(
        await db.scalars(select(List).where(List.update_source == RELEASE_RADAR))
    )
    assert {p.owner_guid for p in playlists} == {test_user.guid, test_user2.guid}
    assert len({p.guid for p in playlists}) == 2


async def test_radar_budgets_are_shared_across_providers_and_do_not_repeat_recordings():
    this_week = date(2026, 1, 2)
    assert release_friday(date(2026, 1, 1)) == date(2025, 12, 26)
    assert release_friday(date(2026, 1, 8)) == this_week
    first, second = source(), source()
    second.artist_key = "catalog"

    def hits(_artist, _start, end):
        return [NewRecording(str(i), f"Title {i}", end, "album") for i in range(5)] + [
            NewRecording("future", "Future", end + timedelta(days=1), "album")
        ]

    first.new_recordings.side_effect = second.new_recordings.side_effect = hits
    artists = [
        SimpleNamespace(
            external_ids=[],
            extra_data={first.artist_key: str(i), second.artist_key: f"alt:{i}"},
        )
        for i in range(12)
    ]
    week = WeeklyReleases({"one": first, "two": second}, this_week)
    hits_ = await week.candidates(artists)
    assert len(hits_) == 30
    assert [hit.artist_id for hit in hits_[:12]] == [str(i) for i in range(12)]
    assert {hit.domain for hit in hits_} == {"one"}
    assert [hit.recording.title for hit in hits_ if hit.artist_id == "0"] == [
        "Title 0",
        "Title 1",
        "Title 2",
    ]


async def test_release_radar_job_skips_complete_week_and_retries_only_missing_users(
    db_session, test_user, test_user2, monkeypatch
):
    from contextlib import asynccontextmanager

    from streamarr.modules.recommendations.jobs import release_radar as job
    from streamarr.modules.recommendations.tasks import refresh_release_radars

    @asynccontextmanager
    async def session():
        yield db_session

    @asynccontextmanager
    async def lock(*_args, **_kwargs):
        yield True

    @asynccontextmanager
    async def registry(_service):
        yield {"test": source()}

    monkeypatch.setattr(job.sessionmanager, "session", session)
    monkeypatch.setattr(job, "tick_lock", lock)
    monkeypatch.setattr(job.MetadataService, "recording_providers", registry)
    attempted = []

    async def refresh(db, user, week, now):
        attempted.append(user.guid)
        if user.guid == test_user2.guid and attempted.count(user.guid) == 1:
            raise ConnectionError
        return await refresh_listener(db, user, week, now)

    monkeypatch.setattr(job, "refresh_listener", refresh)
    with pytest.raises(RuntimeError, match="Unable to refresh 1"):
        await refresh_release_radars()
    assert set(attempted) == {test_user.guid, test_user2.guid}
    await job.refresh_radars()
    await job.refresh_radars()
    assert attempted.count(test_user.guid) == 1
    assert attempted.count(test_user2.guid) == 2


@pytest.mark.parametrize("kind", ["artist", "album", "song"])
async def test_hidden_music_leaves_only_the_listeners_radar_now_and_next_week(
    db_session, client, user_headers, test_user, test_user2, kind
):
    db = db_session
    artist, mbid, tracks = await collection(db)
    song = await db.get(MediaItem, UUID(tracks[0]))
    song.extra_data = {**song.extra_data, "musicbrainz_recording": "recording"}
    await listens(db, test_user, tracks[0], [1, 2, 3])
    lists = ListService(db)
    provider = source()
    provider.new_recordings.side_effect = lambda _artist, _start, end: [
        NewRecording("recording", "First", end, "album")
    ]
    now = datetime.now(UTC)
    friday = release_friday(now.date())
    week = WeeklyReleases({"test": provider}, friday)
    for listener in (test_user, test_user2):
        await lists.change_favorite(listener.guid, artist.guid, "MUSIC", True)
        assert await refresh_listener(db, listener, week, now) == 1

    item = {"artist": artist.guid, "album": song.parent_guid, "song": song.guid}[kind]
    url = f"/api/media/{item}/recommendation"
    assert (
        await client.put(url, params={"hidden": True}, headers=user_headers)
    ).status_code == 200
    sizes = dict(
        (
            await db.execute(
                select(List.owner_guid, List.item_count).where(
                    List.update_source == RELEASE_RADAR
                )
            )
        )
        .tuples()
        .all()
    )
    assert sizes == {test_user.guid: 0, test_user2.guid: 1}
    assert await lists.is_in_favorites(test_user.guid, artist.guid)
    assert not await db.scalar(
        select(ListItem)
        .join(List)
        .where(List.owner_guid == test_user.guid, List.update_source == RELEASE_RADAR)
    )

    following = WeeklyReleases({"test": provider}, friday + timedelta(days=7))
    provider.new_recordings.reset_mock()
    assert await refresh_listener(db, test_user, following, now) == 0
    if kind == "artist":
        provider.new_recordings.assert_not_awaited()
    assert await refresh_listener(db, test_user2, following, now) == 1
    assert provider.new_recordings.await_args.args[0] == mbid
    assert (
        await client.put(url, params={"hidden": False}, headers=user_headers)
    ).status_code == 200
    assert await refresh_listener(db, test_user, following, now) == 1
