"""Issue one setup key from the backend container. Never log the key."""

import asyncio

import streamarr.runtime.models  # noqa: F401
from streamarr.core.database import sessionmanager
from streamarr.infrastructure.cache.redis_client import close_redis
from streamarr.modules.setup.services.installation import InstallationService
from streamarr.modules.setup.services.setup_key import issue_setup_key


async def main() -> None:
    try:
        async with sessionmanager.session() as db:
            if any(await InstallationService(db).state()):
                raise SystemExit(
                    "Streamarr is already installed. Sign in as administrator."
                )
            print(await issue_setup_key())  # noqa: T201 - explicit CLI output
    finally:
        await close_redis()
        await sessionmanager.close()


if __name__ == "__main__":
    asyncio.run(main())
