import pytest

from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.artwork.overlays.service import OverlayService


@pytest.mark.asyncio
async def test_series_uses_only_own_episode_files(db_session):
    show = MediaItem(title="Show", media_type=MediaType.SHOWS)
    other = MediaItem(title="Other", media_type=MediaType.SHOWS)
    db_session.add_all([show, other])
    await db_session.flush()
    season = MediaItem(
        title="Season", media_type=MediaType.SEASONS, parent_guid=show.guid
    )
    db_session.add(season)
    await db_session.flush()
    for parent, height, codec in [
        (show, 720, "h264"),
        (season, 1080, "HEVC"),
        (other, 2160, "av1"),
    ]:
        ep = MediaItem(
            title="Episode", media_type=MediaType.EPISODES, parent_guid=parent.guid
        )
        db_session.add(ep)
        await db_session.flush()
        db_session.add(
            MediaFile(
                media_item_guid=ep.guid,
                file_path=f"/{height}.mkv",
                height=height,
                codec=codec,
            )
        )
    await db_session.flush()
    service = OverlayService(db_session)
    item = await service._load_item(show.guid)
    context = await service.render_context(item)
    assert context["has_files"]
    assert context["resolution.height"] == 1080
    assert context["resolution.label"] == "1080p"
    assert set(context["codecs.video"]) == {"h264", "hevc"}
    assert item.files == []


@pytest.mark.asyncio
async def test_poster_and_backdrop_survive_each_other_and_recover_missing_output(
    db_session, tmp_path, monkeypatch
):
    from pathlib import Path
    from unittest.mock import AsyncMock

    from PIL import Image

    from streamarr.modules.artwork.models.overlay import OverlayTarget, OverlayTemplate
    from streamarr.modules.artwork.services.image_cache import ImageCacheService

    movie = MediaItem(
        title="Film",
        media_type=MediaType.MOVIES,
        poster_path="/poster.jpg",
        backdrop_path="/wide.jpg",
    )
    db_session.add(movie)
    for target in OverlayTarget:
        db_session.add(
            OverlayTemplate(
                name=target.value,
                target=target,
                elements=[
                    {"type": "text", "text": target.value, "x": "left", "y": "top"}
                ],
            )
        )
    await db_session.flush()
    base = tmp_path / "source.jpg"
    Image.new("RGB", (480, 720)).save(base)
    cache = ImageCacheService(cache_root=tmp_path)
    monkeypatch.setattr(cache, "get_original", AsyncMock(return_value=base))
    service = OverlayService(db_session, image_cache=cache)
    guid = movie.guid
    try:
        poster = await service.apply(guid, target=OverlayTarget.POSTER)
        wide = await service.apply(guid, target=OverlayTarget.BACKDROP)
        assert poster.rendered and wide.rendered
        assert poster.output_path != wide.output_path
        assert Path(poster.output_path).is_file()
        Path(poster.output_path).unlink()
        assert (await service.apply(guid, target=OverlayTarget.POSTER)).rendered
        assert Path(wide.output_path).is_file()
        assert Path(poster.output_path).is_file()
    finally:
        await cache.close()
