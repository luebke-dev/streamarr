"""Different catalog songs can point to the same album via different mirrors."""

from uuid import uuid4

from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.media.models.media import (
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)


async def offers(db, *, tracks=3, kind="artist_album", title="Night Music"):
    artist = MediaItem(media_type=MediaType.ARTISTS, title="Two-Tone Choir")
    album = MediaItem(media_type=MediaType.ALBUMS, parent=artist, title=title)
    target = Downloader(
        guid=uuid4(),
        type="usenet_downloader",
        label=str(uuid4()),
        host="http://example.test",
    )
    db.add_all([target, album])
    await db.flush()
    songs, links = [], []
    for track in range(tracks):
        song = MediaItem(
            guid=uuid4(),
            media_type=MediaType.SONGS,
            title=f"Track {track + 1}",
            sequence_number=track + 1,
            parent=album,
        )
        release = MediaRelease(
            media_item_guid=song.guid,
            title=f"{title}-{track}.FLAC",
            release_metadata={"match_type": kind},
        )
        link = MediaReleaseLink(
            link_type="nzb",
            link=f"https://example.test/{song.guid}.nzb",
            release=release,
        )
        db.add_all([song, link])
        songs.append(song)
        links.append(link)
    await db.commit()
    return target, album, songs, links


def pending(target, link, priority=5):
    return Download(
        guid=uuid4(),
        type=MediaType.SONGS.value,
        status=DownloadStatus.PENDING,
        title="A track",
        priority=priority,
        downloader_id=target.guid,
        media_release_link_guid=link.guid,
    )
