"""Each player owns their library. The administrator view requires explicit consent."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    field_validator,
)

from streamarr.api.dependencies import (
    CurrentSuperuser,
    CurrentUser,
    DatabaseSession,
    UserPermissionsDep,
)
from streamarr.api.private_input import PrivateInputRoute
from streamarr.api.rate_limit import rate_limit
from streamarr.modules.gaming.models.installations import StoreLibrary
from streamarr.modules.gaming.services import launchers
from streamarr.modules.gaming.services import store_libraries as service
from streamarr.modules.users.models.user import User

router = APIRouter(route_class=PrivateInputRoute)
limit = rate_limit(max_calls=20, window_seconds=60, scope="store_library_refresh")


class Refresh(BaseModel):
    model_config = ConfigDict(extra="forbid")
    steam_id: str | None = Field(default=None, pattern=r"^[1-9][0-9]{16}$")
    key: SecretStr | None = Field(default=None, min_length=8, max_length=96)

    @field_validator("key")
    @classmethod
    def printable_key(cls, key):
        if key and (
            not key.get_secret_value().isascii() or not key.get_secret_value().isalnum()
        ):
            raise ValueError("Invalid key")
        return key


class Sharing(BaseModel):
    share_with_admin: StrictBool
    revision: UUID | None = None


@router.get("")
async def personal_libraries(
    response: Response,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    response.headers["Cache-Control"] = "private, no-store"
    return await service.library_view(db, current_user, permissions)


@router.post("/{store}/refresh", dependencies=[Depends(limit)])
async def refresh(
    store: str,
    request: Refresh,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    return {
        "status": await service.refresh(db, current_user, permissions, store, request)
    }


@router.post("/{store}/collect")
async def collect(
    store: str,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    return {"status": await service.collect(db, current_user, permissions, store)}


@router.put("/{store}/sharing")
async def sharing(
    store: str,
    request: Sharing,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    row = await db.get(StoreLibrary, (current_user.guid, store))
    if not row:
        raise HTTPException(404, "store_unavailable")
    if request.share_with_admin:
        profile = await service.require_profile(db, current_user, permissions, store)
        if (
            request.revision != row.version
            or row.binding != launchers.binding_id(profile, launchers.BY_KEY[store])
            or not service.recent(row)
            or await service.logout_event(row)
        ):
            raise HTTPException(409, "library_changed")
    row.share_with_admin = request.share_with_admin
    await service.persist(db)
    return {"share_with_admin": row.share_with_admin}


@router.delete("/{store}", status_code=204)
async def disconnect(store: str, db: DatabaseSession, current_user: CurrentUser):
    row = await db.get(StoreLibrary, (current_user.guid, store))
    if row:
        await db.delete(row)
        await service.persist(db)


@router.get("/shared/{owner}")
async def shared(
    owner: UUID, response: Response, db: DatabaseSession, current_user: CurrentSuperuser
):
    response.headers["Cache-Control"] = "private, no-store"
    user = await db.get(User, owner)
    return await service.shared_libraries(db, user) if user else []
