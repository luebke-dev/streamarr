import logging
import re
from typing import Any

import httpx

from streamarr.infrastructure.http.http import make_async_client
from streamarr.modules.metadata.providers.base import (
    MetadataBase,
    NormalizedMetadata,
    translation_fields,
)
from streamarr.modules.metadata.providers.response_cache import CatalogCache
from streamarr.shared.media_languages import metadata_language
from streamarr.shared.retry import http_with_retries

logger = logging.getLogger(__name__)

_collections = CatalogCache()

# Fallback language when a caller doesn't pass one. Callers that have the
# configured system locale (SettingsService.get_locale) should pass it; this is
# only the last-resort default. (metadata stays free of a services import.)
_DEFAULT_LANGUAGE = "de-DE"


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _country_of(language: str | None) -> str:
    """Country code implied by a locale (``de-DE`` → ``DE``)."""
    if language and "-" in language:
        return language.rsplit("-", 1)[-1].upper()
    return _DEFAULT_LANGUAGE.rsplit("-", 1)[-1]


def _trailer_data(videos: object) -> dict:
    """Preserve TMDB identity, language and cut. Never trust a provider URL."""
    if not isinstance(videos, dict) or not isinstance(videos.get("results"), list):
        return {}
    rows = []
    for raw in videos["results"]:
        if not isinstance(raw, dict):
            continue
        key = raw.get("key")
        kind = str(raw.get("type") or "").lower()
        if (
            raw.get("site") != "YouTube"
            or kind not in {"trailer", "teaser"}
            or not isinstance(key, str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{11}", key)
        ):
            continue
        rows.append(
            {
                "provider": "tmdb",
                "site": "YouTube",
                "id": str(raw.get("id") or key),
                "key": key,
                "type": kind,
                "name": str(raw.get("name") or kind.title())[:256],
                "iso_639_1": raw.get("iso_639_1"),
                "official": raw.get("official") is True,
                "published_at": raw.get("published_at"),
            }
        )
    return {"tmdb_trailers": rows}


class TMDB(MetadataBase):
    # TMDB allows ~40 requests per 10 seconds
    DEFAULT_MAX_RETRIES = 5
    DEFAULT_RETRY_DELAY = 1.0  # Base delay in seconds

    def __init__(
        self,
        api_key: str,
        language: str = _DEFAULT_LANGUAGE,
        client: httpx.AsyncClient | None = None,
        max_retries: int = DEFAULT_MAX_RETRIES,
        retry_delay: float = DEFAULT_RETRY_DELAY,
    ) -> None:
        self.base_url = "https://api.themoviedb.org/3"
        self.api_key = api_key
        self.language = language
        self.client = client or make_async_client(base_url=self.base_url)
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self._owns_client = client is None

    def get_name(self) -> str:
        """Get the plugin name."""
        return "TMDB"

    def get_config_schema(self) -> dict[str, Any]:
        """Get configuration schema for TMDB."""
        return {
            "api_key": {
                "type": "password",
                "label": "API Key",
                "hint": "Your TMDB API Key (Bearer Token)",
                "required": True,
                "placeholder": "Enter your TMDB API key",
                "info_text": "Get API Key at: https://www.themoviedb.org/settings/api",
                "info_link": "https://www.themoviedb.org/settings/api",
            }
        }

    async def search(self, query: str, **kwargs) -> list[dict[str, Any]]:
        """
        Search for movies or shows.

        Args:
            query: Search query string
            **kwargs: Additional parameters like 'year', 'media_type' (movie/tv)

        Returns:
            list[dict]: Search results
        """
        media_type = kwargs.get("media_type", "movie")
        year = kwargs.get("year")
        return await self.search_movies(query, year) if media_type == "movie" else []

    async def get_details(self, media_id: str | int, **kwargs) -> dict[str, Any]:
        """
        Get detailed information about a movie or show.

        Args:
            media_id: The TMDB ID
            **kwargs: Additional parameters like 'media_type' (movie/tv)

        Returns:
            dict: Detailed media information
        """
        media_type = kwargs.get("media_type", "movie")
        if media_type == "movie":
            return await self.get_movie_details(str(media_id))
        else:
            return await self.get_show_details(str(media_id))

    async def _request(self, endpoint: str, params: dict | None = None):
        """Call TMDB and return the parsed JSON, or {} on failure / exhaustion.

        Retry/backoff/rate-limit handling lives in utils.retry.http_with_retries;
        this wrapper just builds the request closure and unwraps the optional
        ``result`` envelope some endpoints use.
        """

        async def do_request() -> httpx.Response:
            return await self.client.get(
                f"{self.base_url}/{endpoint}",
                params={"language": self.language, **(params or {})},
                headers={"Authorization": f"Bearer {self.api_key}"},
            )

        try:
            response = await http_with_retries(
                do_request,
                max_retries=self.max_retries,
                base_delay=self.retry_delay,
                log_label=f"TMDB {endpoint}",
            )
        except Exception as exc:
            logger.warning("TMDB request failed for %s: %s", endpoint, exc)
            return {}
        if response is None or response.status_code >= 400:
            if response is not None:
                logger.warning(
                    "TMDB request failed for %s: HTTP %s",
                    endpoint,
                    response.status_code,
                )
            return {}
        try:
            data = response.json()
        except ValueError as exc:
            logger.warning("TMDB invalid JSON for %s: %s", endpoint, exc)
            return {}
        return data.get("result", data) if isinstance(data, dict) else data

    async def get_trending(self, media_type: str, **kwargs) -> list[dict]:
        """
        Get trending media items.

        Args:
            media_type: Type of media ('movie' or 'show')
            **kwargs: Additional parameters

        Returns:
            list[dict]: List of trending media items
        """
        if media_type.lower() in ["show", "shows", "tv", "series"]:
            return await self.get_trending_shows()
        elif media_type.lower() in ["movie", "movies", "film", "films"]:
            return await self.get_trending_movies()
        else:
            raise ValueError(f"Unsupported media type: {media_type}")

    async def get_trending_shows(self):
        logger.info("Fetching trending shows")
        result = await self._request(endpoint="trending/tv/day")
        return result

    async def get_trending_movies(self):
        result = await self._request(endpoint="trending/movie/day")
        return result

    def _video_languages(self) -> str:
        language = (self.language or _DEFAULT_LANGUAGE).split("-")[0].lower()
        return ",".join(dict.fromkeys([language, "en", "null"]))

    async def poster_metadata(
        self, external_id: str, show: bool, *, include_credits: bool = False
    ) -> dict:
        kind = "tv" if show else "movie"
        language = self.language.split("-")[0].lower()
        languages = list(dict.fromkeys([language, "en", None]))
        ratings = "content_ratings" if show else "release_dates"
        credits_key = "aggregate_credits" if show else "credits"
        parts = [ratings, "images", "videos"]
        if include_credits:
            parts.append(credits_key)
        raw = await self._request(
            f"{kind}/{external_id}",
            params={
                "append_to_response": ",".join(parts),
                "include_video_language": self._video_languages(),
                "include_image_language": ",".join(
                    lang or "null" for lang in languages
                ),
            },
        )
        if not raw or str(raw.get("id")) != str(external_id):
            return {}
        images = raw.get("images") or {}

        def best(key):
            entries = images.get(key) or []
            return next(
                (
                    image["file_path"]
                    for lang in languages
                    for image in entries
                    if image.get("iso_639_1") == lang and image.get("file_path")
                ),
                None,
            )

        return {
            **({"credits": raw.get(credits_key) or {}} if include_credits else {}),
            **_trailer_data(raw.get("videos")),
            "poster_path": raw.get("poster_path") or best("posters"),
            "backdrop_path": raw.get("backdrop_path") or best("backdrops"),
            "logo_path": best("logos"),
            "content_rating": self.extract_certification(
                raw, kind, _country_of(self.language)
            ),
        }

    async def get_movie_details(
        self,
        id: str | int,
        include_external_ids: bool = True,
        *,
        include_translations: bool = False,
    ):
        logger.info(f"Fetching details for movie {id}")
        params = {}
        append_parts = []
        if include_external_ids:
            append_parts.append("external_ids")
        append_parts.append("credits")
        append_parts.append("release_dates")
        append_parts.append("videos")
        if include_translations:
            append_parts.append("translations")
        params["append_to_response"] = ",".join(append_parts)
        params["include_video_language"] = self._video_languages()
        result = await self._request(
            endpoint=f"movie/{id}", params=params if params else None
        )
        return result

    async def get_movie_credits(self, id: str):
        result = await self._request(endpoint=f"movie/{id}/credits")
        return result

    async def get_movie_external_ids(self, id: str):
        result = await self._request(endpoint=f"movie/{id}/external_ids")
        return result

    async def get_movie_membership(self, movie_id: int) -> dict:
        """Look up membership when a search result has no detailed metadata yet."""
        endpoint = f"movie/{movie_id}"
        key = _collections.key(endpoint, {"language": self.language})
        data = _collections.get(key)
        if data is None:
            data = await self._request(endpoint)
            if not isinstance(data, dict) or data.get("id") != movie_id:
                return {}
            if "belongs_to_collection" in data:
                _collections.put(
                    key, {"belongs_to_collection": data["belongs_to_collection"]}
                )
        membership = data.get("belongs_to_collection")
        return membership if isinstance(membership, dict) else {}

    async def get_collection(self, collection_id: int) -> dict:
        """Cache public, localized TMDB data only. Access and sources vary by viewer."""
        endpoint = f"collection/{collection_id}"
        key = _collections.key(endpoint, {"language": self.language})
        if data := _collections.get(key):
            return data
        data = await self._request(endpoint)
        if (
            not isinstance(data, dict)
            or data.get("id") != collection_id
            or not isinstance(data.get("parts"), list)
        ):
            return {}
        if data["parts"]:
            _collections.put(key, data)
        return data

    async def get_show_credits(self, id: str):
        result = await self._request(endpoint=f"tv/{id}/aggregate_credits")
        return result

    async def get_movie_similar(self, id: str, page: int = 1):
        return await self._request(
            endpoint=f"movie/{id}/similar", params={"page": page}
        )

    async def get_movie_recommendations(self, id: str, page: int = 1):
        return await self._request(
            endpoint=f"movie/{id}/recommendations", params={"page": page}
        )

    async def get_show_similar(self, id: str, page: int = 1):
        return await self._request(endpoint=f"tv/{id}/similar", params={"page": page})

    async def get_show_recommendations(self, id: str, page: int = 1):
        return await self._request(
            endpoint=f"tv/{id}/recommendations", params={"page": page}
        )

    async def get_show_details(
        self,
        id: str | int,
        include_external_ids: bool = True,
        *,
        include_translations: bool = False,
    ):
        params = {}
        append_parts = []
        if include_external_ids:
            append_parts.append("external_ids")
        append_parts.append("aggregate_credits")
        append_parts.append("content_ratings")
        append_parts.append("videos")
        if include_translations:
            append_parts.append("translations")
        params["append_to_response"] = ",".join(append_parts)
        params["include_video_language"] = self._video_languages()
        result = await self._request(
            endpoint=f"tv/{id}", params=params if params else None
        )
        return result

    @staticmethod
    def extract_certification(
        details: dict, media_type: str, preferred_country: str = "DE"
    ) -> str | None:
        """Pull the best-matching age-rating string from a TMDB details blob.

        Prefers ``preferred_country`` (from the configured locale), falls back to
        US, then takes the first non-empty cert seen. Works for movies
        (``release_dates.results[*].release_dates[*].certification``) and shows
        (``content_ratings.results[*].rating``).
        """
        preferred = (preferred_country, "US")

        def _first_non_empty(entries: list[str]) -> str | None:
            for cert in entries:
                if cert:
                    return cert
            return None

        if media_type == "movie":
            results = (details.get("release_dates") or {}).get("results") or []
            by_country = {
                r.get("iso_3166_1"): [
                    rd.get("certification", "") for rd in (r.get("release_dates") or [])
                ]
                for r in results
            }
        else:
            results = (details.get("content_ratings") or {}).get("results") or []
            by_country = {r.get("iso_3166_1"): [r.get("rating", "")] for r in results}

        for country in preferred:
            cert = _first_non_empty(by_country.get(country) or [])
            if cert:
                return cert

        for entries in by_country.values():
            cert = _first_non_empty(entries)
            if cert:
                return cert
        return None

    async def get_normalized_details(
        self, media_id: str | int, media_type: str = "movie", **kwargs
    ) -> NormalizedMetadata:
        """Fetch details and return in normalized format."""
        from streamarr.shared.age_rating import parse_min_age

        show = media_type in ("tv", "show", "shows")
        if not show and media_type not in ("movie", "movies"):
            return self._normalize(await self.get_details(media_id), media_type)

        fetch = self.get_show_details if show else self.get_movie_details
        raw = await fetch(media_id, include_translations=True)
        if not raw or ("id" in raw and str(raw["id"]) != str(media_id)):
            return NormalizedMetadata()
        cert = self.extract_certification(
            raw, "tv" if show else "movie", _country_of(self.language)
        )
        extra = dict(raw)
        extra.update(_trailer_data(extra.pop("videos", None)))
        description = _text(raw.get("overview"))
        bundle = extra.pop("translations", None)
        translations = (
            self._translations(bundle, media_id) if bundle is not None else None
        )
        if description:
            extra["description_language"] = self.language
        elif translations:
            # TMDB returns an empty overview when the requested locale is missing.
            for locale in (self.language, raw.get("original_language"), "en"):
                language = metadata_language(locale)
                if text := translations.get(language, {}).get("description"):
                    description = text
                    extra["description_language"] = language
                    break
        return NormalizedMetadata(
            title=raw.get("name" if show else "title"),
            original_title=raw.get("original_name" if show else "original_title"),
            description=description,
            tagline=_text(raw.get("tagline")),
            release_date=raw.get("first_air_date" if show else "release_date"),
            poster_path=raw.get("poster_path"),
            backdrop_path=raw.get("backdrop_path"),
            content_rating=cert,
            min_age=parse_min_age(cert),
            credits=raw.get("aggregate_credits" if show else "credits") or {},
            seasons=(raw.get("seasons") or []) if show else [],
            extra=extra,
            translations=translations,
        )

    def _localized(self, fields: dict) -> dict:
        if self.language and fields.get("overview"):
            return {**fields, "description_language": self.language}
        return fields

    async def get_show_external_ids(self, id: str):
        result = await self._request(endpoint=f"tv/{id}/external_ids")
        return result

    async def get_show_season(self, id: str | int, season_number: str):
        result = await self._request(endpoint=f"tv/{id}/season/{season_number}")
        if isinstance(result, dict):
            result = self._localized(result)
            if isinstance(result.get("episodes"), list):
                result = {
                    **result,
                    "episodes": [
                        self._localized(ep)
                        for ep in result["episodes"]
                        if isinstance(ep, dict)
                    ],
                }
        return result

    async def get_popular_shows(self):
        result = await self._request(endpoint="tv/popular")
        return result

    async def get_popular_movies(self):
        result = await self._request(endpoint="movie/popular")
        return result

    async def get_top_rated_movies(self):
        result = await self._request(endpoint="movie/top_rated")
        return result

    async def get_now_playing_movies(self):
        result = await self._request(endpoint="movie/now_playing")
        return result

    async def get_now_playing_shows(self):
        result = await self._request(endpoint="tv/airing_today")
        return result

    async def get_top_rated_shows(self):
        result = await self._request(endpoint="tv/top_rated")
        return result

    async def get_upcoming_movies(self):
        result = await self._request(endpoint="movie/upcoming")
        return result

    async def search_movies(self, query: str, year: int | None = None):
        params: dict[str, str | int] = {"query": query}
        if year:
            params["year"] = year
        result = await self._request(endpoint="search/movie", params=params)
        return result

    async def search_shows(self, query: str, year: int | None = None):
        """Search TV series by title, optionally pinned to a first-air year."""
        params: dict[str, str | int] = {"query": query}
        if year:
            params["first_air_date_year"] = year
        return await self._request(endpoint="search/tv", params=params)

    async def alternative_titles(self, media_id: str | int, media_type: str = "movie"):
        """Every regional title TMDB knows for one entry.

        Search returns only the localised and the original title. A library
        often uses neither — "Bicycle Thieves" is "Fahrraddiebe" in de-DE and
        "Ladri di biciclette" in the original — and the name it does use lives
        in this list.
        """
        segment = "movie" if media_type == "movie" else "tv"
        return await self._request(endpoint=f"{segment}/{media_id}/alternative_titles")

    async def find_by_external_id(self, external_id: str, source: str):
        """Resolve a foreign provider id to TMDB entries.

        ``source`` is a TMDB ``external_source`` value (``tvdb_id``,
        ``imdb_id``, ...). Unlike a title search this is an exact lookup, so
        it is the preferred path whenever the library already carries such an
        id — Sonarr-style folder names embed ``[tvdbid-...]``, for instance.
        """
        return await self._request(
            endpoint=f"find/{external_id}", params={"external_source": source}
        )

    async def get_person_details(self, person_id: str):
        """Get detailed person info including biography, birthday, etc."""
        result = await self._request(endpoint=f"person/{person_id}")
        return result

    async def get_person_combined_credits(self, person_id: str):
        """Get all movie and TV credits for a person."""
        result = await self._request(endpoint=f"person/{person_id}/combined_credits")
        return result

    async def get_translations(
        self, tmdb_id: int | str, media_type: str = "movie"
    ) -> dict[str, dict]:
        """
        Fetch all available translations for a movie or TV show.

        Args:
            tmdb_id: TMDB ID
            media_type: "movie" or "tv"

        Returns:
            Dict of language_code → {title, description, tagline}
            e.g. {"de": {"title": "...", "description": "..."}, "en": {...}}
        """
        endpoint = f"{media_type}/{tmdb_id}/translations"
        return self._translations(await self._request(endpoint), tmdb_id)

    @staticmethod
    def _translations(data: object, tmdb_id: int | str) -> dict[str, dict]:
        if not isinstance(data, dict) or (
            "id" in data and str(data["id"]) != str(tmdb_id)
        ):
            return {}

        entries = data.get("translations")
        if not isinstance(entries, list):
            return {}
        translations = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            fields = entry.get("data")
            if isinstance(fields, dict):
                translations.append(
                    (
                        entry.get("iso_639_1", ""),
                        {**fields, "title": fields.get("title") or fields.get("name")},
                    )
                )
        return translation_fields(translations)

    async def close(self) -> None:
        """Clean up plugin resources."""
        if self._owns_client and self.client:
            await self.client.aclose()

    async def validate_config(self, config: dict[str, Any]) -> dict[str, Any]:
        """
        Validate TMDB configuration.

        Args:
            config: Configuration dictionary with 'api_key'

        Returns:
            dict: Validation result with 'valid' (bool), 'errors' (list of str)
        """
        errors = []

        # Check if api_key is provided
        api_key = config.get("api_key", "").strip()
        if not api_key:
            errors.append("TMDB API key is required")
            return {"valid": False, "errors": errors}

        # Test the API key by making a simple request
        try:
            test_client = httpx.AsyncClient(timeout=10.0)
            response = await test_client.get(
                "https://api.themoviedb.org/3/configuration",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            await test_client.aclose()

            if response.status_code == 401:
                errors.append("Invalid TMDB API key - authentication failed")
            elif response.status_code != 200:
                errors.append(f"TMDB API returned status code {response.status_code}")
        except httpx.TimeoutException:
            errors.append("Connection to TMDB API timed out")
        except httpx.HTTPError as e:
            errors.append(f"Failed to connect to TMDB API: {str(e)}")
        except Exception as e:
            errors.append(f"Unexpected error while validating TMDB API key: {str(e)}")

        return {"valid": len(errors) == 0, "errors": errors}


# Export plugin class for loader
PLUGIN_CLASS = TMDB
