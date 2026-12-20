from uuid import uuid4

import pytest

from streamarr.modules.media.models.media import (
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.playback.queries import song_sources_failed


@pytest.mark.asyncio
async def test_song_failure_requires_every_link_to_be_blocked(db_session):
    song = MediaItem(guid=uuid4(), media_type=MediaType.SONGS, title="Example")
    db_session.add(song)
    await db_session.flush()
    assert not await song_sources_failed(db_session, song.guid)
    release = MediaRelease(guid=uuid4(), media_item_guid=song.guid, title="Example")
    db_session.add(release)
    await db_session.flush()
    db_session.add(
        MediaReleaseLink(
            media_release_guid=release.guid,
            link_type="spotify",
            link="a",
            blacklisted_reason="failed",
        )
    )
    await db_session.flush()
    assert await song_sources_failed(db_session, song.guid)
    db_session.add(
        MediaReleaseLink(media_release_guid=release.guid, link_type="spotify", link="b")
    )
    await db_session.flush()
    assert not await song_sources_failed(db_session, song.guid)
    release.blacklisted_reason = "failed"
    await db_session.flush()
    assert await song_sources_failed(db_session, song.guid)
