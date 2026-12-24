"""Administrator-triggered account maintenance."""

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.modules.users.services.invite import InviteService


@broker.task(task_name="streamarr.worker:cleanup_expired_invites")
async def cleanup_expired_invites() -> dict[str, int]:
    """Run only when an administrator requests it. No periodic schedule."""
    async with sessionmanager.session() as db:
        return {"deleted": await InviteService(db).cleanup_expired()}
