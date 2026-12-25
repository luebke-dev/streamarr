"""Listener-specific music mixes and cross-device queue recovery."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import event

from streamarr.modules.devices.models.device import Device
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.metadata.services.metadata import MetadataService
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.shared.remote_control import MusicQueueSnapshot

MIX = "/api/music/mixes"
PREFS = "/api/users/me/playback-preferences"


async def collection(db, artist_name="Atlas", genre="Jazz", count=4):
    artist = MediaItem(media_type=MediaType.ARTISTS, title=artist_name)
    key = str(uuid4())
    db.add(
        MediaExternalId(
            media_item=artist, provider="musicbrainz_artist", external_id=key
        )
    )
    album = MediaItem(
        media_type=MediaType.ALBUMS,
        parent=artist,
        title="Origin",
        poster_path="front.png",
    )
    tracks = [
        MediaItem(
            media_type=MediaType.SONGS,
            title=f"{artist_name} No. {i}",
            parent=album,
            sequence_number=i + 1,
            extra_data={
                "artist": artist_name,
                "genre": genre,
                "duration_ms": 90000,
                "path": "private.wav",
            },
        )
        for i in range(count)
    ]
    db.add_all(tracks)
    await db.flush()
    # Only the last track is a catalog entry with no local source.
    for song in tracks[:-1]:
        db.add(
            MediaFile(file_path=f"/private/{song.guid}.flac", media_item_guid=song.guid)
        )
    await db.commit()
    return artist, key, [str(s.guid) for s in tracks]


def device(user, state, *, day=1, active=True):
    return Device(
        user_id=user.guid,
        device_id=str(uuid4()),
        is_active=active,
        device_info={
            "queue_state": state,
            "queue_saved_at": f"2026-03-{day:02d}T12:00:00Z",
        },
    )


def test_device_report_is_bounded_and_only_accepts_a_full_shuffle_permutation():
    a, b = uuid4(), uuid4()
    for payload in [
        {"index": 2},
        {"index": True},
        {"index": 1, "order": [1, 1]},
        {"index": 0, "order": [0]},
        {"index": 0, "order": [0, True]},
    ]:
        with pytest.raises(ValidationError):
            MusicQueueSnapshot(ids=[a, b], **payload)
    with pytest.raises(ValidationError):
        MusicQueueSnapshot(ids=[a] * 501, index=0)
    assert MusicQueueSnapshot(ids=[a, b], index=0).device_state(str(b)) is None


async def test_latest_own_queue_reindexes_duplicates_and_filters_missing_files(
    client, db_session, test_user, test_user2, user_headers
):
    artist, _, (first, second, third, absent) = await collection(db_session)
    url = "/api/music/queue/" + first
    assert (await client.get(url)).status_code in (401, 403)
    assert (await client.get(url, headers=user_headers)).json() is None
    other = MusicQueueSnapshot(ids=[first, third], index=0).device_state(first)
    current = MusicQueueSnapshot(
        ids=[first, absent, second, first],
        index=3,
        order=[2, 3, 1, 0],
        repeat="all",
        radio_seed=artist.guid,
    ).device_state(first)
    db_session.add_all(
        [
            device(test_user, other),
            device(test_user, current, day=2),
            device(test_user2, other, day=4),
            device(test_user, other, day=5, active=False),
            device(test_user, {"items": None}, day=6),
        ]
    )
    await db_session.commit()
    result = await client.get(url, headers=user_headers)
    assert result.status_code == 200
    assert result.headers["cache-control"] == "private, no-store"
    state = result.json()
    assert state["index"] == 2 and state["order"] == [1, 2, 0]
    assert state["repeat"] == "all" and state["radio_seed"] == str(artist.guid)
    assert [row["guid"] for row in state["tracks"]] == [first, second, first]
    assert state["tracks"][0]["artist"] == "Atlas"
    assert state["tracks"][0]["album_title"] == "Origin"
    assert "private" not in result.text
    assert (
        await client.get("/api/music/queue/" + third, headers=user_headers)
    ).json() is None


async def test_dynamic_lists_only_use_local_music_and_the_listeners_own_completed_plays(
    client,
    db_session,
    test_user,
    test_user2,
    user_headers,
):
    _, _, (a, b, c, partial, missing) = await collection(db_session, count=5)
    assert (await client.post(MIX, json={"mode": "daily"})).status_code in (401, 403)
    now = datetime.now(UTC)
    for guid, days in [(a, 15), (a, 0), (b, 21), (c, 1), (partial, 0)]:
        db_session.add(
            ViewingHistory(
                user_guid=(test_user2 if guid == c else test_user).guid,
                media_item_guid=UUID(guid),
                is_current=days != 15,
                playback_id=uuid4(),
                is_completed=guid != partial,
                progress_seconds=20,
                last_watched_at=now - timedelta(days=days),
            )
        )
    await db_session.commit()

    async def mix(mode, exclude=()):
        res = await client.post(
            MIX, headers=user_headers, json={"mode": mode, "exclude": list(exclude)}
        )
        assert res.status_code == 200
        assert missing not in res.text and "private" not in res.text
        assert res.headers["cache-control"] == "private, no-store"
        return [r["guid"] for r in res.json()["tracks"]]

    assert await mix("on_repeat") == [a, b]
    assert await mix("rediscover") == [b]
    assert set(await mix("unplayed")) == {c, partial}
    assert set(await mix("daily", [b])) == {a, c, partial}
    assert await mix("daily") == await mix("daily")


async def test_artist_and_track_radio_intersect_recommendations_with_local_access(
    client, db_session, user_headers, monkeypatch
):
    root, mbid, (seed, follow, _, absent) = await collection(db_session)
    _, neighbor, similar = await collection(db_session, "Related", "Folk")
    _, _, local = await collection(db_session, "Neighbor", "jazz")
    _, _, foreign = await collection(db_session, "Unrelated", "Indie")
    related = []

    async def lookup(_self, identifier):
        assert identifier == mbid
        return related

    monkeypatch.setattr(MetadataService, "radio_artists", lookup)

    async def radio(**data):
        return await client.post(
            MIX, headers=user_headers, json={"mode": "radio", **data}
        )

    assert (await radio()).status_code == 422
    assert (await radio(seed=absent)).status_code == 404
    result = await radio(seed=seed, exclude=[follow])
    assert result.status_code == 200
    response = result.json()
    found = {r["guid"] for r in response["tracks"]}
    assert response["source"] == "library" and response["radio_seed"] == str(root.guid)
    assert set(local[:-1]) <= found and not found.intersection(
        [seed, follow, *similar, *foreign]
    )
    related.append(neighbor)
    response = (await radio(seed=str(root.guid))).json()
    assert response["source"] == "listenbrainz"
    assert set(similar[:-1]) <= {r["guid"] for r in response["tracks"]}


async def test_library_shutdown_applies_to_mix_and_restore(
    client, user_headers, monkeypatch
):
    async def disabled(_self):
        return {MediaType.SONGS.value}

    monkeypatch.setattr(LibraryService, "get_disabled_media_types", disabled)
    assert (
        await client.post(MIX, headers=user_headers, json={"mode": "daily"})
    ).status_code == 404
    assert (
        await client.get(f"/api/music/queue/{uuid4()}", headers=user_headers)
    ).status_code == 404


async def test_album_manifest_batches_file_lookups_and_keeps_source_and_expiry(
    client,
    db_session,
    user_headers,
    test_user,
):
    _, _, songs = await collection(db_session, count=12)
    first = await db_session.get(MediaItem, UUID(songs[0]))
    first.extra_data = {"replay_gain": {"track_db": -6.5, "invalid": "/private"}}
    receiver = device(test_user, {})
    db_session.add(receiver)
    smaller = MediaFile(
        media_item_guid=UUID(songs[0]),
        file_path="/private/smaller.flac",
        file_size=5,
    )
    larger = MediaFile(
        media_item_guid=UUID(songs[0]),
        file_path="/private/larger.flac",
        file_size=50,
    )
    db_session.add_all([smaller, larger])
    await db_session.commit()
    path = f"/api/devices/{receiver.guid}/offline-items"
    expiry = "2099-12-01T10:00:00Z"
    result = await client.post(
        path + "/sync-request",
        headers=user_headers,
        json={"media_guids": [*songs, songs[0]], "expires_at": expiry},
    )
    assert result.status_code == 200 and result.json()["total"] == 12
    for changes in [
        {
            "media_guid": songs[0],
            "file_guid": str(smaller.guid),
            "status": "downloading",
        },
        {"media_guid": songs[0], "status": "ready", "progress": 100},
        {"media_guid": songs[1], "file_guid": str(larger.guid), "status": "ready"},
    ]:
        assert (
            await client.post(path, headers=user_headers, json=changes)
        ).status_code == 200

    queries = []

    def collect(_conn, _cur, statement, _params, _ctx, _many):
        if "FROM media_file" in statement or "FROM media_item" in statement:
            queries.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", collect)
    try:
        manifest = await client.get(path + "/manifest", headers=user_headers)
    finally:
        event.remove(engine, "before_cursor_execute", collect)
    assert manifest.status_code == 200 and len(queries) == 2
    data = {row["media_guid"]: row for row in manifest.json()["items"]}
    assert data[songs[0]]["file_guid"] == str(smaller.guid)
    assert data[songs[0]]["replay_gain"] == {"track_db": -6.5}
    assert data[songs[0]]["expires_at"] == expiry
    assert data[songs[1]]["file_guid"] != str(larger.guid)
    assert data[songs[-1]]["download_url"] is None
    assert "/private" not in manifest.text


async def test_partial_playback_preferences_never_reset_other_players(
    client, user_headers
):
    async def put(**data):
        return await client.put(PREFS, headers=user_headers, json=data)

    assert (await put(skip_intro_mode="auto")).status_code == 200
    result = await put(music_crossfade_seconds=5, music_replaygain="album")
    assert result.status_code == 200
    assert result.json()["skip_intro_mode"] == "auto"
    assert result.json()["music_gapless"] is True
    assert result.json()["music_autoplay"] is False
    assert (await put(music_crossfade_seconds=13)).status_code == 422
    assert (await put(music_crossfade_seconds=True)).status_code == 422
    assert (await put(music_replaygain="max")).status_code == 422
    current = await client.get(PREFS, headers=user_headers)
    assert current.json() == result.json()
