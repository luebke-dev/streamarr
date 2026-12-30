"""One scoring path for interactive explanations and automatic selection."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from streamarr.modules.media.models.media import MediaRelease, is_download_link
from streamarr.shared.dates import release_timestamp
from streamarr.shared.extra_data import load_json_object

logger = logging.getLogger(__name__)


def evaluate(title, profile):
    folded = title.casefold()
    matches = []
    for rule in profile.formats:
        terms = [s.strip().casefold() for s in rule.contains.split("|") if s.strip()]
        if any(s in folded for s in terms):
            matches.append({"name": rule.name, "points": rule.points})
        elif rule.required:
            return matches, 0, "required: " + rule.name
    total = sum(r["points"] for r in matches)
    reason = (
        "format_minimum"
        if profile.minimum_score is not None and total < profile.minimum_score
        else None
    )
    return matches, total, reason


def ready_at(release, profile):
    if not profile.usenet_delay and not profile.torrent_delay:
        return None
    links = [x for x in release.links if not x.blacklisted_reason]
    if not links:
        return None
    minutes = min(delay(x, profile) for x in links)
    stamp = release_timestamp(release.publish_date or release.created_at)
    if not stamp or not minutes:
        return None
    when = stamp + timedelta(minutes=minutes)
    return when if when > datetime.now(UTC) else None


def delay(link, profile):
    return (
        profile.usenet_delay
        if link.link_type == "nzb"
        else profile.torrent_delay
        if link.link_type in ("torrent", "magnet")
        else 0
    )


def scoring_context(
    preferences,
    *,
    user_languages,
    allowed_languages,
    supported_video_codecs,
    supported_audio_codecs,
    codec_match_bonus,
    codec_mismatch_penalty,
):
    """Keep per-request overrides out of stored preferences and subsequent requests."""
    context = dict(preferences or {})
    if user_languages:
        context["user_languages"] = user_languages
    if allowed_languages is not None:
        context["allowed_languages"] = allowed_languages
    for key, value in (
        ("supported_video_codecs", supported_video_codecs),
        ("supported_audio_codecs", supported_audio_codecs),
        ("codec_match_bonus", codec_match_bonus),
        ("codec_mismatch_penalty", codec_mismatch_penalty),
    ):
        if value:
            context.setdefault(key, value)
    return context if context or preferences is not None else None


def _usable(release, entry):
    if release.blacklisted_reason:
        entry.update(reason="blocked", detail=release.blacklisted_reason)
        return False
    if any(
        is_download_link(link) and not link.blacklisted_reason for link in release.links
    ):
        return True
    reasons = {
        link.blacklisted_reason for link in release.links if link.blacklisted_reason
    }
    entry.update(reason="no_link", detail=", ".join(sorted(reasons)))
    return False


async def base_score(release, plugin, preferences, *, fallback=25.0):
    """Compute an independent base score without modifying cached metadata."""
    original = load_json_object(release.release_metadata)
    try:
        # Never add derived data to the ORM object's JSON field.
        metadata = original.copy()
        if not metadata and plugin is not None:
            metadata = dict(await plugin.extract_release_metadata(release.title) or {})
        if published := release_timestamp(getattr(release, "publish_date", None)):
            metadata["publish_date"] = published.isoformat()
        score = (
            await plugin.score_release(metadata, preferences)
            if plugin is not None
            else 50.0
        )
        return score, metadata
    except Exception as exc:
        logger.warning("Failed to score release %s: %s", release.title, exc)
        return fallback, original.copy()


def _profile_rank(
    release, metadata, media_type, profile, service, entry, require_links
):
    from streamarr.modules.libraries.types.quality import parse_quality

    quality = parse_quality(metadata, media_type=media_type, title=release.title)
    position = service.profile_position(profile, quality.id)
    entry.update(quality=quality.id, position=position, revision=quality.revision)
    if position is None:
        entry["reason"] = "quality"
        return None
    matches, points, rejected = evaluate(release.title, profile)
    entry.update(matches=matches, score=entry["base"] + points)
    if rejected:
        entry["reason"] = rejected
        return None
    if require_links:
        entry["automatic_after"] = ready_at(release, profile)
    return position, quality.revision, entry["score"]


@dataclass(slots=True)
class _BestRelease:
    """Keep the original indexer order on a tie, including for storage matches."""

    release: MediaRelease | None = None
    rank: tuple | None = None
    decision: dict | None = None

    def consider(self, release: MediaRelease, rank: tuple, decision: dict) -> None:
        if self.rank is None or rank > self.rank:
            self.release, self.rank, self.decision = release, rank, decision


async def select_release(
    releases,
    *,
    media_type,
    plugin,
    preferences,
    profile,
    profile_service,
    decisions,
    require_links,
    storage_policy=None,
):
    """Rank in one pass. Keep the first candidate on ties, preserving indexer order."""
    from streamarr.modules.storage.services.optimization_plan import (
        fits_storage_target,
        preferred_release,
    )

    best = _BestRelease()
    direct = _BestRelease()
    for release in releases:
        entry = {"title": release.title, "reason": "lower_rank"}
        if decisions is not None:
            decisions[str(release.guid)] = entry
        if require_links and not _usable(release, entry):
            continue
        score, metadata = await base_score(release, plugin, preferences)
        entry["base"] = score
        if not score > 0:
            entry["reason"] = "plugin_rejected"
            continue
        rank = (score,)
        if profile is not None:
            rank = _profile_rank(
                release,
                metadata,
                media_type,
                profile,
                profile_service,
                entry,
                require_links,
            )
        if rank is None:
            continue
        best.consider(release, rank, entry)
        if storage_policy and preferred_release(release, storage_policy):
            entry["storage_match"] = True
            direct.consider(release, rank, entry)
    if direct.release is not None and fits_storage_target(
        direct.release, best.release, storage_policy
    ):
        best = direct
    if best.decision is not None:
        best.decision["reason"] = "selected"
    return best.release
