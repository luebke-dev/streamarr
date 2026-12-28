import pytest

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.libraries.types.movies import MovieLibraryPlugin
from streamarr.modules.libraries.types.shows import ShowLibraryPlugin


@pytest.mark.asyncio
async def test_movie_parser_groups_versions_parts_and_provider_ids():
    parsed = await MovieLibraryPlugin().extract_metadata_from_filename(
        "Arrival (2016) [tmdbid-329865] - 2160p.mkv"
    )
    multipart = await MovieLibraryPlugin().extract_metadata_from_filename(
        "Arrival (2016) cd2.mkv"
    )

    assert parsed["title"] == "Arrival"
    assert parsed["year"] == 2016
    assert parsed["external_ids"] == {"tmdb": "329865"}
    assert parsed["version_label"] == "2160p"
    assert multipart["title"] == "Arrival"
    assert multipart["part_number"] == "2"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "title", "year"),
    [
        ("The Legend of 1900 (1998).mkv", "The Legend of 1900", 1998),
        ("The.Legend.of.1900.1998.1080p.BluRay.mkv", "The Legend of 1900", 1998),
        ("1917 (2019).mkv", "1917", 2019),
        ("2001.A.Space.Odyssey.1968.2160p.mkv", "2001 A Space Odyssey", 1968),
        ("1984.mkv", "1984", None),
        ("Title.1998.1080p.BluRay.2022.mkv", "Title", 1998),
    ],
)
async def test_movie_years_in_titles_survive_both_parsers(name, title, year):
    local = await MovieLibraryPlugin().extract_metadata_from_filename(name)
    release = ReleaseParser.parse_movie_release(name)
    assert local["title"] == release.title == title
    assert local.get("year") == release.year == year


@pytest.mark.asyncio
async def test_show_parser_understands_episode_ranges():
    parsed = await ShowLibraryPlugin().extract_metadata_from_filename(
        "Show.Name.S01E01-E03.1080p.mkv"
    )

    assert parsed["season"] == 1
    assert parsed["episode"] == 1
    assert parsed["episode_end"] == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        (
            "Example (2017) - S01E01 - Pilot [Codec x265 German DL][WEBDL-1080p][EAC3 5.1][h265]-RDR.mkv",
            "Pilot",
        ),
        (
            "Example.S02E108.The.Last.Chapter.1080p.WEB-DL.AVC-GROUP.mkv",
            "The Last Chapter",
        ),
        ("Example - 1x01 - Charlotte's Web.mkv", "Charlotte's Web"),
        ("Example.S03E08.720p.WEB.mkv", "Episode 8"),
    ],
)
async def test_episode_label_skips_series_and_release_tags(filename, expected):
    info = await ShowLibraryPlugin().extract_metadata_from_filename(filename)
    assert info["title"] == expected


@pytest.mark.asyncio
async def test_video_release_tags_are_shared_but_weights_and_3d_are_specific():
    movies, shows = MovieLibraryPlugin(), ShowLibraryPlugin()
    title = "Example.3D.1080p.WEB-DL.x264.AC3-GROUP.mkv"
    movie = await movies.extract_release_metadata(title)
    episode = await shows.extract_release_metadata(title)
    assert movie == {**episode, "is_3d": True}
    assert "is_3d" not in episode
    assert movie["resolution"] == movie["quality"] == "1080p"
    assert episode["audio_codec"] == episode["audio_codecs"][0]
    assert await shows.score_release(episode) > await movies.score_release(movie)
    for plugin in (movies, shows):
        blocked = {"blocked_groups": ["GROUP"], "hdr_bonus": 500}
        assert (
            await plugin.score_release(
                {"release_group": "group", "is_hdr": True}, blocked
            )
            == 0
        )
