"""Process runner that applies persisted network settings before uvicorn starts."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import uvicorn

import streamarr.runtime.models  # noqa: F401  Register relationships before loading network settings.
from streamarr.core.config import settings
from streamarr.core.database import DatabaseSessionManager
from streamarr.modules.settings.services.network_runtime import (
    get_network_runtime_config,
)

logger = logging.getLogger(__name__)


async def _load_runtime_config():
    # asyncio.run closes this loop before uvicorn starts its own. Never
    # hand an asyncpg connection from this bootstrap loop to the API pool.
    bootstrap = DatabaseSessionManager(settings.database_url)
    try:
        async with bootstrap.session() as db:
            return await get_network_runtime_config(db)
    finally:
        await bootstrap.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run streamarr API server")
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    config = asyncio.run(_load_runtime_config())

    os.environ["STREAMARR_EFFECTIVE_BIND_HOST"] = config.bind_host
    os.environ["STREAMARR_EFFECTIVE_BIND_PORT"] = str(config.bind_port)
    os.environ["STREAMARR_EFFECTIVE_ENABLE_HTTPS"] = str(config.enable_https).lower()

    uvicorn_kwargs = {
        "proxy_headers": False,
        "access_log": False,
        "host": config.bind_host,
        "port": config.bind_port,
        "reload": args.reload,
    }
    if config.enable_https:
        if config.ssl_files_present:
            uvicorn_kwargs["ssl_certfile"] = config.ssl_certificate_path
            uvicorn_kwargs["ssl_keyfile"] = config.ssl_key_path
        else:
            logger.warning(
                "HTTPS is enabled but certificate/key files are missing; "
                "starting without TLS"
            )

    uvicorn.run("streamarr.runtime.api:app", **uvicorn_kwargs)


if __name__ == "__main__":
    main()
