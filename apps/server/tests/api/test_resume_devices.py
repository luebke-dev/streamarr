"""Cross-client contract for the shared viewing history endpoint."""

import json
import uuid

import pytest

from streamarr.modules.media.models.media import MediaItem, MediaType


@pytest.mark.parametrize(
    ("kind", "category", "locator"),
    [
        ("movie", MediaType.MOVIES, None),
        ("episode", MediaType.EPISODES, None),
        ("song", MediaType.SONGS, None),
        ("book", MediaType.BOOKS, "epubcfi(/6/4!/4/2:10)"),
        ("book", MediaType.BOOKS, "pdf:7"),
        ("book", MediaType.BOOKS, "cbz:7"),
        ("book", MediaType.BOOKS, "cbr:7"),
        ("book", MediaType.BOOKS, f"audio:{uuid.uuid4()}:48"),
    ],
)
async def test_resume_across_clients(
    client, db_session, user_headers, admin_headers, kind, category, locator
):
    media = MediaItem(title="Resume", media_type=category)
    db_session.add(media)
    await db_session.commit()
    guid = str(media.guid)
    path = "/api/viewing-history"
    params = {"content_guid": guid}
    pc = {**user_headers, "User-Agent": "Streamarr Desktop"}
    phone = {**user_headers, "User-Agent": "Streamarr Android"}
    payload = {"content_type": kind, **params}
    if locator:
        payload.update(progress_percentage=40, extra_data=json.dumps({"cfi": locator}))
    else:
        payload.update(progress_seconds=48, duration_seconds=120)
    saved = await client.post(path, headers=pc, json=payload)
    assert saved.status_code == 200
    db_session.expire_all()
    another = await client.get(path, headers=admin_headers, params=params)
    assert another.json()["items"] == []
    resumed = await client.get(path, headers=phone, params=params)
    (position,) = resumed.json()["items"]
    assert position["progress_percentage"] == pytest.approx(40)
    assert not position["is_completed"]
    assert position["reading_cfi"] == locator
    if not locator:
        assert position["progress_seconds"] == 48
