"""Issue one setup key from the backend container. Never log the key."""

import asyncio

from sqlalchemy import select

import streamarr.runtime.models  # noqa: F401
from streamarr.core.database import sessionmanager
from streamarr.infrastructure.cache.redis_client import close_redis
from streamarr.modules.setup.services.setup_key import issue_setup_key
from streamarr.modules.users.models.user import User


async def main() -> None:
    try:
        async with sessionmanager.session() as db:
            if await db.scalar(select(User.guid).limit(1)) is not None:
                raise SystemExit(
                    "Streamarr already has users. Sign in as administrator."
                )
            print(await issue_setup_key())  # noqa: T201 - explicit CLI output
    finally:
        await close_redis()
        await sessionmanager.close()


if __name__ == "__main__":
    asyncio.run(main())
