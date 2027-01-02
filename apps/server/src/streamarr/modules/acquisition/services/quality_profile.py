"""Quality profile resolution + upgrade-decision primitives (Subsystem 1).

Owns: the per-media-type (and optional favorites-variant) QualityProfile,
parsing a release/file onto the canonical ladder, and the cutoff /
"is an upgrade wanted" decisions consumed by the favorites backfill,
RSS sync and the periodic upgrade scan.

Profiles are global per media type (mirroring the legacy
``scoring.config.{type}`` pattern) — there is no per-item profile. Which
profile applies is derived from ``media_item.media_type`` plus whether the
item is favorite-monitored (the ``monitored``/``monitored_source`` columns
written by Subsystem 2; read directly here to avoid a hard dependency).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.schemas.scoring import QualityProfile
from streamarr.modules.acquisition.services.policy import Assignment, assignment, policy
from streamarr.modules.libraries.types import get_plugin_for_media_type
from streamarr.modules.libraries.types.categories import (
    DOWNLOADABLE_CATEGORIES,
    plugin_key_for,
)
from streamarr.modules.libraries.types.quality import (
    QualityInfo,
    QualityKind,
    canonical_rank,
    kind_for_media_type,
    parse_quality,
    qualities_for_media_type,
)
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaRelease

logger = logging.getLogger(__name__)

PROFILE_TYPES = tuple(category.lower() for category in DOWNLOADABLE_CATEGORIES)

# Sensible default cutoff per ladder kind (upgrades target this rung).
_DEFAULT_CUTOFF = {
    QualityKind.VIDEO: "webdl-1080p",
    QualityKind.AUDIO: "lossless",
    QualityKind.BOOK: "epub",
    QualityKind.AUDIOBOOK: "m4b-audiobook",
    QualityKind.GAME: "standard",
}


def profile_type_for(media_type: Any) -> str:
    return plugin_key_for(media_type).lower() or "movies"


def default_profile(media_type: Any) -> QualityProfile:
    """All canonical rungs allowed, cutoff at a sensible mid/high rung."""
    defs = qualities_for_media_type(media_type)
    kind = kind_for_media_type(media_type)
    cutoff = _DEFAULT_CUTOFF.get(kind, defs[-1].id if defs else None)
    ids = {d.id for d in defs}
    if cutoff not in ids and defs:
        cutoff = defs[-1].id
    from streamarr.modules.acquisition.schemas.scoring import QualityItem

    return QualityProfile(
        name="default",
        items=[QualityItem(id=d.id, allowed=True) for d in defs],
        cutoff=cutoff,
        upgrade_allowed=True,
        scoring=None,
    )


class QualityProfileService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self._assignments: list[Assignment] | None = None
        self._profiles: dict[str, QualityProfile | None] = {}
        self._scoring: dict[str, Any] = {}

    # ----- profile resolution ------------------------------------------- #

    @staticmethod
    def settings_key(profile_type: str, *, favorites: bool) -> str:
        return (
            f"quality.profile.favorites.{profile_type}"
            if favorites
            else f"quality.profile.{profile_type}"
        )

    @staticmethod
    def _scoring_keys(kind: str) -> tuple[str, str]:
        return f"scoring.config.{kind}", f"plugin.{kind}.allowed_languages"

    @classmethod
    async def for_batch(
        cls, db: AsyncSession, kinds: set[str], assignments: list[Assignment]
    ) -> QualityProfileService:
        """Snapshot shared rules for one preview. Resolve assignments per title."""
        from streamarr.modules.settings.services.store import SettingsService

        service = cls(db)
        service._assignments = assignments
        profiles = {
            cls.settings_key(kind, favorites=favorite): kind
            for kind in kinds
            for favorite in (False, True)
        }
        keys = [key for kind in kinds for key in cls._scoring_keys(kind)]
        stored = await SettingsService(db).get_many([*profiles, *keys])
        service._profiles = {
            key: cls._parse_profile(kind, stored[key]) for key, kind in profiles.items()
        }
        service._scoring = {key: stored[key] for key in keys}
        return service

    async def _load_profile(
        self, profile_type: str, *, favorites: bool
    ) -> QualityProfile | None:
        from streamarr.modules.settings.services.store import SettingsService

        key = self.settings_key(profile_type, favorites=favorites)
        if key in self._profiles:
            return self._profiles[key]
        try:
            raw = await SettingsService(self.db).get(key, None)
        except Exception as e:  # pragma: no cover - settings backend hiccup
            logger.warning("Could not load quality profile %s: %s", profile_type, e)
            return None
        return self._parse_profile(profile_type, raw)

    @staticmethod
    def _parse_profile(profile_type: str, raw: Any) -> QualityProfile | None:
        if not raw:
            return None
        try:
            return QualityProfile.model_validate(raw)
        except Exception as e:
            logger.warning("Invalid quality profile %s, ignoring: %s", profile_type, e)
            return None

    async def get_profile(
        self, media_type: Any, *, favorite: bool
    ) -> QualityProfile:
        """Precedence: favorites profile (if favorite & configured) >
        standard per-type profile > built-in default."""
        ptype = profile_type_for(media_type)
        if favorite:
            fav = await self._load_profile(ptype, favorites=True)
            if fav is not None:
                return fav
        std = await self._load_profile(ptype, favorites=False)
        if std is not None:
            return std
        return default_profile(media_type)

    @staticmethod
    def is_favorite_monitored(media_item: MediaItem) -> bool:
        """Read S2's monitoring columns directly (no service dependency)."""
        return bool(
            getattr(media_item, "monitored", False)
            and getattr(media_item, "monitored_source", None) == "favorite"
        )

    async def resolve_profile(
        self, media_item: MediaItem, *, favorite: bool | None = None
    ) -> QualityProfile:
        if favorite is None:
            return (await self.effective(media_item))[0]
        return await self.get_profile(media_item.media_type, favorite=favorite)

    async def effective(
        self, media_item: MediaItem
    ) -> tuple[QualityProfile, bool]:
        """Return (profile, is_explicit). ``is_explicit`` is True only when a
        profile is actually configured in settings (favorites variant wins for
        favorite-monitored items). When False the built-in default is returned
        and callers should preserve legacy (pure-additive) behaviour."""
        ptype = profile_type_for(media_item.media_type)
        chosen = "inherit"
        if isinstance(media_item, MediaItem):
            rules = self._assignments
            if rules is None:
                rules = (await policy(self.db)).assignments
            if rules:
                source = media_item
                for _ in range(2):
                    if not source.parent_guid:
                        break
                    source = await self.db.get(MediaItem, source.parent_guid) or source
                _, chosen = assignment(source, rules)
        if chosen == "favorites" or (
            chosen == "inherit" and self.is_favorite_monitored(media_item)
        ):
            fav = await self._load_profile(ptype, favorites=True)
            if fav is not None:
                return fav, True
        std = await self._load_profile(ptype, favorites=False)
        if std is not None:
            return std, True
        return default_profile(media_item.media_type), False

    async def scoring_options(
        self, item: MediaItem, overrides: dict[str, Any] | None = None,
    ) -> tuple[QualityProfile | None, dict[str, Any] | None]:
        """Resolve the same profile and base weights for previews and selection."""
        from streamarr.modules.settings.services.store import SettingsService

        if overrides is not None:
            return None, dict(overrides)
        try:
            effective, configured = await self.effective(item)
            profile = effective if configured else None
        except Exception as exc:
            logger.warning("Could not resolve quality profile: %s", exc)
            profile = None

        kind = plugin_key_for(item.media_type).lower()
        config_key, languages_key = self._scoring_keys(kind)
        stored = self._scoring
        try:
            if config_key not in stored:
                stored = await SettingsService(self.db).get_many([config_key, languages_key])
        except Exception as exc:
            logger.warning("Could not load scoring options for %s: %s", kind, exc)
            stored = {}
        weights = profile.scoring if profile else None
        if not weights:
            weights = stored.get(config_key)
        preferences = dict(weights) if isinstance(weights, dict) else {}
        languages = stored.get(languages_key)
        if isinstance(languages, list) and languages:
            preferences.setdefault("allowed_languages", languages)
        return profile, preferences or None

    # ----- quality parsing ---------------------------------------------- #

    async def parse_release_quality(
        self, release: MediaRelease, media_type: Any
    ) -> QualityInfo:
        metadata = release.release_metadata
        if not metadata:
            plugin = get_plugin_for_media_type(media_type)
            if plugin is not None:
                try:
                    metadata = await plugin.extract_release_metadata(release.title)
                except Exception as e:  # pragma: no cover
                    logger.debug("extract_release_metadata failed: %s", e)
                    metadata = {}
        return parse_quality(
            metadata or {}, media_type=media_type, title=release.title
        )

    def parse_file_quality(
        self, media_file: MediaFile, media_type: Any
    ) -> QualityInfo:
        """Prefer the persisted canonical rung (set at import), else
        derive a best-effort rung from probe info."""
        kind = kind_for_media_type(media_type)
        from streamarr.modules.libraries.types.quality import quality_def

        # Trust a persisted canonical rung id (written by
        # link_media_file_to_release) — do NOT re-parse it.
        if media_file.quality:
            d = quality_def(kind, media_file.quality)
            if d is not None:
                return QualityInfo(
                    id=d.id, label=d.label, kind=kind,
                    rank=canonical_rank(kind, d.id), revision=0,
                )

        # Derive a metadata dict from the probed file.
        md: dict[str, Any] = {}
        if media_file.format:
            md["format"] = media_file.format
        if media_file.bitrate:
            md["bitrate"] = media_file.bitrate
        if kind is QualityKind.VIDEO:
            h = media_file.height or 0
            if h >= 2000:
                md["resolution"] = "2160p"
            elif h >= 1000:
                md["resolution"] = "1080p"
            elif h >= 700:
                md["resolution"] = "720p"
            elif h > 0:
                md["resolution"] = "480p"
            q = (media_file.quality or "").lower()
            for src in ("remux", "bluray", "web-dl", "webrip", "hdtv", "dvd"):
                if src in q:
                    md["source"] = src
                    md["is_remux"] = src == "remux"
                    break
            # Keep the existing comparison baseline for a measured local file.
            # Unknown indexer releases must never inherit this approximation.
            if h > 0:
                md.setdefault("source", "web-dl")
        return parse_quality(md, media_type=media_type, title="")

    # ----- profile ranking ---------------------------------------------- #

    @staticmethod
    def _allowed_order(profile: QualityProfile) -> list[str]:
        return [it.id for it in profile.items if it.allowed]

    def profile_position(
        self, profile: QualityProfile, quality_id: str
    ) -> int | None:
        """Index in the profile's allowed list (None if disallowed/absent)."""
        order = self._allowed_order(profile)
        try:
            return order.index(quality_id)
        except ValueError:
            return None

    # ----- current file selection --------------------------------------- #

    async def best_existing_file(
        self, media_item_guid: uuid.UUID
    ) -> MediaFile | None:
        """Public: the current best file for an item (upgrade target)."""
        return await self._best_existing_file(media_item_guid)

    async def _best_existing_file(
        self, media_item_guid: uuid.UUID
    ) -> MediaFile | None:
        res = await self.db.execute(
            select(MediaFile).where(
                MediaFile.media_item_guid == media_item_guid
            )
        )
        return self.best_loaded_file(res.scalars().all())

    @staticmethod
    def best_loaded_file(files) -> MediaFile | None:
        """Rank a preloaded collection using the same rules as single-item upgrades."""
        def _key(mf: MediaFile) -> tuple:
            rank = mf.quality_rank if mf.quality_rank is not None else -1
            imported = mf.imported_at or mf.created_at
            return (rank, imported)

        return max(files, key=_key, default=None)

    # ----- decision primitives (the cross-subsystem contract) ----------- #

    async def optimized_policy(self, item, current):
        if (getattr(current,"optimization",None) or {}).get("state") != "optimized":
            return None
        from streamarr.modules.storage.services.favorite_retention import (
            read_optimization,
        )
        return await read_optimization(self.db, plugin_key_for(item.media_type))

    async def cutoff_met(self, media_item: MediaItem) -> bool:
        """True when the current best file already meets/exceeds the cutoff
        of the item's effective profile (no upgrade should be attempted)."""
        profile = await self.resolve_profile(media_item)
        cur = await self._best_existing_file(media_item.guid)
        if storage := await self.optimized_policy(media_item,cur):
            return not (storage.enabled and storage.upgrade_optimized and profile.upgrade_allowed and storage.video_codec != "keep")
        if profile.cutoff is None:
            return True
        if cur is None:
            return False  # nothing yet -> acquisition, not an upgrade
        cur_q = self.parse_file_quality(cur, media_item.media_type)
        cur_pos = self.profile_position(profile, cur_q.id)
        cut_pos = self.profile_position(profile, profile.cutoff)
        if cur_pos is None or cut_pos is None:
            return False
        if profile.formats and profile.target_score is not None:
            if await self.format_score(cur, profile) < profile.target_score:
                return False
        return cur_pos >= cut_pos

    async def format_score(self, file, profile):
        from streamarr.modules.acquisition.services.release_rules import evaluate

        source = (
            await self.db.get(MediaRelease, file.source_release_guid)
            if file.source_release_guid
            else None
        )
        return evaluate(source.title if source else file.file_name or "", profile)[1]

    async def is_upgrade_wanted(
        self,
        media_item: MediaItem,
        candidate_release: MediaRelease,
        *,
        current_file: MediaFile | None = None,
    ) -> bool:
        """True iff ``candidate_release`` is a strict improvement within the
        item's effective profile and the cutoff is not already met. A
        proper/repack of the same rung also counts as an upgrade."""
        profile = await self.resolve_profile(media_item)
        if not profile.upgrade_allowed:
            return False

        cand_q = await self.parse_release_quality(
            candidate_release, media_item.media_type
        )
        cand_pos = self.profile_position(profile, cand_q.id)
        if cand_pos is None:
            return False  # candidate not allowed by the profile

        cur = current_file or await self._best_existing_file(media_item.guid)
        if cur is None:
            return False  # no existing file -> first acquisition, not upgrade

        cur_q = self.parse_file_quality(cur, media_item.media_type)
        cur_pos = self.profile_position(profile, cur_q.id)
        if storage := await self.optimized_policy(media_item,cur):
            from streamarr.modules.storage.services.optimization_plan import (
                direct_upgrade,
            )

            if cur_pos is not None and cand_pos < cur_pos:
                return False
            if not direct_upgrade(cur,candidate_release,storage):
                return False
            # A copy with only track edits already has its original video.
            # Do not keep swapping one same-tier direct release for another.
            if cand_pos == cur_pos and not (cur.optimization or {}).get("transcoded"):
                from streamarr.modules.transcoding.formats import video_name

                if video_name(cur.codec or "") == video_name(storage.video_codec):
                    return False
            return True
        if cur_pos is None:
            return True  # current quality not allowed -> any allowed is better

        cut_pos = self.profile_position(profile, profile.cutoff) if profile.cutoff else None

        if cand_pos > cur_pos:
            # Strictly better rung; only if cutoff not already met.
            if cut_pos is not None and cur_pos >= cut_pos:
                return False
            return True
        if (
            cand_pos == cur_pos
            and profile.formats
            and cand_q.revision >= cur_q.revision
        ):
            from streamarr.modules.acquisition.services.release_rules import evaluate

            before = await self.format_score(cur, profile)
            _, after, rejected = evaluate(candidate_release.title, profile)
            if rejected or after < before:
                return False
            if (
                profile.target_score is None or before < profile.target_score
            ) and after - before >= profile.upgrade_delta:
                return True
        if cand_pos == cur_pos and cand_q.revision > cur_q.revision:
            # Same rung, newer revision (proper/repack) -> upgrade even at cutoff.
            return True
        return False

    # ----- linkage / persistence ---------------------------------------- #

    async def link_media_file_to_release(
        self, media_file: MediaFile, release: MediaRelease, media_type: Any
    ) -> None:
        """Persist which release a file came from + its parsed quality, so
        future cutoff/upgrade checks are cheap and stable. Caller commits."""
        info = await self.parse_release_quality(release, media_type)
        media_file.source_release_guid = release.guid
        media_file.quality = info.id
        media_file.quality_rank = info.rank
        try:
            media_file.quality_score = float(release.score or 0)
        except (TypeError, ValueError):
            media_file.quality_score = 0.0
        await self.db.flush()
