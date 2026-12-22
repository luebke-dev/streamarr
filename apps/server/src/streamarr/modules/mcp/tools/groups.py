"""Use the same party controls, visibility rules and sync broadcasts as the UI."""

from typing import Annotated, Any, Literal
from uuid import UUID

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field, StrictBool

from streamarr.modules.mcp.access import account
from streamarr.modules.watchparty.routes import parties
from streamarr.modules.watchparty.schemas.party import (
    PlaybackSync,
    WatchPartyCreate,
    WatchPartyJoin,
    WatchPartyResponse,
)
from streamarr.modules.watchparty.services.party import WatchPartyService


def _summary(group: WatchPartyResponse, owner: UUID) -> dict[str, Any]:
    return {
        "guid": str(group.guid),
        "name": group.name,
        "host": group.owner_id == owner,
        "can_control": group.allow_control or group.owner_id == owner,
        "members": sum(m.is_connected for m in group.members),
        "media_guid": str(group.media_id) if group.media_id else None,
        "title": group.media_title,
        "position_seconds": group.adjusted_current_time,
        "playing": group.is_playing,
    }


async def list_groups(ctx: Context) -> dict[str, Any]:
    """List visible open watch parties, following library, age and friends settings."""
    a = account(ctx)
    directory = await WatchPartyService(a.db).directory(a.user.guid)
    return directory.model_dump(mode="json")


async def group_status(ctx: Context, group_guid: UUID) -> dict[str, Any]:
    """Show the current playback state of a group you belong to."""
    a = account(ctx)
    group = await WatchPartyService(a.db).get_session(group_guid, a.user.guid)
    if not group:
        raise ToolError("Group unavailable.")
    return _summary(group, a.user.guid)


async def create_group(
    ctx: Context,
    name: Annotated[str, Field(min_length=1, max_length=80)],
    media_guid: UUID | None = None,
    allow_member_control: bool = False,
) -> dict[str, Any]:
    """Create a watch party, optionally for a movie or episode. Join codes stay in Streamarr."""
    a = account(ctx)
    data = WatchPartyCreate(
        name=name, media_id=media_guid, allow_control=allow_member_control
    )
    result = await WatchPartyService(a.db).create_session(a.user.guid, data)
    return _summary(result, a.user.guid)


async def join_group(
    ctx: Context, group_guid: UUID | None = None, code: str | None = None
) -> dict[str, Any]:
    """Join by visible group GUID or by a code explicitly supplied by the user."""
    a = account(ctx)
    await parties.join_rate_limit(ctx.request_context.request)
    data = WatchPartyJoin(party_id=group_guid, party_code=code)
    result = await parties.join_watch_party(data, a.db, a.user)
    return _summary(result, a.user.guid)


async def control_group(
    ctx: Context,
    group_guid: UUID,
    action: Literal["pause", "resume", "seek"],
    position_seconds: Annotated[float, Field(ge=0, le=604800, allow_inf_nan=False)]
    | None = None,
) -> dict[str, Any]:
    """Pause, resume or seek the shared player when the host allows it."""
    a = account(ctx)
    state = await WatchPartyService(a.db).get_session(group_guid, a.user.guid)
    if not state or (action == "seek") != (position_seconds is not None):
        raise ToolError("Choose a joined group and provide a position only for seek.")
    data = PlaybackSync(
        current_time=position_seconds
        if position_seconds is not None
        else state.adjusted_current_time,
        is_playing=state.is_playing if action == "seek" else action == "resume",
        playback_rate=state.playback_rate,
    )
    result = await parties.sync_playback(group_guid, data, a.db, a.user)
    return _summary(result, a.user.guid)


async def leave_group(
    ctx: Context, group_guid: UUID, confirm_end: StrictBool = False
) -> dict[str, Any]:
    """Leave a group. Hosting ends the session for everyone and requires explicit confirmation."""
    a = account(ctx)
    service = WatchPartyService(a.db)
    group = await service.get_session(group_guid, a.user.guid)
    if not group:
        raise ToolError("Group unavailable.")
    if group.owner_id == a.user.guid:
        if not confirm_end:
            raise ToolError(
                "Ask the host before ending the session for all participants."
            )
        await service.end_session(group_guid, host_id=a.user.guid)
        return {"ended": True}
    await service.leave_session(a.user.guid, group_guid)
    return {"left": True}
