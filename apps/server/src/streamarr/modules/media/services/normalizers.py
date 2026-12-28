"""Pure normalizers for a media item's remote images and trailers.

Extracted from the (very large) ``api/v1/media.py`` router: these functions
have no request/router dependencies — they turn the loosely-typed
``extra_data`` blobs (provider results, remote images, trailers) into the
clean shapes the image/trailer endpoints return. Kept together so the router
module carries endpoints, not blob-parsing.
"""

from datetime import UTC, datetime
from typing import Literal

from streamarr.modules.media.models.media import MediaItem
from streamarr.shared.extra_data import load_extra_data

# Poster/backdrop discriminator (mirrors the router's alias).
ImageType = Literal["poster", "backdrop"]


def _normalize_remote_image(raw: dict) -> dict | None:
    image_type = raw.get("image_type") or raw.get("type")
    url = raw.get("url") or raw.get("path")
    provider_id = raw.get("provider_id") or raw.get("id") or raw.get("guid") or url
    if image_type not in {"poster", "backdrop"}:
        return None
    if not isinstance(url, str) or not url.strip():
        return None

    provider = (
        raw.get("provider") if isinstance(raw.get("provider"), str) else "metadata"
    )
    thumbnail_url = raw.get("thumbnail_url")
    if not isinstance(thumbnail_url, str):
        thumbnail_url = (
            raw.get("thumbnail") if isinstance(raw.get("thumbnail"), str) else None
        )

    score = raw.get("score")
    if not isinstance(score, (int, float)):
        score = None
    width = raw.get("width")
    if not isinstance(width, int):
        width = None
    height = raw.get("height")
    if not isinstance(height, int):
        height = None
    language = raw.get("language") if isinstance(raw.get("language"), str) else None

    return {
        "provider": provider.strip(),
        "provider_id": str(provider_id),
        "image_type": image_type,
        "url": url.strip(),
        "thumbnail_url": thumbnail_url,
        "width": width,
        "height": height,
        "language": language,
        "score": score,
    }


def _remote_image_candidates(media_item: MediaItem) -> list[dict]:
    extra_data = load_extra_data(media_item)
    candidates: list[dict] = []
    for key in ("remote_images", "image_provider_results"):
        raw_candidates = extra_data.get(key)
        if isinstance(raw_candidates, list):
            candidates.extend(raw for raw in raw_candidates if isinstance(raw, dict))

    if media_item.poster_path:
        candidates.append(
            {
                "provider": "current",
                "id": "poster",
                "type": "poster",
                "url": media_item.poster_path,
            }
        )
    if media_item.backdrop_path:
        candidates.append(
            {
                "provider": "current",
                "id": "backdrop",
                "type": "backdrop",
                "url": media_item.backdrop_path,
            }
        )

    normalized = [_normalize_remote_image(raw) for raw in candidates]
    return [candidate for candidate in normalized if candidate is not None]


def _parse_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        return None


TRAILER_KEYS = (
    "trailers",
    "tmdb_trailers",
    "remote_trailers",
    "video_provider_results",
    "videos",
)


def _normalize_trailer(raw: dict) -> dict | None:
    url = raw.get("url") or raw.get("path") or raw.get("uri")
    provider_id = raw.get("provider_id") or raw.get("id") or raw.get("key") or url
    name = raw.get("name") or raw.get("title") or "Trailer"
    trailer_type = raw.get("type") or raw.get("video_type") or "trailer"
    if not isinstance(trailer_type, str) or trailer_type.lower() not in {
        "trailer",
        "teaser",
        "clip",
    }:
        return None
    if not isinstance(url, str) or not url.strip():
        site = raw.get("site") if isinstance(raw.get("site"), str) else None
        key = raw.get("key") if isinstance(raw.get("key"), str) else None
        if site and key and site.lower() == "youtube":
            url = f"https://www.youtube.com/watch?v={key}"
        else:
            return None

    provider = (
        raw.get("provider") if isinstance(raw.get("provider"), str) else "metadata"
    )
    site = raw.get("site") if isinstance(raw.get("site"), str) else None
    language = raw.get("language") or raw.get("iso_639_1")
    language = (
        language.strip().replace("_", "-").lower() if isinstance(language, str) else ""
    )
    cut = raw.get("cut") or raw.get("edition")
    cut = cut.strip() if isinstance(cut, str) else None
    if cut and len(cut) > 128:
        return None
    official = raw.get("official")
    if not isinstance(official, bool):
        official = None

    return {
        "id": str(provider_id).strip(),
        "type": trailer_type.lower(),
        "cut": cut or None,
        "name": str(name),
        "url": url.strip(),
        "provider": provider.strip() or "metadata",
        "provider_id": str(provider_id) if provider_id is not None else None,
        "site": site,
        "language": language or None,
        "official": official,
        "published_at": _parse_datetime(
            raw.get("published_at") or raw.get("published_date")
        ),
    }


def _trailer_candidates(media_item: MediaItem) -> list[dict]:
    extra_data = load_extra_data(media_item)
    candidates: list[dict] = []
    for key in TRAILER_KEYS:
        raw_candidates = extra_data.get(key)
        if isinstance(raw_candidates, list):
            candidates.extend(raw for raw in raw_candidates if isinstance(raw, dict))

    normalized = [_normalize_trailer(raw) for raw in candidates]
    deduped: dict[tuple[str, ...], dict] = {}
    for candidate in normalized:
        if candidate is None:
            continue
        # The parent is fixed for this call. One provider ID can refer to
        # several languages and cuts. Keep the manually supplied entry first.
        identity = (
            candidate["provider"].casefold(),
            candidate["id"],
            candidate["language"] or "",
            candidate["type"],
            (candidate["cut"] or "").casefold(),
        )
        deduped.setdefault(identity, candidate)
    return list(deduped.values())


def _find_remote_image(
    media_item: MediaItem,
    *,
    image_type: ImageType,
    provider: str,
    provider_id: str,
) -> dict | None:
    provider_key = provider.strip().lower()
    provider_id_key = provider_id.strip()
    for candidate in _remote_image_candidates(media_item):
        if (
            candidate["image_type"] == image_type
            and candidate["provider"].lower() == provider_key
            and candidate["provider_id"] == provider_id_key
        ):
            return candidate
    return None


def _image_language_matches(
    candidate: dict,
    *,
    language: str | None,
    include_language_neutral: bool,
) -> bool:
    if not language:
        return True

    candidate_language = candidate.get("language")
    if not candidate_language:
        return include_language_neutral
    return str(candidate_language).casefold() == language.casefold()


def _provider_media_type(media_item: MediaItem) -> str:
    media_type = media_item.media_type.value
    if media_type in {"SHOWS", "SEASONS", "EPISODES"}:
        return "show"
    if media_type == "GAMES":
        return "game"
    if media_type in {"MUSIC", "ARTISTS", "ALBUMS", "SONGS"}:
        return "music"
    return "movie"


def _provider_id_for_media_item(media_item: MediaItem, provider: str) -> str | None:
    extra_data = load_extra_data(media_item)
    external_ids = extra_data.get("external_ids")
    if isinstance(external_ids, dict):
        provider_id = external_ids.get(provider)
        if provider_id:
            return str(provider_id)
    return None


# ==================== Media Items CRUD ====================
