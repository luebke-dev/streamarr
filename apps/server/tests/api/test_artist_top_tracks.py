"""Account isolation and real API paths for music popularity."""

from uuid import uuid4

import httpx

from streamarr.integrations.listenbrainz import provider as lb
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.metadata.services.metadata import MetadataService
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.settings.services.store import SettingsService

PROVIDER = "/api/metadata/providers/listenbrainz"


async def test_provider_credentials_are_validated_encrypted_masked_and_removable(
    client, db_session, admin_headers, user_headers, monkeypatch
):
    token = str(uuid4())

    def respond(request):
        assert request.url.path == "/1/validate-token"
        return httpx.Response(
            200, json={"valid": request.headers["Authorization"] == "Token " + token}
        )

    monkeypatch.setattr(
        lb,
        "make_async_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    path = PROVIDER + "/config"
    assert (await client.get(path, headers=user_headers)).status_code == 403
    failed = await client.put(
        path, headers=admin_headers, json={"config": {"user_token": "unknown"}}
    )
    assert failed.status_code == 400
    assert "unknown" not in failed.text
    saved = await client.put(
        path, headers=admin_headers, json={"config": {"user_token": token}}
    )
    assert saved.status_code == 200 and token not in saved.text
    store = SettingsService(db_session)
    key = "plugin.listenbrainz.user_token"
    encrypted = await store.get(key)
    assert encrypted and token not in encrypted
    masked = await client.get(path, headers=admin_headers)
    assert masked.json()["config"]["user_token"]
    assert token not in masked.text and encrypted not in masked.text
    body = {"config": masked.json()["config"]}
    test = await client.post(PROVIDER + "/test", headers=admin_headers, json=body)
    assert test.json()["success"]
    assert (await client.put(path, headers=admin_headers, json=body)).status_code == 200
    assert await store.get(key) == encrypted
    await store.set(key, "corrupt")
    assert await MetadataService(db_session).artist_popularity(str(uuid4())) == []
    assert (
        await client.put(
            path, headers=admin_headers, json={"config": {"user_token": ""}}
        )
    ).status_code == 200
    assert await store.get(key) is None


async def test_top_tracks_are_personal_local_and_primary(
    client, db_session, test_user, test_user2, user_headers, monkeypatch
):
    artist = MediaItem(media_type=MediaType.ARTISTS, title="Example-Band")
    artist_id = str(uuid4())
    db_session.add(
        MediaExternalId(
            media_item=artist, provider="musicbrainz_artist", external_id=artist_id
        )
    )
    album = MediaItem(media_type=MediaType.ALBUMS, parent=artist, title="Source")
    tracks = [
        MediaItem(
            media_type=MediaType.SONGS,
            title=f"Track {i}",
            parent=album,
            extra_data={
                "artist": "Guest feat. Example-Band"
                if i == 2
                else "Example‐Band feat. Guest"
            },
        )
        for i in range(25)
    ]
    db_session.add_all(tracks)
    await db_session.flush()
    for i, track in enumerate(tracks):
        if i != 3:
            db_session.add(
                MediaFile(
                    file_path=f"/music/private/{i}.flac", media_item_guid=track.guid
                )
            )
        if i < 5:
            db_session.add(
                ViewingHistory(
                    user_guid=test_user2.guid if i == 1 else test_user.guid,
                    media_item_guid=track.guid,
                    progress_seconds=5,
                    is_completed=i != 4,
                )
            )
    await db_session.commit()
    url = f"/api/media/artists/{artist.guid}/top-tracks"
    assert (await client.get(url)).status_code in (401, 403)
    assert (
        await client.get(
            url.replace(str(artist.guid), str(album.guid)), headers=user_headers
        )
    ).status_code == 404
    local = await client.get(url, headers=user_headers)
    assert local.status_code == 200
    assert local.headers["cache-control"] == "private, no-store"
    assert local.json()["source"] == "personal"
    assert [row["title"] for row in local.json()["tracks"]] == ["Track 0"]
    assert "/music/private" not in local.text

    async def lookup(_self, mbid):
        assert mbid == artist_id
        return [{"id": str(uuid4()), "title": f"Track {i}"} for i in range(25)]

    monkeypatch.setattr(MetadataService, "artist_popularity", lookup)
    ranked = await client.get(url, headers=user_headers)
    assert ranked.json()["source"] == "listenbrainz"
    songs = ranked.json()["tracks"]
    assert [s["title"] for s in songs] == [
        f"Track {i}" for i in range(21) if i not in (2, 3)
    ]
    assert all(s["availability_status"] == "available" for s in songs)
    assert "/music/private" not in ranked.text
