"""Metadata service for managing metadata provider configurations."""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from cryptography.exceptions import InvalidTag
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.core.credentials import open_credential, seal_credential
from streamarr.modules.metadata.providers.recordings import RecordingProvider
from streamarr.modules.settings.services.store import SettingsService

logger = logging.getLogger(__name__)

_SAVED = "••••••••"


def _open_field(key: str, value: str) -> str | None:
    try:
        return open_credential(b"streamarr/metadata/v1", key, value)
    except (TypeError, ValueError, InvalidTag):
        logger.warning("Could not read the configured metadata credential for %s", key)
        return None


# Registry of all metadata providers
METADATA_PROVIDERS: dict[str, dict[str, Any]] = {
    "local": {
        "name": "Local NFO / Artwork",
        "description": "Local sidecar metadata and artwork next to media files",
        "icon": "mdi-folder-information",
        "module": "streamarr.modules.metadata.providers.local",
        "class_name": "LocalMetadataProvider",
        "media_types": ["movies", "shows", "music", "books"],
        "capabilities": {
            "search": False,
            "details": True,
            "identify": True,
            "remote_images": False,
            "translations": False,
            "trending": False,
            "audio_identification": False,
        },
    },
    "tmdb": {
        "name": "TMDB",
        "description": "The Movie Database — metadata for movies and TV shows",
        "icon": "mdi-movie-open",
        "module": "streamarr.integrations.tmdb.provider",
        "class_name": "TMDB",
        "media_types": ["movies", "shows"],
        "capabilities": {
            "search": True,
            "details": True,
            "identify": True,
            "remote_images": True,
            "translations": True,
            "trending": True,
            "audio_identification": False,
        },
    },
    "tvdb": {
        "name": "TheTVDB",
        "description": "TheTVDB — metadata for TV shows",
        "icon": "mdi-television-classic",
        "module": "streamarr.integrations.tvdb.provider",
        "class_name": "TVDB",
        "media_types": ["shows"],
        "capabilities": {
            "search": True,
            "details": True,
            "identify": True,
            "remote_images": True,
            "translations": False,
            "trending": False,
            "audio_identification": False,
        },
    },
    "igdb": {
        "name": "IGDB",
        "description": "Internet Game Database — metadata for games",
        "icon": "mdi-gamepad-variant",
        "module": "streamarr.integrations.igdb.provider",
        "class_name": "IGDB",
        "media_types": ["games"],
        "capabilities": {
            "search": True,
            "details": True,
            "identify": True,
            "remote_images": True,
            "translations": False,
            "trending": True,
            "audio_identification": False,
        },
    },
    "listenbrainz": {
        "name": "ListenBrainz",
        "description": "Most listened-to recordings by artist. No scrobbling.",
        "icon": "mdi-chart-bar",
        "module": "streamarr.integrations.listenbrainz.provider",
        "class_name": "ListenBrainz",
        "media_types": ["music"],
        "capabilities": {
            "search": False,
            "details": False,
            "identify": False,
            "artist_popularity": True,
            "artist_radio": True,
        },
    },
    "musicbrainz": {
        "name": "MusicBrainz",
        "description": "MusicBrainz — free music metadata database",
        "icon": "mdi-music-box",
        "module": "streamarr.modules.music.services.catalog",
        "class_name": "MusicBrainzSource",
        "media_types": ["music"],
        "capabilities": {
            "new_recordings": True,
            "search": True,
            "details": True,
            "identify": True,
            "remote_images": True,
            "translations": False,
            "trending": False,
            "audio_identification": False,
        },
    },
    "shazam": {
        "name": "Shazam",
        "description": "Shazam — identify songs from audio",
        "icon": "mdi-waveform",
        "module": "streamarr.integrations.shazam.provider",
        "class_name": "ShazamProvider",
        "media_types": ["music"],
        "capabilities": {
            "search": False,
            "details": True,
            "identify": True,
            "remote_images": True,
            "translations": False,
            "trending": False,
            "audio_identification": True,
        },
    },
}


def get_provider_class(domain: str):
    """Get a metadata provider class by domain."""
    import importlib

    info = METADATA_PROVIDERS.get(domain)
    if not info:
        raise ValueError(f"Unknown metadata provider: {domain}")

    module = importlib.import_module(info["module"])
    return getattr(module, info["class_name"])


def _get_schema(domain: str) -> dict[str, Any]:
    """Get config schema without instantiating the provider."""
    cls = get_provider_class(domain)
    # Create bare instance to call get_config_schema without __init__
    instance = object.__new__(cls)
    return instance.get_config_schema()


def _get_provider_instance(domain: str, config: dict[str, Any]):
    """Instantiate a metadata provider by domain with config."""
    cls = get_provider_class(domain)
    return cls(**config)


def _configured(schema: dict, config: dict) -> bool:
    """Require every mandatory field, including both parts of paired credentials."""
    for key, field in schema.items():
        value = config.get(key)
        if field.get("required") and (
            not value or isinstance(value, str) and not value.strip()
        ):
            return False
    return True


class MetadataService:
    """Service for managing metadata provider configurations."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.settings = SettingsService(db)

    async def list_providers(self) -> list[dict[str, Any]]:
        """One settings read for the provider list in setup, libraries and admin."""
        schemas = {
            domain: self.get_provider_schema(domain) for domain in METADATA_PROVIDERS
        }
        values = await self.settings.get_many(
            [
                f"plugin.{domain}.{key}"
                for domain, schema in schemas.items()
                for key, field in schema.items()
                if field.get("required") or key == "disabled"
            ]
        )
        result = []
        for domain, info in METADATA_PROVIDERS.items():
            schema = schemas[domain]
            config = {key: values.get(f"plugin.{domain}.{key}") for key in schema}
            result.append(
                {
                    "domain": domain,
                    "name": info["name"],
                    "description": info["description"],
                    "icon": info["icon"],
                    "media_types": info["media_types"],
                    "capabilities": info.get("capabilities", {}),
                    "has_config": bool(schema),
                    "config_schema": schema,
                    "configured": _configured(schema, config),
                    "enabled": not config.get("disabled"),
                }
            )
        return result

    def get_provider_capabilities(self, domain: str) -> dict[str, Any]:
        """Get declared provider capabilities for UI and admin tooling."""
        info = METADATA_PROVIDERS[domain]
        return {
            "domain": domain,
            "name": info["name"],
            "media_types": info["media_types"],
            "capabilities": dict(info.get("capabilities", {})),
        }

    def get_provider_schema(self, domain: str) -> dict[str, Any]:
        """Get the config schema for a provider."""
        return _get_schema(domain)

    async def get_provider_config(self, domain: str) -> dict[str, Any]:
        """Get current config for a provider from Settings table."""
        schema = self.get_provider_schema(domain)
        values = await self.settings.get_many(
            [f"plugin.{domain}.{key}" for key in schema]
        )
        config = {}
        for key, field in schema.items():
            value = values[f"plugin.{domain}.{key}"]
            if value is not None:
                config[key] = _SAVED if field.get("write_only") else value
        return config

    async def _resolved_config(self, domain: str, config: dict) -> dict:
        schema = self.get_provider_schema(domain)
        resolved = {key: value for key, value in config.items() if key in schema}
        saved = {
            key: f"plugin.{domain}.{key}"
            for key, field in schema.items()
            if field.get("write_only") and resolved.get(key) == _SAVED
        }
        if saved:
            values = await self.settings.get_many(list(saved.values()))
            for key, setting in saved.items():
                value = values[setting]
                resolved[key] = _open_field(setting, value) if value else None
        return resolved

    @asynccontextmanager
    async def recording_providers(self) -> AsyncIterator[dict[str, RecordingProvider]]:
        """Open enabled release sources once per run using the normal provider settings."""
        async with AsyncExitStack() as stack:
            sources = {}
            for domain, spec in METADATA_PROVIDERS.items():
                if not spec["capabilities"].get("new_recordings"):
                    continue
                config = await self.get_provider_config(domain)
                if config.get("disabled") or not _configured(
                    self.get_provider_schema(domain), config
                ):
                    continue
                provider = _get_provider_instance(domain, await self._resolved_config(domain, config))
                stack.push_async_callback(provider.close)
                sources[domain] = provider
            yield sources

    async def artist_popularity(self, mbid: str) -> list[dict]:
        return await self._artist_chart(mbid, radio=False)

    async def radio_artists(self, mbid: str) -> list[str]:
        return await self._artist_chart(mbid, radio=True)

    async def _artist_chart(self, mbid: str, *, radio: bool) -> list:
        """Only resolve the token server-side and never transmit local song data."""
        config = await self.get_provider_config("listenbrainz")
        if not config:
            return []
        provider = _get_provider_instance(
            "listenbrainz", await self._resolved_config("listenbrainz", config)
        )
        try:
            result = await provider.get_details(mbid, radio=radio)
            return result.get("artists" if radio else "recordings", [])
        finally:
            await provider.close()

    async def is_configured(self, domain: str) -> bool:
        """Check if a provider has all required config fields set."""
        return _configured(
            self.get_provider_schema(domain), await self.get_provider_config(domain)
        )

    async def set_provider_config(self, domain: str, config: dict[str, Any]) -> None:
        """Save config for a provider to Settings table."""
        if domain not in METADATA_PROVIDERS:
            raise ValueError(f"Unknown metadata provider: {domain}")

        schema = self.get_provider_schema(domain)
        for key, value in config.items():
            if key not in schema:
                continue
            setting = f"plugin.{domain}.{key}"
            if schema[key].get("write_only"):
                if value == _SAVED:
                    continue
                if not value:
                    await self.settings.delete(setting)
                    continue
                value = seal_credential(
                    b"streamarr/metadata/v1", setting, value.strip()
                )
            await self.settings.set(setting, value)

    async def validate_provider_config(
        self, domain: str, config: dict[str, Any]
    ) -> dict[str, Any]:
        """Validate config for a provider."""
        schema = self.get_provider_schema(domain)
        # An explicit empty credential removes it. A connection test still
        # requires a working credential, even when the form is empty.
        if config and all(
            schema.get(key, {}).get("write_only") and value in ("", None)
            for key, value in config.items()
        ):
            return {"valid": True, "errors": []}
        config = await self._resolved_config(domain, config)
        provider = _get_provider_instance(domain, config)
        try:
            result = await provider.validate_config(config)
            return result
        finally:
            await provider.close()

    async def test_connection(
        self, domain: str, config: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Test connection to a provider."""
        if config is None:
            config = await self.get_provider_config(domain)

        if not config:
            return {"success": False, "error": "No configuration found"}

        config = await self._resolved_config(domain, config)
        provider = _get_provider_instance(domain, config)
        try:
            result = await provider.validate_config(config)
            return {
                "success": result.get("valid", False),
                "errors": result.get("errors", []),
            }
        except Exception as e:
            return {"success": False, "error": str(e)}
        finally:
            await provider.close()

    async def search_identify_candidates(
        self,
        *,
        domain: str,
        query: str,
        media_type: str,
        year: int | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Search a configured provider for live identify candidates."""
        if domain not in METADATA_PROVIDERS:
            raise ValueError(f"Unknown metadata provider: {domain}")

        if domain == "igdb":
            from streamarr.integrations.igdb.provider import IGDBUnavailable
            from streamarr.modules.metadata.jobs.game_identification import (
                configured_igdb,
            )

            if media_type != "game":
                raise ValueError("IGDB requires a game")
            provider = await configured_igdb(self.db)
            if not provider:
                raise IGDBUnavailable("IGDB is not configured")
        else:
            config = await self.get_provider_config(domain)
            provider = _get_provider_instance(domain, config)
        try:
            results = await provider.search(
                query,
                media_type=media_type,
                year=year,
                limit=limit,
                **({"strict": True} if domain == "igdb" else {}),
            )
        finally:
            await provider.close()

        candidates: list[dict[str, Any]] = []
        for raw in results[:limit]:
            if not isinstance(raw, dict):
                continue
            provider_id = raw.get("provider_id") or raw.get("id") or raw.get("guid")
            title = raw.get("title") or raw.get("name")
            if not provider_id or not title:
                continue
            if domain == "igdb":
                from streamarr.integrations.igdb.provider import IGDB

                details = IGDB.normalize_game(raw)
                candidates.append({
                    "provider": domain,
                    "provider_id": str(provider_id),
                    "title": title,
                    "description": details.description,
                    "release_date": details.release_date,
                    "poster_path": details.poster_path,
                    "backdrop_path": details.backdrop_path,
                    "platforms": [
                        p["name"] for p in raw.get("platforms", ())
                        if isinstance(p, dict) and isinstance(p.get("name"), str)
                    ],
                })
                continue
            candidates.append(
                {
                    "provider": domain,
                    "provider_id": str(provider_id),
                    "title": str(title),
                    "original_title": raw.get("original_title"),
                    "description": raw.get("description")
                    or raw.get("overview")
                    or raw.get("summary"),
                    "tagline": raw.get("tagline"),
                    "release_date": raw.get("release_date") or raw.get("first_air_date"),
                    "poster_path": raw.get("poster_path") or raw.get("poster_url"),
                    "backdrop_path": raw.get("backdrop_path")
                    or raw.get("backdrop_url"),
                    "score": raw.get("score") or raw.get("vote_average"),
                }
            )
        return candidates

    async def search_remote_images(
        self,
        *,
        domain: str,
        provider_id: str,
        media_type: str,
    ) -> list[dict[str, Any]]:
        """Fetch remote image candidates from a configured provider."""
        if domain not in METADATA_PROVIDERS:
            raise ValueError(f"Unknown metadata provider: {domain}")

        config = await self.get_provider_config(domain)
        provider = _get_provider_instance(domain, config)
        try:
            if hasattr(provider, "get_normalized_details"):
                details = await provider.get_normalized_details(
                    provider_id,
                    media_type=media_type,
                )
                raw_details = getattr(details, "extra", {}) or {}
                poster_path = getattr(details, "poster_path", None)
                backdrop_path = getattr(details, "backdrop_path", None)
            else:
                raw_details = await provider.get_details(provider_id, media_type=media_type)
                poster_path = raw_details.get("poster_path") or raw_details.get("poster_url")
                backdrop_path = raw_details.get("backdrop_path") or raw_details.get("backdrop_url")
        finally:
            await provider.close()

        images: list[dict[str, Any]] = []
        if poster_path:
            images.append(
                {
                    "provider": domain,
                    "provider_id": f"{provider_id}:poster",
                    "image_type": "poster",
                    "url": poster_path,
                    "thumbnail_url": poster_path,
                    "score": 100,
                }
            )
        if backdrop_path:
            images.append(
                {
                    "provider": domain,
                    "provider_id": f"{provider_id}:backdrop",
                    "image_type": "backdrop",
                    "url": backdrop_path,
                    "thumbnail_url": backdrop_path,
                    "score": 90,
                }
            )

        raw_images = raw_details.get("images") if isinstance(raw_details, dict) else None
        if isinstance(raw_images, dict):
            for key, image_type in (("posters", "poster"), ("backdrops", "backdrop")):
                for index, raw_image in enumerate(raw_images.get(key) or []):
                    if not isinstance(raw_image, dict):
                        continue
                    path = raw_image.get("file_path") or raw_image.get("url")
                    if not path:
                        continue
                    url = (
                        f"https://image.tmdb.org/t/p/original{path}"
                        if isinstance(path, str) and path.startswith("/")
                        else path
                    )
                    images.append(
                        {
                            "provider": domain,
                            "provider_id": f"{provider_id}:{image_type}:{index}",
                            "image_type": image_type,
                            "url": url,
                            "thumbnail_url": url,
                            "width": raw_image.get("width"),
                            "height": raw_image.get("height"),
                            "language": raw_image.get("iso_639_1"),
                            "score": raw_image.get("vote_average"),
                        }
                    )
        return images
