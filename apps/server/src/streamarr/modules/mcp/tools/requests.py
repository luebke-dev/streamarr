"""End-user requests and explicit on-demand acquisition through the playback service."""

from typing import Annotated, Any, Literal
from uuid import UUID

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field, StrictBool

from streamarr.modules.acquisition import queries
from streamarr.modules.acquisition.services import requests as acquisition
from streamarr.modules.acquisition.services.acquisition import instant
from streamarr.modules.mcp.access import Page, account
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.playback.services.play import resolve_play_action


def _summary(case) -> dict[str, Any]:
    return {
        "guid": str(case.guid),
        "media_guid": str(case.media_item_guid),
        "kind": case.kind,
        "status": case.status,
        "quality": case.quality,
        "updated_at": case.updated_at.isoformat(),
    }


async def my_requests(ctx: Context, page: Page = 1) -> dict[str, Any]:
    """Check only my own media requests and issue reports."""
    a = account(ctx)
    rows = await queries.cases_page(
        a.db, a.user, a.permissions, (page - 1) * 100, own_only=True
    )
    return {
        "items": [{**_summary(row["case"]), "title": row["title"]} for row in rows],
        "page": page,
    }


async def request_media(
    ctx: Context,
    guid: UUID,
    note: Annotated[str, Field(max_length=1500)] = "",
    quality: Literal["auto", "hd", "4k"] = "auto",
    confirmed: StrictBool = False,
) -> dict[str, Any]:
    """Submit a personal request where instant downloads are off. Confirm possible automatic approval."""
    if not confirmed:
        raise ToolError(
            "Ask before submitting this request. It may be approved automatically."
        )
    a = account(ctx)
    body = acquisition.Request(quality=quality, text=note)
    return _summary(await acquisition.request(guid, body, a.db, a.user, a.permissions))


async def update_request(
    ctx: Context,
    request_guid: UUID,
    action: Literal["comment", "cancel"],
    confirmed: StrictBool = False,
    note: Annotated[str, Field(max_length=1500)] = "",
) -> dict[str, Any]:
    """Comment on or cancel one of my own requests."""
    a = account(ctx)
    if action == "cancel" and not confirmed:
        raise ToolError("Confirm canceling this request first.")
    body = acquisition.Update(action=action, text=note)
    return _summary(
        await acquisition.update_case(
            request_guid, body, a.db, a.user, a.permissions, own_only=True
        )
    )


async def download_on_demand(
    ctx: Context, guid: UUID, confirmed: StrictBool = False
) -> dict[str, Any]:
    """Start an allowed server download for a single playable title after explicit user confirmation."""
    if not confirmed:
        raise ToolError("Ask the user to confirm this on-demand download first.")
    a = account(ctx)
    item = await a.visible(guid)
    if item.media_type not in {
        MediaType.MOVIES,
        MediaType.EPISODES,
        MediaType.SONGS,
        MediaType.BOOKS,
        MediaType.AUDIOBOOK_CHAPTERS,
    }:
        raise ToolError("Select one playable title.")
    if not await instant(a.db, item):
        return {"status": "request_required"}
    result = await resolve_play_action(a.db, item, guid, a.user.guid)
    return {
        "status": result.status,
        "download_status": result.download_status,
        "progress": result.download_progress,
        "phase": result.download_phase,
    }
