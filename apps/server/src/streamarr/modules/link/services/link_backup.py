"""Only pg_dump custom archives. No library, settings export or media traversal."""

import asyncio
import base64
import contextlib
import os
import re
import tempfile
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from streamarr.infrastructure.storage.files import pinned_directory
from streamarr.modules.link.services import cloud
from streamarr.modules.storage.jobs.backup import backup_dir, run_pg_dump_backup

CHUNK = 512 * 1024


def cipher(key):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", key):
        raise ValueError("Invalid recovery key")
    raw = base64.urlsafe_b64decode(key + "=")
    if cloud.encode(raw) != key:
        raise ValueError("Invalid recovery key")
    return AESGCM(raw)


def schedule_path(private):
    return cloud.directory() / ("daily-" + cloud.public(private))


def schedule(private, key):
    path = schedule_path(private)
    if key is None:
        path.unlink(missing_ok=True)
        return
    cipher(key)
    with tempfile.NamedTemporaryFile(dir=cloud.directory(), delete=False) as tmp:
        tmp.write(key.encode())
    os.replace(tmp.name, path)


def aad(uid, index, parts):
    return f"streamarr-pgdump-v1:{uid}:{index}:{parts}".encode()


def _open_dump(path):
    source = open(
        path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW)
    )
    try:
        size = os.fstat(source.fileno()).st_size
        parts = (size + CHUNK - 1) // CHUNK
        if not 1 <= parts <= 4096 or source.read(5) != b"PGDMP":
            raise ValueError("Invalid dump or size")
        source.seek(0)
        return source, size, parts
    except Exception:
        source.close()
        raise


async def upload(private, key, path):
    aes = cipher(key)
    uid = str(uuid4())
    if path.parent != backup_dir() or not re.fullmatch(
        r"streamarr-db-[0-9TZ-]+\.dump", path.name
    ):
        raise ValueError("Not a Streamarr dump")
    source, size, parts = await asyncio.to_thread(_open_dump, path)
    with source:
        async with cloud.client(60) as client:
            await cloud.request(
                private, "backup-start", f"{uid}.{parts}", transport=client
            )
            try:
                for index in range(parts):
                    data = await asyncio.to_thread(source.read, CHUNK)
                    if len(data) != min(CHUNK, size - index * CHUNK):
                        raise ValueError("Dump changed")
                    nonce = os.urandom(12)
                    payload = cloud.encode(
                        nonce + aes.encrypt(nonce, data, aad(uid, index, parts))
                    )
                    result = await cloud.request(
                        private,
                        "backup-put",
                        f"{uid}.{index}.{payload}",
                        transport=client,
                    )
                    if result.get("complete") != (index == parts - 1):
                        raise ValueError("Upload not confirmed")
            except (Exception, asyncio.CancelledError):
                with contextlib.suppress(httpx.HTTPError, OSError, ValueError):
                    await cloud.request(private, "backup-abort", uid, transport=client)
                raise
    return {"id": uid}


async def create(private, key):
    cipher(key)
    result = await run_pg_dump_backup("link")
    if not result.get("file"):
        raise RuntimeError("pg_dump unavailable")
    return await upload(private, key, Path(result["file"]))


async def recover(private, key, uid):
    """Stage an authenticated archive for pg_restore. Never overwrite the live DB."""
    uid = str(UUID(str(uid)))
    aes = cipher(key)
    root = backup_dir()
    root.mkdir(exist_ok=True, parents=True)
    filename = f"streamarr-recovered-{uid}.dump"
    async with cloud.client(60) as client:
        with tempfile.NamedTemporaryFile(dir=root) as tmp:
            index = 0
            parts = None
            while parts is None or index < parts:
                result = await cloud.request(
                    private, "backup-get", f"{uid}.{index}", transport=client
                )
                if parts is None:
                    parts = result["parts"]
                if not 1 <= parts <= 4096 or result["parts"] != parts:
                    raise ValueError("Invalid part count")
                payload = result["payload"]
                raw = base64.b64decode(
                    payload + "=" * (-len(payload) % 4), altchars=b"-_", validate=True
                )
                try:
                    data = aes.decrypt(raw[:12], raw[12:], aad(uid, index, parts))
                except InvalidTag as exc:
                    raise ValueError("Backup authentication failed") from exc
                if (
                    (index == 0 and not data.startswith(b"PGDMP"))
                    or not 1 <= len(data) <= CHUNK
                    or (index + 1 < parts and len(data) != CHUNK)
                ):
                    raise ValueError("Invalid archive")
                await asyncio.to_thread(tmp.write, data)
                index += 1
            tmp.flush()
            await asyncio.to_thread(os.fsync, tmp.fileno())
            with pinned_directory(root) as directory:
                source = Path(tmp.name).name
                actual = os.stat(source, dir_fd=directory, follow_symlinks=False)
                if not os.path.samestat(os.fstat(tmp.fileno()), actual):
                    raise ValueError("Temporary archive replaced")
                os.link(
                    source,
                    filename,
                    src_dir_fd=directory,
                    dst_dir_fd=directory,
                    follow_symlinks=False,
                )
    return {"file": str(root / filename)}


async def nightly(file):
    private = cloud.key()
    if (
        private
        and schedule_path(private).is_file()
        and (await cloud.request(private, "status")).get("backups") is True
    ):
        await upload(private, schedule_path(private).read_text(), Path(file))


async def recover_offline():
    """Fetch a dump from a replacement host without starting the API or local database."""
    from datetime import UTC, datetime
    from getpass import getpass

    private = cloud.key()
    if not private:
        raise SystemExit("Missing Link installation identity")
    items = (await cloud.request(private, "backup-list"))["items"]
    if not items:
        raise SystemExit("No completed dumps")
    for number, item in enumerate(items, 1):
        print(  # noqa: T201
            number, datetime.fromtimestamp(item["created"], UTC), item["size"], "bytes"
        )
    choice = await asyncio.to_thread(input, "Choose a dump number (Enter to cancel) ")
    if choice not in {str(i) for i in range(1, len(items) + 1)}:
        return

    uid = str(UUID(items[int(choice) - 1]["id"]))
    recovery_key = await asyncio.to_thread(getpass, "Recovery key: ")
    result = await recover(private, recovery_key.strip(), uid)
    print("Recovered", result["file"])  # noqa: T201


if __name__ == "__main__":
    asyncio.run(recover_offline())
