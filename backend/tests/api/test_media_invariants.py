import pytest

from .test_media_api import MediaFile, MediaType, _create_media_item

pytestmark = pytest.mark.asyncio


async def test_delete_preserves_shared_episode_file(
    client, db_session, test_superuser, admin_headers, tmp_path
):
    path = tmp_path / "double.mkv"
    path.write_bytes(b"demo")
    items = [
        await _create_media_item(db_session, media_type=MediaType.EPISODES)
        for _ in range(2)
    ]
    files = [MediaFile(media_item_guid=i.guid, file_path=str(path)) for i in items]
    db_session.add_all(files)
    await db_session.commit()
    r = await client.delete(
        f"/api/media/{items[0].guid}/files/{files[0].guid}?delete_from_disk=true",
        headers=admin_headers,
    )
    assert r.status_code == 204
    assert path.is_file(), "Other episode lost its file"
