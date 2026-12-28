"""Bind the authenticated account to a single MCP request."""

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.core.config import get_app_url
from streamarr.core.database import get_db_session
from streamarr.modules.auth.security.api_key_utils import MCP_KEY_PREFIX
from streamarr.modules.auth.security.dependencies import (
    enforce_user_policy,
    resolve_user_from_api_key,
    security,
)
from streamarr.modules.integrations.services.access import Account as Account
from streamarr.modules.integrations.services.access import Limit as Limit
from streamarr.modules.integrations.services.access import Page as Page
from streamarr.modules.integrations.services.scopes import MCP
from streamarr.modules.integrations.services.tokens import (
    ACCESS_PREFIX,
    authenticate,
)
from streamarr.modules.users.models.user import User


async def get_mcp_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    session: AsyncSession = Depends(get_db_session),
) -> User:
    """Accept an MCP key or an OAuth access token bound to this MCP resource."""
    raw = credentials.credentials if credentials else ""
    if raw.startswith(ACCESS_PREFIX):
        access = await authenticate(session, request, raw, MCP)
        if access:
            request.state.mcp_policy = access.permissions
            request.state.mcp_permissions = frozenset(access.grant.scopes)
            return access.user
    elif raw.startswith(MCP_KEY_PREFIX):
        user = await resolve_user_from_api_key(raw, session, mcp_request=request)
        if user:
            await enforce_user_policy(
                user, session, request, permissions=request.state.mcp_policy
            )
            return user

    meta = get_app_url() + "/.well-known/oauth-protected-resource" + MCP
    raise HTTPException(
        401,
        "MCP key or access token required",
        headers={"WWW-Authenticate": f'Bearer resource_metadata="{meta}"'},
    )


def account(ctx: Context) -> Account:
    request = ctx.request_context.request
    if request is None:
        raise ToolError("A signed-in request is required.")
    return request.state.mcp_access
