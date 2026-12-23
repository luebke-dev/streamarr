"""Opt-in reverse connections to Link. The only possible target is the local TLS gateway."""

import asyncio
import hashlib
import json
import logging
import os
import random
import re
import ssl
import tempfile
import time

from streamarr.modules.link.services import cloud

log = logging.getLogger(__name__)


def address(value):
    host, port = value.rsplit(":", 1)
    if not re.fullmatch(r"[a-zA-Z0-9.-]{1,253}", host) or not 1 <= int(port) <= 65535:
        raise ValueError("Invalid address")
    return host, int(port)


def gateway() -> str:
    return os.getenv("STREAMARR_LINK_GATEWAY", "").strip() or "link-gateway:443"


def gateway_configured() -> bool:
    """Check configuration syntax without connecting to a possibly disabled service."""
    try:
        address(gateway())
    except ValueError:
        return False
    return True


def config(private):
    return cloud.directory() / ("remote-" + cloud.public(private))


def _admin_grant(private):
    return cloud.directory() / ("admin-" + cloud.public(private))


def administration_enabled(private=None) -> bool:
    """Only approve the exact tunnel configuration granted by a local admin."""
    try:
        private = private or cloud.key()
        return bool(
            private
            and enabled(private)
            and _admin_grant(private).samefile(config(private))
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False


def set_administration(private, allow: bool) -> None:
    """Bind the grant to the current file, so a new tunnel always starts closed."""
    grant = _admin_grant(private)
    if not allow:
        grant.unlink(missing_ok=True)
        return
    if not enabled(private):
        raise ValueError("Enable remote access first")
    if administration_enabled(private):
        return
    grant.unlink(missing_ok=True)
    # enable() atomically replaces the config. Even an interrupted change cannot
    # carry a grant across that replacement or recreate a disabled tunnel.
    os.link(config(private), grant)


def live(private):
    return cloud.directory() / ("online-" + cloud.public(private))


def enabled(private):
    try:
        data = json.loads(config(private).read_text())
        if data["origin"] == cloud.origin():
            return data
    except FileNotFoundError:
        pass
    return None


def online(private):
    try:
        return time.time() - live(private).stat().st_mtime < 6
    except FileNotFoundError:
        return False


def disable(private):
    config(private).unlink(missing_ok=True)
    set_administration(private, False)
    live(private).unlink(missing_ok=True)


async def allowed():
    from sqlalchemy import select

    from streamarr.core.database import sessionmanager
    from streamarr.modules.settings.models.setting import Setting

    async with sessionmanager.session() as db:
        result = await db.execute(
            select(Setting.value).where(Setting.key == "network.remote_access_enabled")
        )
        return result.scalar_one_or_none() is not False


async def enable(private, info):
    host = info["host"]
    prefix = hashlib.sha256(cloud.public(private).encode()).hexdigest()[:32]
    if not host.startswith(prefix + ".") or not re.fullmatch(
        r"[a-z0-9.-]{1,253}", host
    ):
        raise ValueError("Unexpected hostname")
    edges = info["edges"]
    if not isinstance(edges, list) or not 1 <= len(edges) <= 4:
        raise ValueError("Invalid edges")
    for item in edges:
        address(item)
    if not await allowed():
        raise ValueError("Remote access disabled")
    async with asyncio.timeout(3):
        _, writer = await asyncio.open_connection(*address(gateway()))
        writer.close()
    with tempfile.NamedTemporaryFile(dir=cloud.directory(), delete=False) as tmp:
        tmp.write(
            json.dumps(
                {"host": host, "edges": edges, "origin": cloud.origin()}
            ).encode()
        )
    os.replace(tmp.name, config(private))


async def pipe(source, target):
    while data := await source.read(65536):
        target.write(data)
        await target.drain()


async def forward(reader, writer):
    async with asyncio.timeout(5):
        local, sink = await asyncio.open_connection(*address(gateway()))
    try:
        tasks = [
            asyncio.create_task(pipe(reader, sink)),
            asyncio.create_task(pipe(local, writer)),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        sink.close()


async def session(reader, writer):
    try:
        async with asyncio.timeout(86400):
            await forward(reader, writer)
    except OSError:
        pass
    finally:
        writer.close()


async def slot(private, edge, ctx, ready, active):
    delay = 1
    while True:
        writer = None
        handed_off = False
        try:
            async with asyncio.timeout(10):
                reader, writer = await asyncio.open_connection(*address(edge), ssl=ctx)
                challenge = (await reader.readexactly(32)).decode("ascii")
                if not re.fullmatch("[0-9a-f]{32}", challenge):
                    raise ValueError("Invalid challenge")
                body = json.dumps(cloud.sign(private, "edge", challenge)).encode()
                writer.write(len(body).to_bytes(2, "big") + body)
                if await reader.readexactly(1) != b"R":
                    raise ValueError("Registration failed")
            delay = 1
            ready.add(writer)
            while True:
                flag = await asyncio.wait_for(reader.readexactly(1), 35)
                if flag == b"S":
                    break
                if flag != b"P":
                    raise ValueError("Unknown command")
            ready.discard(writer)
            if len(active) < 48:
                task = asyncio.create_task(session(reader, writer))
                active.add(task)
                task.add_done_callback(active.discard)
                handed_off = True
        except (OSError, ValueError, asyncio.IncompleteReadError):
            pass
        finally:
            ready.discard(writer)
            if writer and not handed_off:
                writer.close()
        if not handed_off:
            await asyncio.sleep(random.uniform(delay / 2, delay))
            delay = min(delay * 2, 30)


async def run(private, data):
    ctx = ssl.create_default_context(cafile=os.getenv("STREAMARR_CLOUD_CA_FILE"))
    ready = set()
    active = set()
    tasks = set()
    try:
        while enabled(private) == data and await asyncio.wait_for(allowed(), 4):
            for edge in data["edges"]:
                # Each slot carries at most one connection, with independent retries.
                pool = [t for t in tasks if t.get_name() == edge and not t.done()]
                for _ in range(6 - len(pool)):
                    tasks.add(
                        asyncio.create_task(
                            slot(private, edge, ctx, ready, active), name=edge
                        )
                    )
            if ready:
                live(private).touch(mode=0o600)
            await asyncio.sleep(1)
    finally:
        tasks.update(active)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        live(private).unlink(missing_ok=True)


async def supervise():
    import fcntl

    while True:
        try:
            private = cloud.key()
            if private and (data := enabled(private)):
                with (cloud.directory() / "connector.lock").open("a") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pass
                    else:
                        await run(private, data)
        except Exception:
            log.warning("Streamarr Link connector unavailable. Retrying.")
        await asyncio.sleep(2)
