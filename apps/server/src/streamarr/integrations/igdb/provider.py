import asyncio
import logging
import re
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from streamarr.modules.metadata.providers.base import (
    NormalizedMetadata,
    TokenMetadataBase,
)

logger = logging.getLogger(__name__)

# Parent links are not interchangeable. DLC and add-ons have parent_game too.
# Only an expanded game (10) or an explicit edition of a game shares its card.
GAME_PARENT_FIELDS = "parent_game.id,parent_game.name,parent_game.alternative_names.name"
GAME_EDITION_FIELDS = (
    f"game_type,version_parent,alternative_names.name,game_localizations.name,{GAME_PARENT_FIELDS}"
)


def game_names(game: dict) -> list[str]:
    names = [game.get("name")]
    for field in ("alternative_names", "game_localizations"):
        names.extend(
            alias.get("name") for alias in game.get(field) or () if isinstance(alias, dict)
        )
    return [s.strip() for s in names if isinstance(s, str) and s.strip()]


def game_edition_data(game: dict) -> dict[str, str]:
    """Resolve provider IDs only. Neither title similarity nor a bundle groups games."""
    names = game_names(game)[1:]
    kind = game.get("game_type")
    parent = game.get("parent_game") if kind == 10 else None
    parent_id = parent.get("id") if isinstance(parent, dict) else parent
    if not parent_id and kind in (0, 10, None):
        parent_id = game.get("version_parent")
    result = {}
    if type(parent_id) is int and parent_id > 0 and parent_id != game.get("id"):
        result["igdb_edition_of"] = str(parent_id)
        if isinstance(parent, dict):
            names.extend(game_names(parent))
    if names:
        result["igdb_search_names"] = "\n".join(dict.fromkeys(names))
    return result


_GAME_RATINGS = {"USK": {0, 6, 12, 16, 18}, "PEGI": {3, 7, 12, 16, 18}}


def _game_certification(records: list[dict] | None) -> tuple[str | None, int | None]:
    """Use a named age category, never an IGDB enum ID or user review score."""
    ages: dict[str, int] = {}
    for record in records or ():
        if not isinstance(record, dict):
            continue
        organization = record.get("organization")
        category = record.get("rating_category")
        if not isinstance(organization, dict) or not isinstance(category, dict):
            continue
        authority = str(organization.get("name")).strip().upper()
        if authority not in _GAME_RATINGS:
            continue
        label = category.get("rating")
        if not isinstance(label, str):
            continue
        match = re.fullmatch(rf"(?:{authority}[ _-]*)?([0-9]{{1,2}})\+?", label.strip().upper())
        if match and (age := int(match[1])) in _GAME_RATINGS[authority]:
            ages[authority] = max(age, ages.get(authority, 0))
    for authority in _GAME_RATINGS:
        if authority in ages:
            return f"{authority} {ages[authority]}", ages[authority]
    return None, None


class IGDBUnavailable(RuntimeError):
    """An incomplete IGDB response cannot prove that a match is unique."""


class IGDB(TokenMetadataBase):
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.access_token: str | None = None
        self.token_expires_at: float | None = None
        self.base_url = "https://api.igdb.com/v4"
        self.auth_url = "https://id.twitch.tv/oauth2/token"

        if client is None:
            self.client = httpx.AsyncClient(timeout=20, transport=httpx.AsyncHTTPTransport(retries=2))
        else:
            self.client = client

    def get_name(self) -> str:
        """Get the plugin name."""
        return "IGDB"

    def get_config_schema(self) -> dict[str, Any]:
        """Get configuration schema for IGDB."""
        return {
            "client_id": {
                "type": "string",
                "label": "Client ID",
                "hint": "Your Twitch/IGDB Client ID",
                "required": True,
                "placeholder": "Enter your Twitch Client ID",
            },
            "client_secret": {
                "type": "password",
                "label": "Client Secret",
                "hint": "Your Twitch/IGDB Client Secret",
                "required": True,
                "placeholder": "Enter your Twitch Client Secret",
                "info_text": "Get credentials at: https://dev.twitch.tv/console/apps",
                "info_link": "https://dev.twitch.tv/console/apps",
            },
        }

    async def search(self, query: str, **kwargs) -> list[dict[str, Any]]:
        """
        Search for games.

        Args:
            query: Search query string
            **kwargs: Additional parameters like 'limit'

        Returns:
            list[dict]: Search results
        """
        limit = kwargs.get("limit", 10)
        return await self.search_games(query, limit, strict=kwargs.get("strict", False))

    async def get_details(self, media_id: str | int, **kwargs) -> dict[str, Any]:
        """
        Get detailed information about a game.

        Args:
            media_id: The IGDB game ID
            **kwargs: Additional parameters

        Returns:
            dict: Detailed game information
        """
        return await self.get_game_details(int(media_id))

    async def _authenticate(self) -> bool:
        """Authenticate with Twitch OAuth2 to get access token for IGDB API"""
        try:
            response = await self.client.post(
                self.auth_url,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "client_credentials",
                },
            )
            response.raise_for_status()

            data = response.json()
            self.access_token = data["access_token"]
            # Set expiry time to current time + expires_in seconds minus 5 minutes buffer
            self.token_expires_at = time.time() + data["expires_in"] - 300

            logger.info("Successfully authenticated with IGDB API")
            return True

        except Exception as e:
            logger.error("IGDB authentication failed (%s)", type(e).__name__)
            return False

    async def _post(self, endpoint: str, query: str) -> list[dict[str, Any]]:
        response = await self.client.post(
            f"{self.base_url}/{endpoint}",
            headers={
                "Client-ID": self.client_id,
                "Authorization": f"Bearer {self.access_token}",
                "Accept": "application/json",
                "Content-Type": "text/plain",
            },
            content=query,
        )
        response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise IGDBUnavailable("Invalid IGDB response")
        return rows

    async def _request(self, endpoint: str, query: str) -> list[dict[str, Any]] | dict[str, Any]:
        if not await self._ensure_authenticated():
            return {}
        try:
            return await self._post(endpoint, query)
        except Exception as exc:
            logger.warning("IGDB request to %s failed (%s)", endpoint, type(exc).__name__)
            return []

    async def catalog_query(self, endpoint: str, query: str) -> list[dict[str, Any]]:
        """Throttle batch lookups. Never treat a failed page as end of catalog."""
        for attempt in range(4):
            if not await self._ensure_authenticated():
                raise IGDBUnavailable("IGDB authentication failed")
            await asyncio.sleep(0.3 if attempt == 0 else 2 ** (attempt - 1))
            try:
                return await self._post(endpoint, query)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status == 401:
                    self.access_token = None
                elif status != 429 and status < 500:
                    raise IGDBUnavailable(f"IGDB returned {status}") from exc
            except httpx.TransportError:
                continue
            except ValueError as exc:
                raise IGDBUnavailable("Invalid IGDB response") from exc
        raise IGDBUnavailable("IGDB did not respond after retries")

    async def search_games(
        self, query: str, limit: int = 10, *, strict: bool = False
    ) -> list[dict[str, Any]]:
        """Search for games by name"""
        safe_query = self._escape_str(query)
        safe_limit = self._safe_limit(limit)
        igdb_query = f'''
        search "{safe_query}";
        fields id, name, slug, summary, storyline, first_release_date, rating, rating_count,
               {GAME_EDITION_FIELDS}, cover.url, cover.image_id, screenshots.url, screenshots.image_id,
               genres.name, platforms.name, involved_companies.company.name,
               bundles, expanded_games.id, expanded_games.bundles,
               involved_companies.developer, involved_companies.publisher,
               external_games.external_game_source, external_games.uid;
        limit {safe_limit};
        '''

        if strict:
            return await self.catalog_query("games", igdb_query)
        result = await self._request("games", igdb_query)
        return result if isinstance(result, list) else []

    async def get_normalized_details(
        self, media_id: str | int, media_type: str = "game", **kwargs
    ) -> NormalizedMetadata:
        """Fetch game details and return in normalized format."""
        raw = await self.get_game_details(int(media_id))
        return self.normalize_game(raw)

    @staticmethod
    def normalize_game(raw: dict[str, Any]) -> NormalizedMetadata:
        """Share date, artwork and age rating handling across all import paths."""
        if not raw:
            return NormalizedMetadata()

        # IGDB cover URL needs transformation
        cover = raw.get("cover", {})
        poster_url = None
        if isinstance(cover, dict) and cover.get("image_id"):
            poster_url = f"https://images.igdb.com/igdb/image/upload/t_cover_big/{cover['image_id']}.jpg"

        backdrop_url = None
        for field in ("screenshots", "artworks"):
            image_id = next(
                (image["image_id"] for image in raw.get(field) or []
                 if isinstance(image, dict) and image.get("image_id")),
                None,
            )
            if image_id:
                backdrop_url = f"https://images.igdb.com/igdb/image/upload/t_screenshot_big/{image_id}.jpg"
                break

        # Convert IGDB timestamp to date string
        release_date = None
        if isinstance(timestamp := raw.get("first_release_date"), int) and timestamp:
            try:
                release_date = datetime.fromtimestamp(timestamp, tz=UTC).date().isoformat()
            except (OSError, ValueError, OverflowError):
                logger.debug("Ignoring invalid IGDB release date")

        rating, min_age = _game_certification(raw.get("age_ratings"))
        return NormalizedMetadata(
            title=raw.get("name"),
            content_rating=rating,
            min_age=min_age,
            description=(
                (raw.get("storyline") or "").strip() or (raw.get("summary") or "").strip() or None
            ),
            release_date=release_date,
            poster_path=poster_url,
            backdrop_path=backdrop_url,
            extra={**raw, **game_edition_data(raw)},
        )

    async def get_game_details(self, game_id: int) -> dict[str, Any]:
        """Get detailed information about a specific game"""
        # Coerce so a caller passing a str that sneaks through type hints
        # can't inject extra statements via ``id = 1; drop ...``.
        safe_id = int(game_id)
        igdb_query = f"""
        fields id, name, slug, summary, storyline, first_release_date, rating, rating_count,
               {GAME_EDITION_FIELDS}, cover.url, cover.image_id, screenshots.url, screenshots.image_id,
               artworks.image_id, genres.name, platforms.name, platforms.platform_logo.image_id,
               involved_companies.company.name,
               involved_companies.developer, involved_companies.publisher,
               external_games.external_game_source, external_games.uid, websites.type, websites.url,
               release_dates.date, release_dates.platform.name, release_dates.release_region,
               game_modes.name, player_perspectives.name, themes.name,
               age_ratings.organization.name, age_ratings.rating_category.rating;
        where id = {safe_id};
        """

        result = await self._request("games", igdb_query)
        return result[0] if isinstance(result, list) and len(result) > 0 else {}

    async def get_similar_game_ids(self, game_id: int) -> list[str]:
        """Return IGDB's ordered references without importing any titles."""
        game_id = int(game_id)
        rows = await self.catalog_query(
            "games", f"fields similar_games; where id = {game_id}; limit 1;"
        )
        if not rows or rows[0].get("id") != game_id:
            return []
        ids = rows[0].get("similar_games") or []
        return list(dict.fromkeys(
            str(i) for i in ids if type(i) is int and i > 0 and i != game_id
        ))

    @staticmethod
    def _safe_limit(limit: int) -> int:
        return max(1, min(int(limit), 500))

    @staticmethod
    def _escape_str(value: str) -> str:
        """Escape a string literal for IGDB's Apicalypse query language."""
        return str(value).replace("\\", "\\\\").replace('"', '\\"')

    async def get_trending_games(self, limit: int = 20) -> list[dict[str, Any]]:
        """Rank current IGDB page visits, then fetch the hero artwork in one batch."""
        limit = self._safe_limit(limit)
        # Popularity type 1 is IGDB Visits. Hypes are lifetime anticipation,
        # not a measure of current interest in a game.
        count = min(limit * 3, 500)
        rows = await self._request(
            "popularity_primitives",
            f"fields game_id,value; where popularity_type = 1; sort value desc; limit {count};",
        )
        if not isinstance(rows, list):
            return []
        ids = list(dict.fromkeys(
            row["game_id"] for row in rows
            if type(row.get("game_id")) is int and row["game_id"] > 0
            and isinstance(row.get("value"), (int, float)) and row["value"] > 0
        ))
        if not ids:
            return []
        # Don't promote patches, standalone mods or adult titles as games.
        details = await self._request("games", f"""
            fields id, name, slug, summary, storyline, first_release_date, {GAME_EDITION_FIELDS},
                   themes, cover.image_id, screenshots.image_id, artworks.image_id,
                   genres.name, platforms.name, platforms.platform_logo.image_id,
                   age_ratings.organization.name, age_ratings.rating_category.rating;
            where id = ({",".join(map(str, ids))});
            limit {len(ids)};
        """)
        if not isinstance(details, list):
            return []
        games = {
            game["id"]: game for game in details
            if game.get("id") in ids and game.get("name")
            and game.get("game_type") in {0, 8, 9, 10}
            and 42 not in (game.get("themes") or [])
            and (game.get("screenshots") or game.get("artworks") or game.get("cover"))
        }
        # The games endpoint does not preserve the input ordering.
        return [games[key] for key in ids if key in games][:limit]

    async def get_popular_games(self, limit: int = 20) -> list[dict[str, Any]]:
        """Get popular games based on rating and rating count"""
        safe_limit = self._safe_limit(limit)
        igdb_query = f"""
        fields id, name, slug, summary, first_release_date, rating, rating_count,
               cover.url, cover.image_id, genres.name, platforms.name;
        where rating_count > 10 & rating > 70;
        sort rating_count desc;
        limit {safe_limit};
        """

        result = await self._request("games", igdb_query)
        return result if isinstance(result, list) else []

    async def get_upcoming_games(self, limit: int = 20) -> list[dict[str, Any]]:
        """Get upcoming games"""
        safe_limit = self._safe_limit(limit)
        current_timestamp = int(time.time())
        igdb_query = f"""
        fields id, name, slug, summary, first_release_date, rating, rating_count,
               cover.url, cover.image_id, genres.name, platforms.name;
        where first_release_date > {current_timestamp};
        sort first_release_date asc;
        limit {safe_limit};
        """

        result = await self._request("games", igdb_query)
        return result if isinstance(result, list) else []

    async def get_recently_released_games(
        self, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Get recently released games (last 6 months)"""
        safe_limit = self._safe_limit(limit)
        current_timestamp = int(time.time())
        six_months_ago = current_timestamp - (
            6 * 30 * 24 * 60 * 60
        )  # Approximately 6 months

        igdb_query = f"""
        fields id, name, slug, summary, first_release_date, rating, rating_count,
               cover.url, cover.image_id, genres.name, platforms.name;
        where first_release_date > {six_months_ago} & first_release_date < {current_timestamp};
        sort first_release_date desc;
        limit {safe_limit};
        """

        result = await self._request("games", igdb_query)
        return result if isinstance(result, list) else []

    async def get_games_by_genre(
        self, genre_name: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Get games by genre"""
        safe_limit = self._safe_limit(limit)
        safe_genre = self._escape_str(genre_name)
        igdb_query = f'''
        fields id, name, slug, summary, first_release_date, rating, rating_count,
               cover.url, cover.image_id, genres.name, platforms.name;
        where genres.name = "{safe_genre}";
        sort rating desc;
        limit {safe_limit};
        '''

        result = await self._request("games", igdb_query)
        return result if isinstance(result, list) else []

    async def get_games_by_platform(
        self, platform_name: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Get games by platform"""
        safe_limit = self._safe_limit(limit)
        safe_platform = self._escape_str(platform_name)
        igdb_query = f'''
        fields id, name, slug, summary, first_release_date, rating, rating_count,
               cover.url, cover.image_id, genres.name, platforms.name;
        where platforms.name = "{safe_platform}";
        sort rating desc;
        limit {safe_limit};
        '''

        result = await self._request("games", igdb_query)
        return result if isinstance(result, list) else []

    async def get_game_localizations(self, game_id: int) -> list[dict[str, Any]]:
        """Get localized names for a game"""
        safe_id = int(game_id)
        igdb_query = f"""
        fields name, region.name, region.identifier;
        where game = {safe_id};
        """

        result = await self._request("game_localizations", igdb_query)
        return result if isinstance(result, list) else []

    async def close(self):
        """Close the HTTP client"""
        if self.client:
            await self.client.aclose()

    async def validate_config(self, config: dict[str, Any]) -> dict[str, Any]:
        """
        Validate IGDB configuration.

        Args:
            config: Configuration dictionary with 'client_id' and 'client_secret'

        Returns:
            dict: Validation result with 'valid' (bool), 'errors' (list of str)
        """
        errors = []

        # Check if client_id is provided
        client_id = config.get("client_id", "").strip()
        if not client_id:
            errors.append("IGDB client ID is required")

        # Check if client_secret is provided
        client_secret = config.get("client_secret", "").strip()
        if not client_secret:
            errors.append("IGDB client secret is required")

        if errors:
            return {"valid": False, "errors": errors}

        test_client = httpx.AsyncClient(timeout=10.0)
        try:
            response = await test_client.post(
                "https://id.twitch.tv/oauth2/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "grant_type": "client_credentials",
                },
            )

            if response.status_code == 400:
                errors.append("Invalid IGDB credentials")
            elif response.status_code == 401:
                errors.append(
                    "IGDB authentication failed - invalid client ID or secret"
                )
            elif response.status_code != 200:
                errors.append(f"IGDB API returned status code {response.status_code}")
        except httpx.TimeoutException:
            errors.append("Connection to IGDB API timed out")
        except httpx.HTTPError:
            errors.append("Failed to connect to IGDB API")
        except Exception:
            errors.append("Unexpected error while validating IGDB credentials")
        finally:
            await test_client.aclose()

        return {"valid": len(errors) == 0, "errors": errors}


# Export plugin class for loader
PLUGIN_CLASS = IGDB
