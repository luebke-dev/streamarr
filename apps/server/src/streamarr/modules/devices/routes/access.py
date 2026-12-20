from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.devices.services.device import DeviceService
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService


def _can_control_device(user: User, device) -> bool:
    return user.is_superuser or device.user_id == user.guid


async def _get_controllable_device(
    service: DeviceService,
    device_guid: UUID,
    current_user: User,
):
    device = await service.get_by_id(device_guid)
    if not device or not _can_control_device(current_user, device):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Device not found",
        )
    return device


async def _get_device_permission_context(
    session: AsyncSession,
    current_user: User,
    device,
) -> tuple[User, object]:
    permission_user = current_user
    if device.user_id != current_user.guid:
        permission_user = await session.get(User, device.user_id)
        if not permission_user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Device owner not found",
            )
    permissions = await PermissionService(session).resolve_user_permissions(
        permission_user.guid
    )
    return permission_user, permissions
