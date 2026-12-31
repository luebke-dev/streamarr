"""End-user requests and explicit on-demand acquisition through the playback service."""

from typing import Annotated, Any, Literal
from uuid import UUID

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field, StrictBool

from streamarr.modules.acquisition import queries
from streamarr.modules.acquisition.models.media_watch import MediaIssue, MediaRequest
from streamarr.modules.acquisition.services import requests as acquisition
from streamarr.modules.integrations.services.access import PLAYABLE_TYPES
from streamarr.modules.mcp.access import Page, account
from streamarr.modules.playback.services.play import resolve_play_action


def _summary(case) -> dict[str, Any]:
    return {
        "guid": str(case.guid),
        "media_guid": str(case.media_item_guid),
        **({"reason": case.reason} if isinstance(case, MediaIssue) else {}),
        "status": case.status,
        "updated_at": case.updated_at.isoformat(),
    }


async def my_requests(ctx: Context, page: Page = 1) -> dict[str, Any]:
    """Check only my own media requests."""
    return await _mine(ctx, page, MediaRequest)


async def my_issues(ctx: Context, page: Page = 1) -> dict[str, Any]:
    """Check only my own reported playback issues."""
    return await _mine(ctx, page, MediaIssue)


async def _mine(ctx, page, model):
    a = account(ctx)
    rows = await queries.thread_page(
        a.db, model, a.user, a.permissions, (page - 1) * 100, own_only=True
    )
    return {
        "items": [{**_summary(row["entry"]), "title": row["title"]} for row in rows],
        "page": page,
    }


async def request_media(
    ctx: Context,
    guid: UUID,
    note: Annotated[str, Field(max_length=1500)] = "",
    confirmed: StrictBool = False,
) -> dict[str, Any]:
    """Submit a personal request where instant downloads are off. Confirm possible automatic approval."""
    if not confirmed:
        raise ToolError(
            "Ask before submitting this request. It may be approved automatically."
        )
    a = account(ctx)
    body = acquisition.Request(text=note)
    return _summary(await acquisition.request(guid, body, a.db, a.user, a.permissions))


async def update_request(
    ctx: Context,
    request_guid: UUID,
    action: Literal["comment", "cancel"],
    confirmed: StrictBool = False,
    note: Annotated[str, Field(max_length=1500)] = "",
) -> dict[str, Any]:
    """Comment on or cancel one of my own requests."""
    body = acquisition.RequestUpdate(action=action, text=note)
    return await _update(ctx, request_guid, body, confirmed)


async def update_issue(
    ctx: Context,
    issue_guid: UUID,
    action: Literal["comment", "cancel"],
    confirmed: StrictBool = False,
    note: Annotated[str, Field(max_length=1500)] = "",
) -> dict[str, Any]:
    """Comment on or withdraw one of my own playback issues."""
    body = acquisition.IssueUpdate(action=action, text=note)
    return await _update(ctx, issue_guid, body, confirmed)


async def _update(ctx, guid, body, confirmed):
    if body.action == "cancel" and not confirmed:
        raise ToolError("Confirm cancellation first.")
    a = account(ctx)
    return _summary(
        await acquisition.update_thread(
            guid, body, a.db, a.user, a.permissions, own_only=True
        )
    )


async def download_on_demand(
    ctx: Context,
    guid: UUID,
    confirmed: StrictBool = False,
    confirmed_quality: UUID | None = None,
) -> dict[str, Any]:
    """Start an allowed server download after explicit user confirmation.

    On confirm_quality, warn the user about this edition and wait for approval
    before retrying with its quality_warning.source_id as confirmed_quality.
    """
    if not confirmed:
        raise ToolError("Ask the user to confirm this on-demand download first.")
    a = account(ctx)
    item = await a.playable(guid)
    if item.media_type not in PLAYABLE_TYPES:
        raise ToolError("Select one playable title.")
    result = await resolve_play_action(
        a.db,
        item,
        guid,
        a.user.guid,
        intent="download",
        confirmed_quality=confirmed_quality,
    )
    if result.quality_warning:
        return {"status": result.status, "quality_warning": result.quality_warning}
    if result.status == "request":
        return {"status": "request_required"}
    return {
        "status": result.status,
        "download_status": result.download_status,
        "progress": result.download_progress,
        "phase": result.download_phase,
    }
