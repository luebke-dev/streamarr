#!/usr/bin/env bash
# Use the existing offline init service and its mounted state. Copy live SQLite
# queues via the backup API so committed WAL pages travel with each database.
snapshot_private_state() {
    docker compose run --rm -T --no-deps --entrypoint /app/.venv/bin/python init - /state <<'STREAMARR_PY'
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tarfile
import tempfile
import time

root = Path(sys.argv[1])

def checked(name):
    path = root / name
    if path.resolve() != path:
        raise SystemExit(f"Unexpected link in private state at {name}")
    return path

def regular(info):
    if not (info.isdir() or info.isfile()):
        raise SystemExit("Unexpected file type in private state")
    return info

def queue_copy(source, destination):
    deadline = time.monotonic() + 120
    def progress(status, copied, total):
        if time.monotonic() > deadline:
            raise SystemExit(f"Timed out backing up {source.name}")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader:
        with closing(sqlite3.connect(destination)) as writer:
            reader.backup(writer, pages=512, progress=progress)
            if writer.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise SystemExit(f"Invalid SQLite snapshot for {source.name}")

for key in ("SECRET_KEY", "POSTGRES_PASSWORD"):
    path = checked("secrets/app/" + key)
    if not path.is_file() or not path.stat().st_size:
        raise SystemExit(f"Missing required installation key {key}")

with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
    archive.add(checked("secrets"), "secrets", filter=regular)
    for name in ("usenet/provider/provider.json", "coordinator/state/runner-settings.json",
                 "lightrays/state/runner-settings.json"):
        path = checked(name)
        if path.exists():
            if not path.is_file():
                raise SystemExit(f"Invalid settings file {name}")
            archive.add(path, name)
    for name in ("usenet/data/usenet.db", "torrent/data/torrent-downloader.db", "ytdlp/data/ytdlp.db"):
        source = checked(name)
        if not source.exists():
            continue
        if not source.is_file() or not source.stat().st_size:
            raise SystemExit(f"Invalid queue file {name}")
        with tempfile.TemporaryDirectory() as work:
            copy = Path(work) / source.name
            queue_copy(source, copy)
            info = archive.gettarinfo(str(copy), name)
            info.uid, info.gid = source.stat().st_uid, source.stat().st_gid
            info.uname = info.gname = ""
            info.mode = 0o600
            with copy.open("rb") as stream:
                archive.addfile(info, stream)
STREAMARR_PY
}
