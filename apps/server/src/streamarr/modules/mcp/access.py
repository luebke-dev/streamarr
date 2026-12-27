"""Bind the authenticated account to a single MCP request."""

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError

from streamarr.modules.integrations.services.access import Account as Account
from streamarr.modules.integrations.services.access import Limit as Limit
from streamarr.modules.integrations.services.access import Page as Page


def account(ctx: Context) -> Account:
    request = ctx.request_context.request
    if request is None:
        raise ToolError("A signed-in request is required.")
    return request.state.mcp_access
