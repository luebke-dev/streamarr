"""Movie identity must hold before a release can make a film downloadable."""

import pytest

from streamarr.modules.acquisition.services.release_matcher import ReleaseMatcher
from streamarr.modules.indexers.clients.newznab import Newznab
from streamarr.modules.indexers.clients.torznab import Torznab


@pytest.mark.parametrize(
    ("title", "year", "release"),
    [
        ("Grown Ups 3", None, "Grown.Ups.2010.R5.XviD.AC3"),
        ("Grown Ups 3", None, "Grown Ups 2 (2013) 720P HQ AC3"),
        ("Grown Ups 3", None, "Grown.Ups.2.2013.720p.BRRip.x264.AC3"),
        ("A Long Journey", 2024, "A.Long.Journey.2.2024.1080p"),
        ("A Long Journey II", 2024, "A.Long.Journey.III.2024.1080p"),
        ("A Long Journey 2", 2024, "A.Long.Journey.12.2024.1080p"),
        ("A Long Journey 2", 2024, "A.Long.Journey.1080p.WEB"),
        ("A Long Journey", None, "A.Long.Journey-III"),
        ("A Long Journey", None, "A.Long.Journey-2"),
        ("A Long Journey Part 2", None, "A.Long.Journey.Part.1.1080p"),
        ("A Long Journey Part Two", 2024, "A.Long.Journey.Part.One.2024.1080p"),
        ("A Long Journey", 2024, "A.Long.Journey.Teil.Zwei.2024.1080p"),
        ("It", 2017, "Titanic.2017.1080p"),
        ("The Last Planet", 2019, "The.Last.Planet.Reborn.2019.720p"),
        ("The Last Planet", None, "The.Last.Planet.Reborn.2019.720p"),
        ("The Last Planet Reborn", None, "The.Last.Planet.2019.720p"),
        ("The Last Planet", 2024, "The.Last.Planet.2006.1080p"),
        ("Blade Runner 2049", 2017, "Blade.Runner.2017.1080p"),
    ],
)
def test_movie_identity_cannot_be_overridden_by_similarity(title, year, release):
    assert not ReleaseMatcher.match_movie_release(release, title, year).is_match


@pytest.mark.parametrize(
    ("title", "year", "release"),
    [
        ("A Long Journey 2", None, "A.Long.Journey.2.2024.1080p"),
        ("A Long Journey 2", 2024, "A.Long.Journey.2.1080p"),
        ("A Long Journey 2", None, "A.Long.Journey.II.1080p.WEB"),
        ("A Long Journey 2", None, "A.Long.Journey-2.mkv"),
        ("A Long Journey III", 2024, "A.Long.Journey.3.2024.1080p"),
        ("A Long Journey 2", 2024, "A.Long.Journey.Part.II.2024.1080p"),
        ("A Long Journey Part Two", 2024, "A.Long.Journey.2.2024.1080p"),
        ("Die lange Reise Teil Drei", 2024, "Die.Lange.Reise.III.2024.1080p"),
        ("The Last Planet", 2024, "The.Last.Planet.3D.2024.1080p"),
        ("The Last Planet", None, "Last.Planet.2019.720p"),
        ("The Last Planet", 2024, "The.Last.Planett.2024.1080p"),
        ("2001: A Space Odyssey", 1968, "2001.A.Space.Odyssey.1968.1080p"),
        ("Blade Runner 2049", 2017, "Blade.Runner.2049.2017.1080p"),
        ("Blade Runner 2049", 2017, "Blade.Runner.2049.1080p"),
        ("1917", 2019, "1917.2019.1080p"),
    ],
)
def test_movie_identity_keeps_valid_title_variants(title, year, release):
    assert ReleaseMatcher.match_movie_release(release, title, year).is_match


@pytest.mark.parametrize("client", [Newznab, Torznab])
@pytest.mark.parametrize(
    ("key", "value"),
    [("imdbid", "9876543"), ("tmdbid", 456), ("tmdbid", "00456")],
)
def test_conflicting_indexer_ids_reject_even_an_exact_title(client, key, value):
    hit = client(client=object())._result(
        {
            "title": "The.Last.Planet.2024.1080p",
            "attr": [
                {"@attributes": {"name": key, "value": value}},
                {
                    "@attributes": {
                        "name": "imdbid" if key == "tmdbid" else "tmdbid",
                        "value": "1234567" if key == "tmdbid" else "123",
                    }
                },
            ],
        }
    )
    assert not ReleaseMatcher.filter_matching_releases(
        [hit],
        "The Last Planet",
        2024,
        external_ids={"imdb": "tt1234567", "tmdb": "123"},
    )


@pytest.mark.parametrize(
    ("key", "value", "matched"),
    [
        ("imdb_id", 123, True),
        ("imdbid", "tt0000123", True),
        ("tmdbid", "0456", True),
        ("tmdb_id", 0, False),
        ("imdb_id", "tt0000000", False),
        ("imdb_id", {"value": "123"}, False),
    ],
)
def test_only_valid_ids_can_resolve_a_localized_title(key, value, matched):
    results = ReleaseMatcher.filter_matching_releases(
        [{"title": "The.Last.Planet.2024.1080p", key: value}],
        "Der letzte Planet",
        external_ids={"imdb": "tt0000123", "tmdb": "456"},
    )
    assert bool(results) is matched
