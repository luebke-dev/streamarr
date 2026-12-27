"""Public resource identifiers and the capabilities offered at consent."""

from urllib.parse import urlsplit

from fastapi import HTTPException

from streamarr.core.config import get_app_url
from streamarr.modules.auth.security.mcp_permissions import McpPermission

MCP = "/api/mcp"
PERSONAL = "/api"
HOME_ASSISTANT = "streamarr-home-assistant"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
CATALOG = "catalog"
ACTIVITY = "activity"
CONTROL = "control"
GAME_STATUS = "game_status"
GAME_START = "game_start"
GAME_END = "game_end"
API_SCOPES = (CATALOG, ACTIVITY, CONTROL, GAME_STATUS, GAME_START, GAME_END)
MCP_SCOPES = (CATALOG, *(permission.value for permission in McpPermission))


def issuer() -> str:
    """Never infer OAuth origins from request or forwarding headers."""
    base = get_app_url()
    url = urlsplit(base)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.path
        or url.query
        or url.fragment
    ):
        raise HTTPException(503, "Configure an HTTPS server URL for integrations.")
    return base


def capabilities(target: str) -> tuple[str, ...]:
    return MCP_SCOPES if target == MCP else API_SCOPES


def validate_scopes(target: str, scopes: set[str]) -> bool:
    if (
        target not in {PERSONAL, MCP}
        or CATALOG not in scopes
        or not scopes.issubset(capabilities(target))
    ):
        return False
    if target == PERSONAL:
        if (
            scopes.intersection({CONTROL, GAME_STATUS, GAME_START, GAME_END})
            and ACTIVITY not in scopes
        ):
            return False
        if scopes.intersection({GAME_START, GAME_END}) and GAME_STATUS not in scopes:
            return False
    return True


class OAuthError(Exception):
    """RFC 6749 error code. Descriptions never contain client data."""

    def __init__(self, error: str = "invalid_request", status: int = 400) -> None:
        super().__init__(error)
        self.error = error
        self.status = status
