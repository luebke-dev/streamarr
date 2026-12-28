"""One user action for a local trailer or a permitted on-demand transfer."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Response

from streamarr.modules.acquisition.services.acquisition import instant
from streamarr.modules.downloads.schemas.youtube import TrailerRequest, source_id
from streamarr.modules.downloads.services import trailer_downloads, youtube_music
from streamarr.modules.downloads.services.source_files import (
    expected_path,
    saved_trailers,
)
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.media.services.normalizers import _trailer_candidates
from streamarr.modules.playback.schemas.play_token import PlayTokenCreate
from streamarr.modules.playback.services.tokens import get_play_token_service
from streamarr.shared.media_languages import metadata_language

TrailerState = Literal["ready", "preparing", "on_demand"]


@dataclass(frozen=True)
class TrailerChoice:
    request: TrailerRequest
    state: TrailerState
    file: UUID | None = None


def _selection(row):
    return TrailerRequest(
        source_id=source_id(row["url"]),
        language=row.get("language"),
        cut=row.get("cut"),
        type=row["type"],
    )


def _identity(request):
    return request.source_id, request.language, request.cut, request.type


def _asset_key(asset):
    return (
        asset.source_id,
        asset.variant.get("language"),
        asset.variant.get("cut"),
        asset.variant["type"],
    )


async def choose(db, item, user, candidates) -> TrailerChoice | None:
    if item.media_type not in (MediaType.MOVIES, MediaType.SHOWS, MediaType.EPISODES):
        return None
    options = []
    for row in candidates:
        try:
            request = _selection(row)
        except ValueError:
            continue
        options.append((request, row))
    if not options:
        return None
    saved = {_asset_key(row): row.guid for row in await saved_trailers(db, item)}
    enabled = await youtube_music.enabled(db) and await instant(db, item)
    waiting = (
        {_asset_key(row) for row in await trailer_downloads.pending(db, item.guid)}
        if enabled
        else set()
    )
    languages = [*(user.audio_languages or ()), user.ui_language, "en"]
    preferred = list(dict.fromkeys(filter(None, map(metadata_language, languages))))
    ranked = []
    for request, row in options:
        key = _identity(request)
        local = saved.get(key)
        if not local and (not enabled or request.type == "clip"):
            continue
        state: TrailerState = (
            "ready" if local else "preparing" if key in waiting else "on_demand"
        )
        locale = metadata_language(request.language)
        rank = (
            -preferred.index(locale) if locale in preferred else -len(preferred),
            request.type == "trailer",
            row.get("official") is True,
            bool(local),
            key in waiting,
            str(row.get("published_at") or ""),
            request.source_id,
        )
        ranked.append((rank, TrailerChoice(request, state, local)))
    return max(ranked, key=lambda pair: pair[0])[1] if ranked else None


async def play(db, item, user, response: Response):
    from streamarr.modules.playback.services.play import download_limit_error

    choice = await choose(db, item, user, _trailer_candidates(item))
    if not choice:
        raise HTTPException(404, "Trailer unavailable")
    if choice.file:
        token = await get_play_token_service().create_token(
            PlayTokenCreate(
                user_guid=user.guid,
                content_type="trailer",
                content_id=item.guid,
                file_path=str(expected_path(choice.file) / "trailer.mp4"),
            ),
            ttl=900,
        )
        return {"status": "ready", "token": token.token}
    if choice.state == "on_demand":
        if await download_limit_error(db, user.guid, True):
            raise HTTPException(429, "On-demand download limit reached")
        await trailer_downloads.enqueue(db, user.guid, item, choice.request)
    response.status_code = 202
    return {"status": "preparing"}
