"""Unpack one explicitly selected PC package, without mounting disc images.

The reader sees stable read descriptors only. Treat its output as untrusted
even if the parser was successful. Never extract into the download, a
published version, a player profile or a directory exposed to a runner.
"""

from __future__ import annotations

import json
import ntpath
import os
import re
import select
import subprocess
import sys
import time
from contextlib import ExitStack
from io import BufferedReader, RawIOBase
from pathlib import Path
from threading import Event

from . import storage
from .storage import InstallError

_MAX_PARTS = 256
_FORMATS = {".7z": "7zip", ".zip": "zip_seekable", ".iso": "iso9660", ".rar": "rar"}
_MAX_RATIO = 200
_READ_TIMEOUT = 3600


def choices(rows: list[dict]) -> list[str]:
    return [
        row["path"]
        for row in rows
        if row["kind"] == "archive"
        and (
            row["path"].lower().endswith((".7z.001", *tuple(_FORMATS)))
            and not re.search(r"\.part\d+\.rar$", row["path"], re.I)
        )
    ]


def volumes(manifest: dict, name: str) -> list[dict]:
    files = manifest["files"]
    if name not in choices(files):
        raise InstallError("unsupported_archive")
    if not name.lower().endswith(".7z.001"):
        return [r for r in files if r["path"] == name]
    part = re.compile(re.escape(name[:-3]) + r"\d{3}$")
    rows = sorted(
        (r for r in files if part.fullmatch(r["path"])), key=lambda r: r["path"]
    )
    if len(rows) > _MAX_PARTS:
        raise InstallError("package_too_large")
    for idx, row in enumerate(rows, 1):
        if (
            row["path"] != f"{name[:-3]}{idx:03d}"
            or row["kind"] != "archive"
            or not row["size"]
        ):
            raise InstallError("missing_volume")
    return rows


def _reader(stack: ExitStack, source: Path, rows: list[dict]):
    opened = []
    for row in rows:
        stream, info = stack.enter_context(storage._source(source, row["path"]))
        if (info.st_size, info.st_mtime_ns) != (row["size"], row["modified"]):
            raise InstallError("changed_package")
        opened.append((stream, info))
    name = rows[0]["path"].lower()
    mode = "7zip" if name.endswith(".7z.001") else _FORMATS[Path(name).suffix]
    if (
        mode == "rar"
        and os.pread(opened[0][0].fileno(), 8, 0) == b"Rar!\x1a\x07\x01\x00"
    ):
        mode = "rar5"
    fds = [stream.fileno() for stream, _ in opened]
    reader = subprocess.Popen(
        [
            sys.executable,
            "-IB",
            str(Path(__file__).with_name("_archive_stream.py")),
            mode,
            *map(str, fds),
        ],
        pass_fds=fds,
        bufsize=0,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd="/",
        env={"LANG": "C.UTF-8", "LIBARCHIVE": "libarchive.so.13"},
    )
    stack.enter_context(reader)
    stack.callback(_stop, reader)
    return reader, opened


def _stop(reader):
    if reader.poll() is None:
        reader.kill()


def _decode(line: bytes) -> tuple[str, int, bool]:
    try:
        if len(line) > 16_384 or not line.endswith(b"\n"):
            raise ValueError
        name, size, directory = json.loads(line)
        if (
            not isinstance(name, str)
            or type(size) is not int
            or type(directory) is not bool
        ):
            raise ValueError
        if size < 0 or (directory and size):
            raise ValueError
        if directory:
            name = name.removesuffix("/")
        name.encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise InstallError("invalid_archive") from exc
    return storage.relative(name), size, directory


def _reserve(path: str, directory: bool, paths: dict) -> None:
    # Block Windows path aliases and file/directory conflicts as well as
    # duplicates. An archive can explicitly list a parent after a child.
    prefix = ""
    for segment in path.split("/"):
        if ntpath.isreserved(segment):
            raise InstallError("unsafe_name")
        prefix = prefix + "/" + segment if prefix else segment
        branch = prefix != path or directory
        key = prefix.casefold()
        state = paths.get(key)
        if state and (state[:2] != (prefix, branch) or (prefix == path and state[2])):
            raise InstallError("ambiguous_package")
        paths[key] = (prefix, branch, prefix == path or bool(state and state[2]))
        if len(paths) > storage.MAX_FILES:
            raise InstallError("package_too_large")


def _save(stream, target: Path, size: int, stopped: Event):
    if stopped.is_set():
        raise InstallError("work_interrupted")
    if size > storage.free_bytes():
        raise InstallError("space")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as out:
        while size:
            if stopped.is_set():
                raise InstallError("work_interrupted")
            block = stream.read(min(storage._CHUNK, size))
            if not block:
                raise InstallError("invalid_archive")
            if len(block) > storage.free_bytes():
                raise InstallError("space")
            out.write(block)
            size -= len(block)
        out.flush()
        os.fchmod(out.fileno(), 0o400)


class _Pipe(RawIOBase):
    """Bound even a single blocked read, including the first archive header."""

    def __init__(self, stream, stopped: Event):
        self.fd = stream.fileno()
        self.stopped = stopped
        self.until = time.monotonic() + _READ_TIMEOUT
        self.poller = select.poll()
        self.poller.register(self.fd, select.POLLIN)

    def readable(self):
        return True

    def readinto(self, buffer):
        while not self.stopped.is_set() and time.monotonic() < self.until:
            if self.poller.poll(300):
                return os.readv(self.fd, [buffer])
        raise InstallError("work_interrupted")


def _receive(stream, target: Path, limit: int, stopped: Event):
    paths: dict[str, tuple[str, bool, bool]] = {}
    size = manifest = 0
    for _ in range(storage.MAX_FILES + 1):
        if stopped.is_set():
            raise InstallError("work_interrupted")
        line = stream.readline(16385)
        if not line:
            return
        name, count, directory = _decode(line)
        size += count
        manifest += len(line) + 128
        if size > limit or manifest > storage.MAX_MANIFEST:
            raise InstallError("package_too_large")
        _reserve(name, directory, paths)
        if not directory:
            _save(stream, target / name, count, stopped)
    raise InstallError("package_too_large")


def unpack(job, library: Path, stopped: Event) -> dict:
    name = job.plan["archive"]
    rows = volumes(job.manifest, name)
    source = storage.origin(job, library)
    target = storage.create_expanded(job.attempt)
    try:
        return _unpack(source, target, name, rows, stopped)
    except Exception:
        storage.remove_expanded(job.attempt)
        raise


def _unpack(
    source: Path, target: Path, name: str, rows: list[dict], stopped: Event
) -> dict:
    limit = min(storage.MAX_BYTES, sum(r["size"] for r in rows) * _MAX_RATIO)
    try:
        with ExitStack() as stack:
            reader, opened = _reader(stack, source, rows)
            with BufferedReader(_Pipe(reader.stdout, stopped), 256 * 1024) as stream:
                _receive(stream, target, limit, stopped)
            if reader.wait(timeout=5) != 0:
                raise InstallError("invalid_archive")
            for stream, before in opened:
                after = os.fstat(stream.fileno())
                if (before.st_size, before.st_mtime_ns, before.st_ctime_ns, 1) != (
                    after.st_size,
                    after.st_mtime_ns,
                    after.st_ctime_ns,
                    after.st_nlink,
                ):
                    raise InstallError("changed_package")
        files = storage._entries(target, None)
        if not any(row["kind"] in {"windows", "linux"} for row in files):
            raise InstallError("invalid_executable")
        return {"files": files, "archive": name, "parts": len(rows)}
    except subprocess.TimeoutExpired as exc:
        raise InstallError("invalid_archive") from exc
    except FileNotFoundError as exc:
        raise InstallError("missing_volume") from exc
