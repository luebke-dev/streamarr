"""
Release matching service for Sonarr/Radarr-style title matching.

This service provides intelligent matching of release titles against media items,
similar to how Sonarr and Radarr match releases.
"""

import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from difflib import SequenceMatcher
from typing import Any

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.music.services.tracks import music_key
from streamarr.shared.dates import publication_time, release_timestamp

logger = logging.getLogger(__name__)

# Title-match confidence scores / thresholds (0..1). Named so matching
# behaviour is tunable and auditable instead of scattered magic literals.
SCORE_EXACT_TITLE = 0.95  # normalized titles are equal
SCORE_TITLE_AND_YEAR = 0.85  # title matches and the year agrees
SCORE_LENIENT_MATCH = 0.7  # fuzzy / season-pack acceptance
MATCH_THRESHOLD = 0.6  # generic is_match cutoff
FUZZY_MATCH_THRESHOLD = 0.55  # lenient fuzzy cutoff (games/books)

# Stopwords dropped when comparing game/ROM titles by token containment, so
# article reordering ("Legend of Zelda, The") and joiners don't matter.
_TITLE_STOPWORDS = frozenset(
    {"the", "a", "an", "of", "and", "or", "to", "in", "on", "vs", "de", "la", "le"}
)

_ROMAN_PARTS = {
    numeral: str(number)
    for number, numeral in enumerate("i ii iii iv v vi vii viii ix x xi xii".split(), 1)
}
_PART_WORDS = {
    word: str(number)
    for words in (
        "one two three four five six seven eight nine ten",
        "eins zwei drei vier funf sechs sieben acht neun zehn",
    )
    for number, word in enumerate(words.split(), 1)
}


def _movie_title_key(title: str) -> str:
    """Keep title numbers significant, including 'Part II' and 'Teil 2'."""
    words = ReleaseParser.normalize_title(title).split()
    for i in range(1, len(words)):
        words[i] = _ROMAN_PARTS.get(words[i], words[i])
        if words[i - 1] in {"part", "teil", "pt"}:
            words[i] = _PART_WORDS.get(words[i], words[i])
    return re.sub(r"\b(?:part|teil|pt) ?(?=\d+\b)", "", " ".join(words))


def _without_article(title: str) -> str:
    return re.sub(r"^(?:the|a|an|der|die|das) ", "", title)


def _movie_candidate(name: str, year: int | None, key: str) -> tuple[str, int | None]:
    # A year-shaped title suffix may be the only number before quality tags.
    # Only restore it when the catalog explicitly contains that number.
    if year and key == f"{name} {year}":
        return key, None
    if name != key:
        name = re.sub(r" (?:3d|4k|uhd)$", "", name)
    return name, year


def _game_words(title: str) -> list[str]:
    value = unicodedata.normalize("NFKD", title.casefold())
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    words = re.findall(r"[^\W_]+", value.replace("'", "").replace("’", ""))
    return [_ROMAN_PARTS.get(w, w) for w in words if w not in _TITLE_STOPWORDS]


def game_title_matches(release: str, game: str) -> bool:
    """Keep title order and short sequel numbers, even with ROM prefixes and reordered articles."""
    words = _game_words(release)
    expected = _game_words(game)
    if not expected:
        return False
    size = len(expected)
    for start, word in enumerate(words):
        if word != expected[0] or words[start : start + size] != expected:
            continue
        end = start + size
        # A following part number identifies a different game. Versions such
        # as v1.2 and four-digit release years may follow a complete title.
        if end == len(words) or not re.fullmatch(r"[1-9]\d?", words[end]):
            return True
    return False


@dataclass
class MatchResult:
    """Result of a release match attempt."""

    is_match: bool
    score: float  # 0.0 to 1.0, higher is better match
    match_type: str  # "exact", "normalized", "fuzzy", "year", "id", "no_match"
    details: dict[str, Any]


class ReleaseMatcher:
    """
    Matches release titles against media items using multiple strategies.

    Match priority (highest to lowest):
    1. External ID match (IMDB, TVDB, TMDB) - score 1.0
    2. Exact title match - score 0.95
    3. Normalized title match - score 0.90
    4. Title + year match - score 0.85
    5. Fuzzy title match (>= 85% similarity) - score based on similarity
    6. No match - score 0.0
    """

    # Minimum similarity threshold for fuzzy matching
    FUZZY_THRESHOLD = 0.80

    # Score bonuses
    YEAR_MATCH_BONUS = 0.05
    SEASON_EPISODE_MATCH_BONUS = 0.10

    # Rejection patterns (Sonarr-inspired)
    _RAW_DISK_RE = re.compile(
        r"\b(DISC|BDMV|VIDEO_TS|ISO|VOB|COMPLETE\.BLURAY)\b", re.IGNORECASE
    )
    _MULTI_SEASON_RE = re.compile(
        r"\bS\d{1,2}\s*[-–]\s*S\d{1,2}\b", re.IGNORECASE
    )

    # Minimum size for video releases (50 MB) — smaller is likely a sample
    MIN_VIDEO_SIZE_BYTES = 50 * 1024 * 1024

    @classmethod
    def should_reject_release(
        cls,
        release: dict[str, Any],
        is_single_episode: bool = False,
        media_release_date: str | None = None,
        is_book: bool = False,
        is_music: bool = False,
    ) -> str | None:
        """
        Check if a release should be rejected before scoring.

        Args:
            release: Release dictionary from indexer
            is_single_episode: Whether searching for a single episode
            media_release_date: ISO date string of the media's release/air date
            is_book: True when matching for an ebook/audiobook — disables the
                video-style minimum-size filter (a real EPUB can be 200 KB).

        Returns rejection reason string, or None if release is acceptable.
        """
        title = release.get("title", "")
        size = release.get("size", 0)

        # Reject samples (< 50 MB for video content). Skip for books — eBooks
        # are legitimately tiny and would otherwise be 100% rejected.
        if not (is_book or is_music) and size and 0 < size < cls.MIN_VIDEO_SIZE_BYTES:
            return "too_small_likely_sample"

        # Reject raw disc images
        if cls._RAW_DISK_RE.search(re.sub(r'(?i)\bdisc\b', '', title) if is_music else title):
            return "raw_disk_image"

        # Reject multi-season packs when searching for a single episode
        if is_single_episode and cls._MULTI_SEASON_RE.search(title):
            return "multi_season_pack"

        # Compare the interval directly to avoid underflow near datetime.min.
        media_date = release_timestamp(media_release_date)
        if media_date:
            published = publication_time(release)
            if published and media_date - published > timedelta(days=14):
                return "release_too_old_for_media"

        return None

    @classmethod
    def match_movie_release(
        cls,
        release_title: str,
        movie_title: str,
        movie_year: int | None = None,
        alternate_titles: list[str] | None = None,
        imdb_id: str | None = None,
        release_imdb_id: str | None = None,
        tmdb_id: str | None = None,
        release_tmdb_id: str | None = None,
    ) -> MatchResult:
        """
        Match a release title against a movie.

        Args:
            release_title: The full release title to match
            movie_title: The movie's title
            movie_year: The movie's release year
            alternate_titles: Alternative titles for the movie
            imdb_id: The movie's IMDB ID
            release_imdb_id: IMDB ID from the release (if provided by indexer)
            tmdb_id: The movie's TMDB ID
            release_tmdb_id: TMDB ID from the release (if provided by indexer)

        Returns:
            MatchResult with match status and score
        """
        # Parse the release title
        parsed = ReleaseParser.parse_movie_release(release_title)
        all_titles = dict.fromkeys([movie_title, *(alternate_titles or [])])

        details = {
            "parsed_title": parsed.title,
            "parsed_year": parsed.year,
            "movie_title": movie_title,
            "movie_year": movie_year,
        }

        # A conflicting ID is a veto even if another provider agrees.
        identity = cls._movie_identity(imdb_id, release_imdb_id, tmdb_id, release_tmdb_id)
        if identity == "conflict":
            return MatchResult(False, 0.0, "no_match", {**details, "reason": "id_mismatch"})

        # Missing dates are common for upcoming sequels. Fuzzy matching or
        # substring containment alone cannot identify such a movie.
        release_key = _movie_title_key(parsed.title)
        best_match = MatchResult(
            is_match=False, score=0.0, match_type="no_match", details=details
        )

        for title in all_titles:
            key = _movie_title_key(title)
            name, year = _movie_candidate(release_key, parsed.year, key)
            if re.findall(r"\d+", name) != re.findall(r"\d+", key):
                continue
            if identity:
                return MatchResult(True, 1.0, "id", {**details, "matched_by": identity})
            actual, expected = _without_article(name), _without_article(key)
            same_name = actual.replace(" ", "") == expected.replace(" ", "")
            # A matching year allows typos, never an extra subtitle.
            if not same_name and (
                not year or year != movie_year or actual.count(" ") != expected.count(" ")
            ):
                continue
            match = cls._match_title(
                name, key, year, movie_year, allow_partial=same_name
            )
            if match.score > best_match.score:
                best_match = match
                best_match.details = {**details, "matched_title": title}

            # If we got an exact match, no need to continue
            if match.match_type == "exact":
                break

        return best_match

    @classmethod
    def _movie_identity(
        cls,
        imdb_id: object,
        release_imdb_id: object,
        tmdb_id: object,
        release_tmdb_id: object,
    ) -> str | None:
        matched = None
        for provider, normalize, expected, actual in (
            ("imdb_id", cls._normalize_imdb_id, imdb_id, release_imdb_id),
            ("tmdb_id", cls._numeric_id, tmdb_id, release_tmdb_id),
        ):
            expected_id = normalize(expected)
            actual_id = normalize(actual)
            if expected_id and actual_id:
                if expected_id != actual_id:
                    return "conflict"
                matched = matched or provider
        return matched

    @classmethod
    def match_book_release(
        cls,
        release_title: str,
        book_title: str,
        author: str | None = None,
    ) -> MatchResult:
        """Match a release title against an ebook/audiobook.

        Indexers return book titles in many shapes — ``Author.Last.First.Title.Words.YEAR.eBook-GROUP``,
        ``Title (Audiobook) [Narrator]``, etc. We strip the common
        format/group tags and accept fuzzy hits on title with optional
        author bonus, similar to how games are matched.
        """
        import re
        clean = release_title
        # Drop format / source tags
        clean = re.sub(
            r"\b(EPUB|MOBI|AZW3|PDF|CBR|CBZ|RETAiL|RETAIL|Audiobook|MP3|M4B|FLAC|Unabridged|Abridged|eBook|ebook)\b",
            " ", clean, flags=re.IGNORECASE,
        )
        # Drop release groups like -NODE, -DiVER, -KAT etc.
        clean = re.sub(r"-[A-Z][A-Za-z0-9]+\s*$", " ", clean)
        # Drop bracketed extras
        clean = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", clean)
        # Year tags inside the release name confuse fuzzy matching slightly,
        # but they help when present, so leave them for the title matcher.
        clean = re.sub(r"[._]+", " ", clean).strip()

        details = {
            "release_title": release_title,
            "cleaned_title": clean,
            "book_title": book_title,
            "author": author,
        }

        match = cls._match_title(clean, book_title, None, None)

        # Match a noisy edition only with the title words in order AND the
        # author's surname. An author by itself cannot identify a book.
        if author and author.strip() and not match.is_match:
            tokens = [t for t in re.findall(r"[^\W_]+", book_title.casefold()) if len(t) >= 4]
            release_words = re.findall(r"[^\W_]+", clean.casefold())
            surname = author.casefold().split()[-1]
            significant = [word for word in release_words if len(word) >= 4]
            if len(tokens) >= 2 and surname in release_words and any(
                significant[i:i + len(tokens)] == tokens for i in range(len(significant))
            ):
                match = MatchResult(True, SCORE_LENIENT_MATCH, "fuzzy", details)

        # Author boost: cleaned title contains the author name → strong signal
        if author and author.lower() in clean.lower() and match.score >= FUZZY_MATCH_THRESHOLD:
            match.score = max(match.score, SCORE_LENIENT_MATCH)
            match.is_match = match.is_match or match.score >= MATCH_THRESHOLD
            details["author_match"] = True

        # Lenient threshold for books — title noise from author/series/year
        # tags often pushes a real match below the default cutoff.
        if not match.is_match and match.score >= FUZZY_MATCH_THRESHOLD:
            match = MatchResult(
                is_match=True,
                score=match.score,
                match_type="fuzzy",
                details={**details, "note": "lenient book match"},
            )
        elif match.is_match:
            match.details = details

        return match

    @classmethod
    def match_game_release(
        cls,
        release_title: str,
        game_title: str,
        game_year: int | None = None,
        game_platforms: set[str] | frozenset[str] | None = None,
    ) -> MatchResult:
        """Match a release title against a game.

        Games differ from movies/shows in two ways that this handles:

        1. **Platform.** A game exists on many platforms (N64 ROM, SNES ROM, PC
           port, …). When ``game_platforms`` (canonical slugs) is given and the
           release's title names a platform NOT in that set, the release is
           rejected — e.g. a "PC-Port" release never matches an N64-only game.
           A release with no platform tag (common for no-intro ROM names) is
           NOT rejected; it falls through to title matching.
        2. **no-intro / TOSEC naming.** ROM releases reorder the article
           ("Legend of Zelda, The - …") and append edition/region text, so a
           plain fuzzy score often falls short. Compare the significant words
           in order so an unrelated subtitle cannot pass as a match.
        """
        from streamarr.modules.gaming.services.game_platforms import (
            platform_from_release_title,
        )

        details = {
            "release_title": release_title,
            "game_title": game_title,
            "game_year": game_year,
        }

        if not game_title_matches(release_title, game_title):
            return MatchResult(
                False, 0.0, "no_match", {**details, "note": "different game"}
            )

        # Standalone add-ons and soundtracks are not the requested game.
        # Keep bundles ("Game + DLC") and titles containing these words.
        words = re.sub(r"[._-]+", " ", release_title.casefold())
        extra = re.search(
            r"\b(?:soundtrack|ost|trainer|patch|update|dlc|artbook|keygen|crackfix|dedicated server)\b",
            words,
        )
        if (
            extra
            and not re.search(rf"\b{extra.group()}\b", game_title.casefold())
            and not re.search(r"(?:\+|&|\b(?:with|incl|includes|including|plus)\b)\s*(?:all\s*)?$", words[:extra.start()])
        ):
            return MatchResult(
                is_match=False, score=0.0, match_type="no_match",
                details={**details, "note": "non-game or standalone add-on"},
            )

        # 1) Platform gate — reject a release whose named platform isn't one of
        # the game's. Only rejects when the release actually names a platform.
        if game_platforms:
            rel_platform = platform_from_release_title(release_title)
            if rel_platform is not None and rel_platform not in game_platforms:
                return MatchResult(
                    is_match=False,
                    score=0.0,
                    match_type="no_match",
                    details={**details, "note": f"platform {rel_platform} not in {sorted(game_platforms)}"},
                )
            details["release_platform"] = rel_platform

        # Strip common game release artifacts for matching
        clean = release_title
        clean = re.sub(r'[._-]v?\d+\.\d+[\.\d]*', ' ', clean)
        clean = re.sub(r'\b(REPACK|RELOADED|CODEX|GOG|PLAZA|SKIDROW|FitGirl|DODI|RUNE|KaOs|Steam|Rip|Repack|UPDATE|DLC|Bonus|Content|MULTi\d+|PC[-_. ]?Port)\b', ' ', clean, flags=re.IGNORECASE)
        clean = re.sub(r'\([^)]*\)', ' ', clean)   # (Europe), (En,Fr,De), (From X GB) ...
        clean = re.sub(r'\[[^\]]*\]', ' ', clean)  # [!], [b1] ...
        clean = re.sub(r'[._-]+', ' ', clean).strip()
        details["cleaned_title"] = clean

        # Use the standard title matcher with the cleaned release title
        match = cls._match_title(clean, game_title, None, game_year)

        if match.is_match:
            match.details = details
            return match

        # Lenient fuzzy threshold
        if match.score >= FUZZY_MATCH_THRESHOLD:
            return MatchResult(
                is_match=True, score=match.score, match_type="fuzzy",
                details={**details, "note": "lenient game match"},
            )

        # The ordered identity check above also covers No-Intro article
        # reordering and non-Latin titles that the fuzzy normalizer drops.
        return MatchResult(True, max(match.score, 0.8), "token_subset", details)

    @classmethod
    def match_episode_release(
        cls,
        release_title: str,
        show_title: str,
        season: int,
        episode: int,
        show_year: int | None = None,
        alternate_titles: list[str] | None = None,
        tvdb_id: str | None = None,
        release_tvdb_id: str | None = None,
    ) -> MatchResult:
        """
        Match a release title against a TV episode.

        Args:
            release_title: The full release title to match
            show_title: The show's title
            season: The season number to match
            episode: The episode number to match
            show_year: The show's premiere year
            alternate_titles: Alternative titles for the show
            tvdb_id: The show's TVDB ID
            release_tvdb_id: TVDB ID from the release (if provided by indexer)

        Returns:
            MatchResult with match status and score
        """
        # Parse the release title
        parsed = ReleaseParser.parse_show_release(release_title)
        all_titles = [show_title] + (alternate_titles or [])

        details = {
            "parsed_title": parsed.title,
            "parsed_season": parsed.season,
            "parsed_episode": parsed.episode,
            "parsed_year": parsed.year,
            "show_title": show_title,
            "expected_season": season,
            "expected_episode": episode,
            "is_season_pack": parsed.is_season_pack,
        }

        # 1. Check TVDB ID match (highest priority if season/episode also match)
        if tvdb_id and release_tvdb_id:
            if str(tvdb_id) == str(release_tvdb_id):
                # Still need to verify season/episode
                if cls._season_episode_matches(
                    parsed.season, parsed.episode, parsed.episode_end, season, episode
                ):
                    return MatchResult(
                        is_match=True,
                        score=1.0,
                        match_type="id",
                        details={**details, "matched_by": "tvdb_id"},
                    )

        # 2. Check season/episode first (must match for any TV release)
        if not cls._season_episode_matches(
            parsed.season, parsed.episode, parsed.episode_end, season, episode
        ):
            # Season/episode doesn't match - not a valid release for this episode
            return MatchResult(
                is_match=False,
                score=0.0,
                match_type="no_match",
                details={
                    **details,
                    "reason": "season/episode mismatch",
                },
            )

        # Try matching against all titles
        best_match = MatchResult(
            is_match=False, score=0.0, match_type="no_match", details=details
        )

        for title in all_titles:
            match = cls._match_title(
                parsed.title,
                title,
                parsed.year,
                show_year,
            )

            # Add bonus for matching season/episode
            if match.is_match:
                match.score = min(1.0, match.score + cls.SEASON_EPISODE_MATCH_BONUS)

            if match.score > best_match.score:
                best_match = match
                best_match.details = {**details, "matched_title": title}

            # If we got an exact match, no need to continue
            if match.match_type == "exact":
                break

        # A season number alone is shared by unrelated shows. Require a
        # title match before accepting a pack without a matching TVDB ID.
        if parsed.is_season_pack and best_match.is_match:
            return MatchResult(
                is_match=True,
                score=SCORE_LENIENT_MATCH,
                match_type="season_pack",
                details={**best_match.details, "matched_by": "season_pack"},
            )

        return best_match

    @classmethod
    def match_music_release(
        cls,
        release_title: str,
        artist: str,
        album_title: str | None = None,
        song_title: str | None = None,
        release_year: int | None = None,
    ) -> MatchResult:
        """Require both the artist and the requested album or track.

        Artist-only matches or prefix matches can queue a different record.
        Keep non-Latin titles and significant numbers when matching scene names.
        """
        parsed = ReleaseParser.parse_music_release(release_title)
        actual_artist, actual_title = music_key(parsed.artist), music_key(parsed.title)
        expected = music_key(artist)
        details = {"parsed_artist": parsed.artist, "parsed_title": parsed.title, "year": parsed.year}
        if expected and (not actual_artist or actual_artist == expected):
            for kind, title in (("album", album_title), ("song", song_title)):
                wanted = music_key(title or "")
                if not wanted:
                    continue
                target = wanted if actual_artist else f"{expected} {wanted}"
                if actual_title == target:
                    score = SCORE_EXACT_TITLE
                    if parsed.year and parsed.year == release_year:
                        score += cls.YEAR_MATCH_BONUS
                    return MatchResult(True, score, f"artist_{kind}", details)
        return MatchResult(False, 0.0, "no_match", details)

    @classmethod
    def _match_title(
        cls,
        release_title: str,
        media_title: str,
        release_year: int | None,
        media_year: int | None,
        *,
        allow_partial: bool = True,
    ) -> MatchResult:
        """
        Match a parsed release title against a media title.

        Returns the best match result with appropriate score.
        """
        # Normalize both titles
        norm_release = ReleaseParser.normalize_title(release_title)
        norm_media = ReleaseParser.normalize_title(media_title)

        if not norm_release or not norm_media:
            return MatchResult(
                is_match=False,
                score=0.0,
                match_type="no_match",
                details={"reason": "empty title after normalization"},
            )

        # Hard reject: year mismatch when both years are known and
        # the year is NOT part of the media title (e.g. "2001" in "Scrubs"
        # title means wrong series, but "2001" in "2001: A Space Odyssey" is fine)
        if release_year and media_year and release_year != media_year:
            year_in_title = str(media_year) in media_title or str(release_year) in media_title
            if not year_in_title:
                return MatchResult(
                    is_match=False,
                    score=0.0,
                    match_type="no_match",
                    details={
                        "reason": "year_mismatch",
                        "release_year": release_year,
                        "media_year": media_year,
                    },
                )

        year_bonus = cls.YEAR_MATCH_BONUS if release_year and release_year == media_year else 0
        details = {"normalized_release": norm_release, "normalized_media": norm_media}
        exact = norm_release == norm_media
        if exact or (allow_partial and (norm_release in norm_media or norm_media in norm_release)):
            score = SCORE_EXACT_TITLE if exact else SCORE_TITLE_AND_YEAR
            return MatchResult(
                is_match=True,
                score=min(1.0, score + year_bonus),
                match_type="exact" if exact else "partial",
                details=details,
            )

        similarity = SequenceMatcher(None, norm_release, norm_media).ratio()
        if similarity >= cls.FUZZY_THRESHOLD:
            return MatchResult(
                is_match=True,
                score=min(1.0, similarity * 0.9 + year_bonus),
                match_type="fuzzy",
                details={**details, "similarity": similarity},
            )

        # 5. Try with year appended (some shows include year in title)
        if media_year:
            norm_media_with_year = f"{norm_media} {media_year}"
            similarity_with_year = SequenceMatcher(
                None, norm_release, norm_media_with_year
            ).ratio()
            if similarity_with_year >= cls.FUZZY_THRESHOLD:
                return MatchResult(
                    is_match=True,
                    score=similarity_with_year * 0.85,
                    match_type="fuzzy_with_year",
                    details={
                        "similarity": similarity_with_year,
                        "normalized_release": norm_release,
                        "normalized_media_with_year": norm_media_with_year,
                    },
                )

        # No match
        return MatchResult(
            is_match=False,
            score=0.0,
            match_type="no_match",
            details={
                "similarity": similarity,
                "normalized_release": norm_release,
                "normalized_media": norm_media,
            },
        )

    @classmethod
    def _season_episode_matches(
        cls,
        release_season: int | None,
        release_episode: int | None,
        release_episode_end: int | None,
        expected_season: int,
        expected_episode: int,
    ) -> bool:
        """Check if release season/episode matches expected values."""
        if release_season is None:
            return False

        if release_season != expected_season:
            return False

        # For specific episode match
        if release_episode is not None:
            if release_episode_end is not None:
                # Multi-episode release (e.g., S01E01-E03)
                return release_episode <= expected_episode <= release_episode_end
            return release_episode == expected_episode

        # Season pack (no episode number) - matches all episodes in that season
        return True

    @staticmethod
    def _numeric_id(value: object) -> str:
        # Both *znab protocols can send integers, padded strings and zero
        # placeholders. Never let a placeholder establish a match.
        digits = str(value).strip().lstrip("0")
        return digits if digits.isascii() and digits.isdecimal() else ""

    @classmethod
    def _normalize_imdb_id(cls, imdb_id: object) -> str:
        """Normalize IMDB ID to consistent format (tt1234567)."""
        digits = cls._numeric_id(str(imdb_id).strip().lower().removeprefix("tt"))
        return f"tt{digits.zfill(7)}" if digits else ""

    @staticmethod
    def _matching_candidate(
        release: dict[str, Any], title_for_match: Callable[[str], str] | None
    ) -> dict[str, Any]:
        """Only copy when an alternate episode number changes the matching title."""
        title = release.get("title")
        if title and title_for_match:
            mapped = title_for_match(title)
            if mapped != title:
                return {**release, "title": mapped}
        return release

    @classmethod
    def filter_matching_releases(
        cls,
        releases: list[dict[str, Any]],
        media_title: str,
        media_year: int | None = None,
        season: int | None = None,
        episode: int | None = None,
        alternate_titles: list[str] | None = None,
        external_ids: dict[str, str] | None = None,
        min_score: float = 0.0,
        media_release_date: str | None = None,
        artist: str | None = None,
        album_title: str | None = None,
        song_title: str | None = None,
        is_game: bool = False,
        is_book: bool = False,
        author: str | None = None,
        game_platforms: set[str] | frozenset[str] | None = None,
        title_for_match: Callable[[str], str] | None = None,
    ) -> list[tuple[dict[str, Any], MatchResult]]:
        """
        Filter a list of releases to only include matching ones.

        Args:
            releases: List of release dictionaries from indexer
            media_title: The media item's title
            media_year: The media item's year
            season: Season number (for TV shows)
            episode: Episode number (for TV shows)
            alternate_titles: Alternative titles
            external_ids: Dict of external IDs (imdb_id, tvdb_id, etc.)
            min_score: Minimum match score to include (default 0, include all matches)

        Returns:
            List of (release, MatchResult) tuples for matching releases, sorted by score
        """
        external_ids = external_ids or {}
        matching = []

        is_single_episode = season is not None and episode is not None

        for release in releases:
            candidate = cls._matching_candidate(release, title_for_match)
            release_title = candidate.get("title", "")
            if not release_title:
                continue

            # Pre-filter: reject obviously bad releases before expensive matching
            # Skip rejection for games (ISOs are valid, no video size minimums)
            if not is_game:
                rejection = cls.should_reject_release(
                    candidate,
                    is_single_episode, media_release_date,
                    is_book=is_book, is_music=artist is not None,
                )
                if rejection:
                    logger.info("Rejected release '%s': %s", release_title, rejection)
                    continue

            # Get external IDs from release if available
            release_imdb = release.get("imdb_id") or release.get("imdbid")
            release_tvdb = release.get("tvdb_id") or release.get("tvdbid")

            if is_book:
                match = cls.match_book_release(
                    release_title=release_title,
                    book_title=media_title,
                    author=author,
                )
            elif is_game:
                # Game matching — platform-aware + title-based, lenient
                match = cls.match_game_release(
                    release_title=release_title,
                    game_title=media_title,
                    game_year=media_year,
                    game_platforms=game_platforms,
                )
            elif artist is not None:
                # Music matching
                match = cls.match_music_release(
                    release_title=release_title,
                    artist=artist,
                    album_title=album_title,
                    song_title=song_title,
                    release_year=media_year,
                )
            elif season is not None and episode is not None:
                # TV show episode matching
                match = cls.match_episode_release(
                    release_title=release_title,
                    show_title=media_title,
                    season=season,
                    episode=episode,
                    show_year=media_year,
                    alternate_titles=alternate_titles,
                    tvdb_id=external_ids.get("tvdb"),
                    release_tvdb_id=release_tvdb,
                )
            else:
                # Movie matching
                match = cls.match_movie_release(
                    release_title=release_title,
                    movie_title=media_title,
                    movie_year=media_year,
                    alternate_titles=alternate_titles,
                    imdb_id=external_ids.get("imdb"),
                    release_imdb_id=release_imdb,
                    tmdb_id=external_ids.get("tmdb"),
                    release_tmdb_id=release.get("tmdb_id") or release.get("tmdbid"),
                )

            if match.is_match and match.score >= min_score:
                matching.append((release, match))
                logger.debug(
                    f"Release matched: {release_title} -> {match.match_type} "
                    f"(score: {match.score:.2f})"
                )
            else:
                logger.debug(
                    f"Release rejected: {release_title} -> {match.match_type} "
                    f"(score: {match.score:.2f})"
                )

        # Sort by match score (highest first)
        matching.sort(key=lambda x: x[1].score, reverse=True)

        return matching
