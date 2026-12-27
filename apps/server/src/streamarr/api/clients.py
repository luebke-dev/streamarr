"""Opt-in authentication for existing end-user routes.

Only routes declaring one of the dependencies below accept personal tokens.
A delegated request keeps its account's restrictions, and may only receive the
fields and operations allowed for a connected app, even for an administrator.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials

from streamarr.api.dependencies import DatabaseSession, get_user_permissions
from streamarr.api.rate_limit import rate_limit
from streamarr.modules.auth.security.dependencies import (
    get_current_user,
    get_current_user_optional,
    security,
)
from streamarr.modules.integrations.services.access import Account, IntegrationError
from streamarr.modules.integrations.services.scopes import (
    ACTIVITY,
    CATALOG,
    CONTROL,
    GAME_END,
    GAME_START,
    GAME_STATUS,
    PERSONAL,
)
from streamarr.modules.integrations.services.tokens import ACCESS_PREFIX, authenticate
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions

_read_limit = rate_limit(scope="integrations-read", max_calls=300, window_seconds=60)
_command_limit = rate_limit(
    scope="integrations-command", max_calls=60, window_seconds=60
)
_game_limit = rate_limit(scope="integrations-game", max_calls=10, window_seconds=60)


async def error_response(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, IntegrationError):
        raise exc
    return JSONResponse({"detail": str(exc)}, status_code=400)


@dataclass(frozen=True)
class Caller:
    user: User
    client: Account | None = None

    async def permissions(self, db: DatabaseSession) -> EffectivePermissions:
        if self.client:
            return self.client.permissions
        return await get_user_permissions(self.user, db)


def _allow(*scopes: str, optional: bool = False):
    """Match any listed right. The device command validator also checks its action."""

    async def caller(
        db: DatabaseSession,
        request: Request,
        response: Response,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    ) -> Caller | None:
        token = credentials.credentials if credentials else ""
        if not token.startswith(ACCESS_PREFIX):
            if optional:
                user = await get_current_user_optional(request, credentials, db)
                return Caller(user) if user else None
            if not credentials:
                raise HTTPException(
                    401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"}
                )
            return Caller(await get_current_user(request, credentials, db))

        await _read_limit(request)
        access = await authenticate(db, request, token, PERSONAL)
        if not access:
            raise HTTPException(
                401, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"}
            )
        grants = frozenset(access.grant.scopes)
        if grants.isdisjoint(scopes):
            raise HTTPException(403, "Permission required for this action")
        response.headers["Cache-Control"] = "private, no-store"
        account = Account(db, access.user, access.permissions, grants)
        return Caller(access.user, account)

    return caller


CatalogCaller = Annotated[Caller, Depends(_allow(CATALOG))]
ActivityCaller = Annotated[Caller, Depends(_allow(ACTIVITY))]
OptionalActivityCaller = Annotated[
    Caller | None, Depends(_allow(ACTIVITY, optional=True))
]
GameViewer = Annotated[Caller, Depends(_allow(GAME_STATUS))]
GameCloser = Annotated[Caller, Depends(_allow(GAME_END))]
DeviceCommander = Annotated[Caller, Depends(_allow(CONTROL, GAME_START))]


async def check_command(
    request: Request, client: Account, *, game: bool = False, end: bool = False
) -> None:
    scope = GAME_END if end else GAME_START if game else CONTROL
    if scope not in client.grants:
        raise HTTPException(403, "Permission required for this action")
    await (_game_limit if game or end else _command_limit)(request)


def limited(data) -> JSONResponse:
    """Return a deliberately small subset without re-expanding default fields."""
    return JSONResponse(data, headers={"Cache-Control": "private, no-store"})
