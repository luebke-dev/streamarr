"""Unified service for importing and refreshing media metadata from external providers."""

import json
import logging
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from streamarr.infrastructure.cache.control import clear_rendered_layout_cache
from streamarr.modules.automation.jobs.descriptions import protected, queue_descriptions
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaExternalId,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.media_hierarchy import episode_type, season_type
from streamarr.modules.media.services.metadata_fields import (
    EXTRA_FIELDS,
    RESERVED_KEYS,
    metadata_locks,
)
from streamarr.modules.media.services.title_identity import match_catalog_title
from streamarr.modules.metadata.providers.base import MetadataBase, NormalizedMetadata
from streamarr.shared.media_languages import metadata_language

if TYPE_CHECKING:
    from streamarr.modules.media.services.media import MediaService

logger = logging.getLogger(__name__)


def _provider_id(value: str) -> int | str:
    """TMDB and IGDB expect numeric IDs, other providers accept strings."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return str(value)


def _get_external_id(media_item: MediaItem, provider: str) -> str | None:
    """Return the first external ID for a provider from a loaded media item."""
    for ext_id in media_item.external_ids:
        if ext_id.provider == provider:
            return ext_id.external_id
    return None


def _secondary_ids(extra: dict) -> dict[str, str]:
    external = extra.get("external_ids") or {}
    return {
        provider: str(value)
        for provider in ("imdb", "tvdb")
        if (value := external.get(f"{provider}_id") or extra.get(f"{provider}_id"))
    }


def _preserve_game_overrides(
    item: MediaItem, metadata: NormalizedMetadata, locked: set[str]
) -> NormalizedMetadata:
    """Keep local rating pairs intact and retain the source title behind an alias."""
    if (
        item.min_age is not None
        or item.content_rating is not None
        or locked.intersection({"content_rating", "min_age"})
    ):
        metadata = replace(metadata, min_age=None, content_rating=None)
    if "title" in locked and metadata.title != item.title:
        metadata = replace(metadata, original_title=metadata.title)
    return metadata


def _update_child_fields(
    item: MediaItem, fields: dict[str, Any], data: dict, *, only_missing: bool
) -> None:
    from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser

    extra = dict(item.extra_data or {})
    locked = metadata_locks(item)
    provenance = dict(extra.get("metadata_provenance") or {})
    source = provenance.get("title")
    placeholder = source == "filename" or (
        not source
        and (
            item.title
            in (f"Season {item.sequence_number}", f"Episode {item.sequence_number}")
            or ReleaseParser.TV_EPISODE_PATTERN.search(item.title)
            or ReleaseParser.TV_EPISODE_ALT_PATTERN.search(item.title)
        )
    )
    for field, value in fields.items():
        if (
            field in locked
            or (field == "description" and protected(extra))
            or value in (None, "")
        ):
            continue
        if field == "title" and not data.get("name"):
            continue
        if (
            only_missing
            and getattr(item, field)
            and not (field == "title" and placeholder)
        ):
            continue
        setattr(item, field, value)
        provenance[field] = "remote"
    incoming = {key: value for key, value in data.items() if key not in locked}
    item.extra_data = {**extra, **incoming, "metadata_provenance": provenance}


async def load_refresh_item(
    db: AsyncSession, guid: uuid.UUID, *, for_update: bool = False
) -> MediaItem | None:
    query = (
        select(MediaItem)
        .options(selectinload(MediaItem.external_ids))
        .where(MediaItem.guid == guid)
    )
    if for_update:
        query = query.with_for_update(of=MediaItem).execution_options(
            populate_existing=True
        )
    result = await db.execute(query)
    return result.scalars().first()


async def refresh_from_provider(
    db: AsyncSession, item: MediaItem, plugin: MetadataBase, provider: str
):
    """Season and episode refreshes need the show's TMDB ID, even in legacy trees."""
    from streamarr.modules.media.services.media_hierarchy import is_show_tree

    service = MetadataService(db)
    if not (is_show_tree(item.media_type) and item.parent_guid):
        external_id = _get_external_id(item, provider)
        if not external_id:
            logger.warning("No external ID for media item %s", item.guid)
            return
        return await service.refresh(item.guid, plugin, external_id)

    parent = await load_refresh_item(db, item.parent_guid)
    if not parent:
        logger.warning("Parent %s for %s not found", item.parent_guid, item.guid)
        return
    show: MediaItem | None
    season, show = item, parent
    if parent.parent_guid:
        season, show = parent, await load_refresh_item(db, parent.parent_guid)
        if not show:
            logger.warning(
                "Show parent %s for %s not found", parent.parent_guid, item.guid
            )
            return

    show_id = _get_external_id(show, "tmdb")
    if not show_id or season.sequence_number is None:
        logger.warning("Missing show ID or season number for %s", item.guid)
        return
    return await service.refresh_season(
        season.guid, plugin, show_id, season.sequence_number
    )


@dataclass(frozen=True)
class MediaImport:
    item: MediaItem
    created: bool
    seasons: int = 0
    episodes: int = 0


class MetadataService:
    """Imports and refreshes metadata for media items from external providers.

    Handles both initial import (create) and refresh (update) using the same
    normalized provider data. The provider is responsible for returning data
    in a unified format via get_normalized_details().
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _needs_season_tree(
        self, item: MediaItem, load_tree: bool, sync_existing_shows: bool
    ) -> bool:
        if not load_tree or sync_existing_shows:
            return load_tree
        # An interactive search may link a scanned show before the worker
        # runs. Local seasons do not mean its episode metadata was imported.
        season = aliased(MediaItem)
        seasons = select(season.guid).where(season.parent_guid == item.guid)
        pending = select(MediaItem.guid).where(
            MediaItem.parent_guid.in_(seasons),
            ~MediaItem.external_ids.any(
                MediaExternalId.provider.in_(("tmdb", "tmdb_episode"))
            ),
        )
        return bool(await self.db.scalar(select(~seasons.exists() | pending.exists())))

    async def _match_local_title(
        self,
        provider: str,
        media_type: MediaType,
        secondary: dict[str, str],
        details: NormalizedMetadata,
    ) -> MediaItem | None:
        if provider != "tmdb" or media_type not in (MediaType.MOVIES, MediaType.SHOWS):
            return None
        ids = {
            key: value
            for key, value in secondary.items()
            if media_type == MediaType.SHOWS or key == "imdb"
        }
        release = self.parse_date(details.release_date)
        item = await match_catalog_title(
            self.db,
            media_type,
            ids,
            titles=(details.title, details.original_title),
            year=release.year if release else None,
            with_genres=True,
        )
        return item if item and not _get_external_id(item, provider) else None

    async def _attach_provider_title(
        self,
        media: "MediaService",
        provider_name: str,
        external_id: str,
        media_type: MediaType,
        details: NormalizedMetadata,
    ) -> tuple[MediaItem, bool]:
        """Attach a previously unseen provider ID to a scanned or new title."""
        secondary = _secondary_ids(details.extra)
        item = await self._match_local_title(
            provider_name, media_type, secondary, details
        )

        created = item is None
        if item is None:
            assert details.title  # import_media rejects untitled provider results.
            item = await media.create_media_item(
                media_type=media_type,
                title=details.title,
                original_title=details.original_title,
                description=details.description,
                tagline=details.tagline,
                release_date=self.parse_date(details.release_date),
                poster_path=details.poster_path,
                backdrop_path=details.backdrop_path,
                content_rating=details.content_rating,
                min_age=details.min_age,
                availability_status=(
                    AvailabilityStatus.UNKNOWN
                    if media_type == MediaType.GAMES
                    else AvailabilityStatus.DOWNLOADABLE
                ),
                commit=False,
            )
        else:
            self._apply_normalized(item, details, missing_only=True)
            if media_type == MediaType.SHOWS and details.title and item.release_date:
                # A folder label with a redundant year would show the year twice.
                extra = item.extra_data or {}
                label = f"{details.title} ({item.release_date.year})"
                if (
                    item.title.casefold() == label.casefold()
                    and "title" not in extra.get("locked_fields", ())
                    and "title" not in extra.get("metadata_provenance", {})
                ):
                    item.title = details.title
            for existing in item.external_ids:
                secondary.pop(existing.provider, None)

        self._merge_extra_data(item, details)
        await media.add_external_id(
            media_item_guid=item.guid,
            provider=provider_name,
            external_id=str(external_id),
            commit=False,
        )
        await self._import_external_ids(item, media, secondary)
        if created or not item.genres:
            await self._import_genres(item, media, details.extra)
        await self._import_platforms(item, media, details.extra)
        return item, created

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def import_media(
        self,
        plugin: MetadataBase,
        external_id: str,
        provider_name: str,
        media_type: MediaType,
        *,
        include_seasons: bool = True,
        translations: bool = False,
        sync_existing_shows: bool = False,
        prefetched: NormalizedMetadata | None = None,
    ) -> MediaImport | None:
        """Store one provider title. The caller owns the transaction.

        Interactive search can defer the season tree to the normal show worker.
        Importing again fills absent children without changing existing metadata.
        """
        from streamarr.modules.media.services.media import MediaService
        from streamarr.modules.media.services.person import PersonService

        media = MediaService(self.db)
        item = await media.get_by_external_id(
            provider_name, str(external_id), media_type
        )
        load_tree = include_seasons and media_type == MediaType.SHOWS
        if item is not None and not await self._needs_season_tree(
            item, load_tree, sync_existing_shows
        ):
            return MediaImport(item, False)

        kind = self._get_provider_media_type(media_type)
        details = prefetched or await plugin.get_normalized_details(
            _provider_id(external_id), kind
        )
        if not details.title:
            return MediaImport(item, False) if item else None

        created = False
        if item is None:
            item, created = await self._attach_provider_title(
                media, provider_name, external_id, media_type, details
            )

        if details.credits:
            await PersonService(self.db).store_cast(item, details.credits)
        seasons = episodes = 0
        if load_tree and details.seasons:
            seasons, episodes = await self._refresh_seasons(
                item, plugin, external_id, details.seasons, only_missing=True
            )
        if (translations or details.translations) and media_type in (
            MediaType.MOVIES,
            MediaType.SHOWS,
        ):
            await self._refresh_translations(
                item, plugin, external_id, kind, prefetched=details.translations
            )
        # IGDB supplies a story without a translation map.
        if translations or details.translations or media_type == MediaType.GAMES:
            await queue_descriptions(self.db, [item])
        return MediaImport(item, created, seasons, episodes)

    async def refresh(
        self,
        media_item_guid: uuid.UUID,
        plugin: MetadataBase,
        external_id: str,
    ) -> MediaItem | None:
        """Refresh all metadata for an existing media item.

        Updates: title, description, poster, backdrop, tagline, release_date,
        extra_data, cast/crew, seasons/episodes (for shows), and translations.
        """
        media_item = await load_refresh_item(self.db, media_item_guid)
        if not media_item:
            logger.warning("Media item %s not found", media_item_guid)
            return None

        media_type_str = self._get_provider_media_type(media_item.media_type)
        normalized = await plugin.get_normalized_details(
            _provider_id(external_id), media_type_str
        )
        if not normalized.title:
            logger.warning("No metadata found for external ID %s", external_id)
            return None

        # A concurrent admin edit during the provider request must win.
        original_type = media_item.media_type
        media_item = await load_refresh_item(self.db, media_item_guid, for_update=True)
        if not media_item or media_item.media_type != original_type:
            return None
        if media_item.media_type == MediaType.GAMES:
            if _get_external_id(media_item, "igdb") != str(external_id) or str(
                normalized.extra.get("id")
            ) != str(external_id):
                return None
            await self.fill_game_metadata([(media_item, normalized)], refresh=True)
            await self.db.commit()
            await self.db.refresh(media_item)
            await clear_rendered_layout_cache("media_changed")
            return media_item

        # Update core fields
        self._apply_normalized(media_item, normalized)
        self._merge_extra_data(media_item, normalized)

        # Credits (top-level only)
        if media_item.parent_guid is None and normalized.credits:
            from streamarr.modules.media.services.person import PersonService

            await PersonService(self.db).store_cast(
                media_item, normalized.credits, replace=True
            )

        # Seasons and episodes
        if (
            media_item.media_type == MediaType.SHOWS
            and media_item.parent_guid is None
            and normalized.seasons
        ):
            await self._refresh_seasons(
                media_item, plugin, external_id, normalized.seasons
            )

        # Translations (top-level only)
        if (
            media_item.media_type in [MediaType.MOVIES, MediaType.SHOWS]
            and media_item.parent_guid is None
        ):
            await self._refresh_translations(
                media_item,
                plugin,
                external_id,
                media_type_str,
                prefetched=normalized.translations,
            )

        # Genres and platforms (refresh from extra data)
        if media_item.parent_guid is None:
            from streamarr.modules.media.services.media import MediaService

            ms = MediaService(self.db)
            await self._import_genres(media_item, ms, normalized.extra)
            await self._import_platforms(media_item, ms, normalized.extra)

        media_item.last_metadata_updated_at = datetime.now(UTC)
        await queue_descriptions(self.db, [media_item])
        await self.db.commit()
        await self.db.refresh(media_item)
        logger.info("Refreshed metadata for %s", media_item.title)
        return media_item

    async def refresh_season(
        self,
        season_guid: uuid.UUID,
        plugin: MetadataBase,
        show_external_id: str,
        season_number: int,
    ) -> MediaItem | None:
        """Refresh one season and upsert all episodes from the parent show provider ID."""
        result = await self.db.execute(
            select(MediaItem).where(MediaItem.guid == season_guid)
        )
        season_item = result.scalars().first()
        if not season_item:
            logger.warning("Season %s not found", season_guid)
            return None
        if not season_item.parent_guid:
            logger.warning("Media item %s is not a season child", season_guid)
            return None

        show_result = await self.db.execute(
            select(MediaItem).where(MediaItem.guid == season_item.parent_guid)
        )
        show = show_result.scalars().first()
        if not show:
            logger.warning("Parent show for season %s not found", season_guid)
            return None

        show_id = _provider_id(show_external_id)
        season_details = await plugin.get_show_season(show_id, str(season_number))
        if not season_details:
            logger.warning(
                "No season metadata found for show %s season %s",
                show_external_id,
                season_number,
            )
            return None

        refreshed_season, _, _ = await self._write_season(
            show, season_number, season_details, only_missing=False
        )
        await self.db.commit()
        await self.db.refresh(refreshed_season)
        return refreshed_season

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _get_provider_media_type(media_type: MediaType) -> str:
        return {
            MediaType.MOVIES: "movie",
            MediaType.SHOWS: "tv",
            MediaType.GAMES: "game",
        }.get(media_type, "movie")

    async def fill_game_metadata(
        self,
        entries: list[tuple[MediaItem, NormalizedMetadata]],
        *,
        refresh: bool = False,
    ) -> None:
        """Refresh linked games. Partial trending records may only fill missing fields."""
        from streamarr.modules.media.services.media import MediaService

        extra_fields: tuple[str, ...] = ("slug", "igdb_edition_of", "igdb_search_names")
        if refresh:
            extra_fields += EXTRA_FIELDS[MediaType.GAMES]

        genres = {}
        descriptions = []
        for item, metadata in entries:
            locked = metadata_locks(item)
            metadata = _preserve_game_overrides(item, metadata, locked)
            previous = item.description
            self._apply_normalized(item, metadata, missing_only=not refresh)
            if refresh or item.description != previous:
                descriptions.append(item)
            extra = dict(item.extra_data or {})
            for name in extra_fields:
                key = "igdb_slug" if name == "slug" else name
                if key not in locked and (value := metadata.extra.get(name)):
                    extra[key] = value
            item.extra_data = extra
            if "genres" not in locked:
                genres[item.guid] = {
                    g["name"]
                    for g in metadata.extra.get("genres", [])
                    if isinstance(g, dict) and g.get("name")
                }
            item.last_metadata_updated_at = datetime.now(UTC)
        if genres:
            await MediaService(self.db).set_catalog_genres(
                genres, replace_existing=refresh
            )
        await self.db.flush()
        if descriptions:
            await queue_descriptions(self.db, descriptions)

    @staticmethod
    def _apply_normalized(
        media_item: MediaItem, n: NormalizedMetadata, *, missing_only: bool = False
    ) -> None:
        extra = dict(media_item.extra_data or {})
        locked = metadata_locks(media_item)
        provenance = dict(extra.get("metadata_provenance") or {})
        values = {
            "title": n.title,
            "original_title": n.original_title,
            "description": n.description,
            "tagline": n.tagline,
            # Providers hand dates back as ISO strings ("2017-07-11"), but the
            # column is a timestamp — asyncpg rejects the raw string outright.
            # ``import_media`` already parses it; the refresh path did not, so
            # every refresh of an item that has a release date died here.
            "release_date": MetadataService.parse_date(n.release_date),
            "poster_path": n.poster_path,
            "backdrop_path": n.backdrop_path,
            "content_rating": n.content_rating,
            "min_age": n.min_age,
        }
        for attribute, value in values.items():
            if (
                value is None
                or attribute in locked
                or (attribute == "description" and protected(extra))
            ):
                continue
            if missing_only and getattr(media_item, attribute) not in (None, ""):
                continue
            setattr(media_item, attribute, value)
            provenance[attribute] = "remote"
        extra["metadata_provenance"] = provenance
        media_item.extra_data = extra
        media_item.updated_at = datetime.now(UTC)

    @staticmethod
    def _merge_extra_data(media_item: MediaItem, details: NormalizedMetadata) -> None:
        existing: dict = {}
        ed = media_item.extra_data
        if ed:
            existing = dict(ed) if isinstance(ed, dict) else json.loads(ed)
        skip = {
            "title",
            "original_title",
            "description",
            "tagline",
            "release_date",
            "poster_path",
            "backdrop_path",
            "name",
            "original_name",
            "overview",
            "first_air_date",
            "credits",
            "aggregate_credits",
            *RESERVED_KEYS,
            *metadata_locks(media_item),
            "coordinator",
        }
        if protected(existing) or media_item.description != details.description:
            skip.add("description_language")
        for key, value in details.extra.items():
            if key == "tmdb_trailers":
                if "trailers" in (existing.get("locked_fields") or ()):
                    continue
                if not value:
                    existing.pop(key, None)
                    continue
            if key not in skip:
                existing[key] = value
        media_item.extra_data = existing

    async def _import_external_ids(
        self, media_item, media_service, secondary: dict[str, str]
    ) -> None:
        """Import additional external IDs (IMDB, TVDB) from provider response."""
        for provider, value in secondary.items():
            # An optional identifier may already belong to an older import.
            try:
                async with self.db.begin_nested():
                    await media_service.add_external_id(
                        media_item_guid=media_item.guid,
                        provider=provider,
                        external_id=value,
                        commit=False,
                    )
            except IntegrityError:
                logger.warning(
                    "Skipped conflicting %s id for %s", provider, media_item.guid
                )

    async def _import_genres(self, media_item, media_service, extra: dict) -> None:
        if "genres" in metadata_locks(media_item):
            return
        genres = extra.get("genres") or extra.get("genre_ids") or []
        names = [g["name"] for g in genres if isinstance(g, dict) and g.get("name")]
        # Some list responses provide only IDs. Never invent a genre for an
        # unknown provider ID or replace a named genre with a numeric label.
        ids = [g for g in genres if isinstance(g, int)]
        if ids and not names:
            from streamarr.modules.media.models.genre import Genre

            names = list(
                await self.db.scalars(select(Genre.name).where(Genre.id.in_(ids)))
            )
        if names:
            await media_service.set_genres(
                media_item.guid, list(dict.fromkeys(names)), commit=False
            )

    async def _import_platforms(self, media_item, media_service, extra: dict) -> None:
        platforms = extra.get("platforms", [])
        if platforms:
            platform_data = []
            for p in platforms:
                if isinstance(p, dict) and p.get("name"):
                    entry = {"name": p["name"]}
                    if p.get("id"):
                        entry["id"] = p["id"]
                    # IGDB platform logo
                    if p.get("platform_logo") and isinstance(p["platform_logo"], dict):
                        logo = p["platform_logo"]
                        if logo.get("image_id"):
                            entry["logo_url"] = (
                                f"https://images.igdb.com/igdb/image/upload/t_logo_med/{logo['image_id']}.png"
                            )
                    platform_data.append(entry)
            if platform_data:
                await media_service.set_platforms(
                    media_item.guid, platform_data, commit=False
                )

    async def _refresh_seasons(
        self,
        show: MediaItem,
        plugin: MetadataBase,
        external_id: str,
        seasons_data: list[dict],
        *,
        only_missing: bool = False,
    ) -> tuple[int, int]:
        seasons_updated = episodes_updated = 0
        for season_data in seasons_data:
            number = season_data.get("season_number")
            if number is None or number == 0:
                continue
            try:
                details = await plugin.get_show_season(
                    _provider_id(external_id), str(number)
                )
                if not details:
                    continue
                # A failed episode must not leave a partial season behind or
                # abort the caller's entire batch.
                async with self.db.begin_nested():
                    _, changed, episodes = await self._write_season(
                        show, number, details, only_missing=only_missing
                    )
                seasons_updated += changed
                episodes_updated += episodes
            except Exception:
                logger.exception("Could not import season %s for %s", number, show.guid)
        return seasons_updated, episodes_updated

    async def _write_season(
        self, show: MediaItem, number: int, details: dict, *, only_missing: bool
    ) -> tuple[MediaItem, int, int]:
        season, changed = await self._write_child(
            show, number, details, season=True, only_missing=only_missing
        )
        targets = [season]
        episodes = 0
        for data in details.get("episodes") or []:
            episode_number = data.get("episode_number")
            if episode_number is None:
                continue
            episode, updated = await self._write_child(
                season, episode_number, data, season=False, only_missing=only_missing
            )
            if updated:
                targets.append(episode)
            episodes += updated
        await queue_descriptions(self.db, targets)
        return season, int(changed), episodes

    async def _write_child(
        self,
        parent: MediaItem,
        number: int,
        data: dict,
        *,
        season: bool,
        only_missing: bool,
    ) -> tuple[MediaItem, bool]:
        from streamarr.modules.media.services.media import MediaService

        kind = season_type() if season else episode_type()
        if kind is None:
            raise RuntimeError(
                "The shows plugin is required to import seasons and episodes"
            )
        media = MediaService(self.db)
        item = await media.get_child_by_sequence(parent.guid, number)
        provider = "tmdb_season" if season else "tmdb_episode"
        assigned = item and await self.db.scalar(
            select(MediaExternalId.guid)
            .where(
                MediaExternalId.media_item_guid == item.guid,
                MediaExternalId.provider.in_(("tmdb", provider)),
            )
            .limit(1)
        )
        if item is not None and assigned and only_missing:
            return item, False

        fields: dict[str, Any] = {
            "title": data.get("name")
            or f"{'Season' if season else 'Episode'} {number}",
            "description": data.get("overview"),
            "poster_path": data.get("poster_path" if season else "still_path"),
            "release_date": self.parse_date(data.get("air_date")),
        }
        data = {k: v for k, v in data.items() if k not in RESERVED_KEYS}
        if item:
            if item.media_type == MediaType.SHOWS:
                item.media_type = kind
            _update_child_fields(item, fields, data, only_missing=only_missing)
            item.updated_at = datetime.now(UTC)
        else:
            item = await media.create_media_item(
                media_type=kind,
                parent_guid=parent.guid,
                sequence_number=number,
                extra_data=data,
                availability_status=AvailabilityStatus.DOWNLOADABLE,
                commit=False,
                **fields,
            )
        item.last_metadata_updated_at = datetime.now(UTC)
        # TMDB numbers can coincide across movies, seasons and episodes.
        # Older rows with an unqualified key stay valid on the same child.
        if data.get("id") and not assigned:
            await media.add_external_id(
                media_item_guid=item.guid,
                provider=provider,
                external_id=str(data["id"]),
                commit=False,
            )
        return item, True

    async def _refresh_translations(
        self,
        media_item,
        plugin,
        external_id,
        media_type_str,
        *,
        prefetched: dict[str, dict] | None = None,
    ) -> None:
        try:
            from streamarr.modules.metadata.services.translation import (
                TranslationService,
            )

            translations = prefetched
            if translations is None:
                translations = await plugin.get_translations(
                    int(external_id), media_type_str
                )
            if not translations:
                return

            configured_langs = await self._get_configured_languages(
                media_item.media_type
            )
            from streamarr.modules.automation.services.assistant import (
                connection,
                get_settings,
            )

            options = connection(await get_settings(self.db)).config.translation
            if options.enabled:
                configured_langs = [*configured_langs, *options.languages]
            filtered = {
                k: v
                for k, v in translations.items()
                if metadata_language(k) in configured_langs
            }
            if filtered:
                ts = TranslationService(self.db)
                async with self.db.begin_nested():
                    count = await ts.set_translations_from_provider(
                        media_item.guid, filtered
                    )
                logger.info("Set %s translations for %s", count, media_item.title)
        except Exception as e:
            logger.warning("Failed to set translations for %s: %s", media_item.title, e)

    async def _get_configured_languages(self, media_type: MediaType) -> list[str]:
        default = ["de", "en"]
        try:
            from streamarr.modules.libraries.models.library import Library

            lib_type = {
                MediaType.MOVIES: "MOVIES",
                MediaType.SHOWS: "SHOWS",
            }.get(media_type)
            if not lib_type:
                return default
            result = await self.db.execute(
                select(Library).where(Library.type == lib_type)
            )
            library = result.scalars().first()
            if library and library.settings:
                return json.loads(library.settings).get("languages", default)
        except Exception as e:
            logger.debug("Could not read library language settings: %s", e)
        return default

    @staticmethod
    def parse_date(value) -> date | None:
        if not value:
            return None
        try:
            if isinstance(value, datetime):
                return value.date()
            if isinstance(value, date):
                return value
            if isinstance(value, int):
                return datetime.fromtimestamp(value, tz=UTC).date()
            return datetime.fromisoformat(value).date()
        except (ValueError, TypeError, OSError, OverflowError):
            return None
