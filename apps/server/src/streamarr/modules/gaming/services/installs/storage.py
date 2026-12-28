"""Confine game packages, setup output and published trees to separate roots.

Only names from the original download receipt are accepted in a shared inbox.
The manager is the only writer to published versions. An installer may write
only into the empty output directory of one attempt, never an active version.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from io import BufferedReader
from pathlib import Path
from uuid import UUID

from streamarr.infrastructure.storage.download_paths import (
    is_download_root,
    is_within_allowed_roots,
)

ROOT = Path("/game-installations")
MAX_FILES = 100_000
MAX_BYTES = 1024**4
MAX_MANIFEST = 32 * 1024**2
RESERVE = 4 * 1024**3
_CHUNK = 2 * 1024**2
_DIR = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
_PART = re.compile(r"^(.*?(?:part|[-.]))(\d{1,4})(\.(?:rar|bin|cab)|$)", re.I)
_OPTION = re.compile(
    r"(?:^|[_. -])(?:optional|selective|language|voicepack|extras?)[_. -]", re.I
)
_ARCHIVE = re.compile(r"\.(?:iso|rar|zip|7z(?:\.\d+)?|r\d\d)$", re.I)


class InstallError(ValueError):
    """Stable public code. Never return exception text, paths or model responses."""


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


def relative(name: str) -> str:
    parts = name.split("/")
    if (
        len(parts) > 40
        or len(name.encode()) > 2048
        or re.search(r"[\x00-\x1f\x7f\\:\u202a-\u202e\u2066-\u2069]", name)
        or any(p in {"", ".", ".."} or len(p.encode()) > 255 for p in parts)
    ):
        raise InstallError("unsafe_name")
    return name


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    # Check every component at open time, including the root of a package
    # whose parent may be writable by the downloader.
    if not path.is_absolute() or ".." in path.parts:
        raise InstallError("unsafe_path")
    fd = os.open("/", _DIR)
    try:
        for part in path.parts[1:]:
            child = os.open(part, _DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _source(root: Path, name: str) -> Iterator[tuple[BufferedReader, os.stat_result]]:
    path = root / relative(name)
    with _directory(path.parent) as parent:
        # Never open devices, sockets or FIFOs as ordinary files.
        info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise InstallError("unsafe_package")
        fd = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
        )
        with open(fd, "rb") as stream:
            actual = os.fstat(fd)
            if info != actual or actual.st_nlink != 1:
                raise InstallError("changed_package")
            yield stream, actual


def _walk(root: Path) -> Iterator[tuple[str, os.DirEntry[str]]]:
    inspected = 0

    def walk(fd: int, prefix: str) -> Iterator[tuple[str, os.DirEntry[str]]]:
        nonlocal inspected
        with os.scandir(fd) as entries:
            for entry in entries:
                inspected += 1
                if inspected > MAX_FILES:
                    raise InstallError("package_too_large")
                name = relative(prefix + entry.name)
                if entry.is_dir(follow_symlinks=False):
                    child = os.open(entry.name, _DIR, dir_fd=fd)
                    try:
                        yield from walk(child, name + "/")
                    finally:
                        os.close(child)
                elif entry.is_file(follow_symlinks=False):
                    yield name, entry
                else:
                    raise InstallError("unsafe_package")

    with _directory(root) as directory:
        yield from walk(directory, "")


def _kind(name: str, prefix: bytes) -> str:
    if name.lower().endswith(".exe") and prefix.startswith(b"MZ"):
        return "windows"
    if prefix.startswith(b"\x7fELF"):
        return "linux"
    if _ARCHIVE.search(name):
        return "archive"
    return "data"


def _entries(root: Path, names: list[str] | None) -> list[dict]:
    seen: set[str] = set()
    rows: list[dict] = []
    total = length = 0
    for name in names if names is not None else (key for key, _ in _walk(root)):
        if not isinstance(name, str) or name.casefold() in seen:
            raise InstallError("ambiguous_package")
        seen.add(name.casefold())
        length += len(name.encode()) + 128
        if len(seen) > MAX_FILES or length > MAX_MANIFEST:
            raise InstallError("package_too_large")
        entry = {"path": relative(name), "optional": bool(_OPTION.search(name))}
        try:
            with _source(root, name) as (stream, info):
                total += info.st_size
                if total > MAX_BYTES:
                    raise InstallError("package_too_large")
                entry.update(
                    size=info.st_size,
                    modified=info.st_mtime_ns,
                    kind=_kind(name, stream.read(4)),
                )
        except FileNotFoundError:
            entry.update(size=0, kind="missing")
        rows.append(entry)
    if not rows:
        raise InstallError("empty_package")
    return sorted(rows, key=lambda row: row["path"])


def inspect_package(
    path: Path, names: list[str] | None, *, library: Path | None = None
) -> tuple[str, dict]:
    """Take a bounded receipt. Directory fallback requires a dedicated folder."""
    if library is None:
        if not is_within_allowed_roots(str(path)) or (
            is_download_root(path) and not names
        ):
            raise InstallError("unscoped_package")
    elif not path.is_relative_to(library) or path == library:
        raise InstallError("unsafe_path")
    if path.is_file():
        if names and names != [path.name]:
            raise InstallError("invalid_receipt")
        names = [path.name]
        path = path.parent
    rows = _entries(path, names)
    return str(path), {
        "files": rows,
        "exact": bool(names),
        "library": library is not None,
    }


def checked_files(
    manifest: dict, components: list[str], required: list[str]
) -> list[dict]:
    """Known gaps and all declared volumes are mandatory. Never guess a missing last part."""
    packages = manifest["files"]
    options = {r["path"] for r in packages if r["optional"]}
    if not set(components) <= options:
        raise InstallError("unknown_component")
    wanted = set(required) | set(components)
    selected = [r for r in packages if not r["optional"] or r["path"] in wanted]
    present = {r["path"] for r in selected if r["kind"] != "missing"}
    if not selected or not wanted <= present or len(present) != len(selected):
        raise InstallError("missing_volume")
    for name in present:
        if match := _PART.match(name):
            prefix, digits, suffix = match.groups()
            count = int(digits)
            if (
                count > 1
                and f"{prefix}{count - 1:0{len(digits)}}{suffix}" not in present
            ):
                # A year in a name is not a declaration of 2000 volumes.
                if (
                    f"{prefix}{1:0{len(digits)}}{suffix}" in present
                    or prefix.lower().endswith(("part", ".7z."))
                ):
                    raise InstallError("missing_volume")
    return selected


def free_bytes() -> int:
    if not ROOT.is_dir():
        return 0
    return max(0, shutil.disk_usage(ROOT).free - RESERVE)


def folder(attempt: UUID, *, setup: bool) -> Path:
    return ROOT / ("jobs" if setup else "versions") / str(UUID(str(attempt)))


def _new_folder(attempt: UUID, setup: bool) -> Path:
    return create_private(folder(attempt, setup=setup))


def create_private(target: Path) -> Path:
    if ROOT.resolve(strict=True) != ROOT or ROOT.stat().st_mode & 0o022:
        raise InstallError("unsafe_storage")
    target.parent.mkdir(mode=0o700, exist_ok=True)
    with _directory(target.parent):
        target.mkdir(mode=0o700)
    return target


def _hash_file(source: Path, row: dict, destination: Path | None) -> str:
    name = row["path"]
    result = hashlib.sha256()
    with _source(source, name) as (stream, info):
        if (row["size"], row["modified"]) != (info.st_size, info.st_mtime_ns):
            raise InstallError("changed_package")
        output = None
        if destination:
            target = destination / name
            for folder_name in Path(name).parts[:-1]:
                destination = destination / folder_name
                if not destination.exists():
                    destination.mkdir()
                    destination.chmod(0o755)
            output = target.open("xb")
        try:
            count = 0
            while chunk := stream.read(_CHUNK):
                count += len(chunk)
                if count > info.st_size:
                    raise InstallError("changed_package")
                result.update(chunk)
                if output:
                    output.write(chunk)
            if (
                count != row["size"]
                or os.fstat(stream.fileno()).st_mtime_ns != info.st_mtime_ns
            ):
                raise InstallError("changed_package")
            if output:
                output.flush()
                os.fchmod(output.fileno(), 0o555 if row["kind"] == "linux" else 0o444)
                os.fsync(output.fileno())
        finally:
            if output:
                output.close()
    return result.hexdigest()


def _seal(target: Path, rows: list[dict], expected: str | None = None) -> str:
    stamp = digest([[r["path"], r["size"], r["sha256"]] for r in rows])
    if expected and stamp != expected:
        raise InstallError("changed_package")
    with (target / "ready").open("x") as marker:
        marker.write(stamp)
        marker.flush()
        os.fsync(marker.fileno())
    return stamp


def expanded(attempt: UUID) -> Path:
    return ROOT / "packages" / str(UUID(str(attempt))) / "files"


def create_expanded(attempt: UUID) -> Path:
    target = expanded(attempt)
    private = create_private(target.parent)
    try:
        (private / "owner").write_text(str(attempt), encoding="ascii")
        target.mkdir(mode=0o700)
    except OSError:
        _remove(private)
        raise
    return target


def receipt(job) -> dict:
    return getattr(job, "evidence", {}).get("unpacked", job.manifest)


def origin(job, library: Path) -> Path:
    source = Path(job.source_path)
    if job.manifest.get("library"):
        if not source.is_relative_to(library):
            raise InstallError("unsafe_path")
    elif not is_within_allowed_roots(str(source)):
        raise InstallError("unsafe_path")
    return source


def stage(job, *, library: Path) -> dict:
    plan = job.plan
    setup = plan["method"] == "installer"
    manifest = receipt(job)
    source = expanded(job.attempt) if "archive" in manifest else origin(job, library)
    rows = checked_files(manifest, job.components, plan["required"])
    total = sum(row["size"] for row in rows)
    if total + (plan["working_bytes"] if setup else 0) > free_bytes():
        raise InstallError("space")
    target = _new_folder(job.attempt, setup)
    files = target / "files"
    files.mkdir()
    files.chmod(0o755)
    (target / "control").mkdir()
    (target / "control").chmod(0o755)
    if setup:
        files.chmod(0o2777)  # Only this leaf is bound, the parent is mode 0700.
        (target / "reports").mkdir(mode=0o777)
        (target / "reports").chmod(0o777)
        dest = target / "input"
        dest.mkdir()
        dest.chmod(0o755)
    else:
        dest = files
    verified = [dict(row, sha256=_hash_file(source, row, dest)) for row in rows]
    stamp = _seal(target, verified, plan.get("trusted_stamp"))
    return {"stamp": stamp, "files": verified, "bytes": total}


def executable(rows: list[dict], name: str, runner: str) -> dict:
    if runner == "proton" and not name.lower().endswith(".exe"):
        raise InstallError("invalid_executable")
    kind = "linux" if runner == "linux" else "windows"
    for row in rows:
        if row["path"] == relative(name) and row["kind"] == kind:
            return row
    raise InstallError("invalid_executable")


def freeze(job) -> dict:
    """Called only after the setup container is confirmed gone. Publish by atomic rename."""
    output = folder(job.attempt, setup=True) / "files"
    rows = _entries(output, None)
    if any(row["kind"] == "missing" for row in rows):
        raise InstallError("missing_volume")
    total = sum(row["size"] for row in rows)
    if total > job.plan["working_bytes"]:
        raise InstallError("space")
    if not any(row["kind"] in {"linux", "windows"} for row in rows):
        raise InstallError("invalid_executable")
    verified = [dict(row, sha256=_hash_file(output, row, None)) for row in rows]
    version = _new_folder(job.attempt, False)
    (version / "control").mkdir()
    (version / "control").chmod(0o755)
    output.chmod(0o755)
    output.rename(version / "files")
    stamp = _seal(version, verified)
    return {"stamp": stamp, "files": verified, "bytes": total}


def withdraw(attempt: UUID, *, setup: bool) -> bool:
    """Close the launch gate before asking the runtime about outstanding binds."""
    target = folder(attempt, setup=setup)
    if not target.exists():
        return False
    with _directory(target) as directory:
        try:
            os.unlink("ready", dir_fd=directory)
        except FileNotFoundError:
            pass
    return True


def remove_tree(attempt: UUID, *, setup: bool) -> None:
    """Only unreferenced manager-created trees may be removed by job cleanup."""
    _remove(folder(attempt, setup=setup))


def remove_expanded(attempt: UUID) -> None:
    parent = expanded(attempt).parent
    if not parent.exists():
        return
    with _source(parent, "owner") as (marker, _):
        if marker.read(37) != str(attempt).encode("ascii"):
            raise InstallError("unsafe_storage")
    _remove(parent)


def _remove(target: Path) -> None:
    if target.exists():
        with _directory(target):
            if not shutil.rmtree.avoids_symlink_attacks:
                raise InstallError("unsafe_storage")
            shutil.rmtree(target)


def file_digest(root: Path, name: str) -> str:
    with _source(root, name) as (stream, _):
        return hashlib.file_digest(stream, "sha256").hexdigest()


def setup_report(attempt: UUID) -> dict:
    """Never use a path, command or permission supplied by a runner report."""
    source = folder(attempt, setup=True) / "reports"
    try:
        with _source(source, "status.json") as (stream, info):
            if info.st_size > 1024:
                raise InstallError("invalid_report")
            data = json.loads(stream.read(1025))
    except FileNotFoundError:
        return {"state": "starting"}
    except (ValueError, TypeError, RecursionError) as exc:
        raise InstallError("invalid_report") from exc
    if (
        not isinstance(data, dict)
        or data.get("attempt") != str(attempt)
        or data.get("state")
        not in ("running", "dependency", "verifying", "finished", "failed")
        or not isinstance(data.get("last"), str)
        or not re.fullmatch(r"[a-f0-9]{64}|", data["last"])
        or (
            data["state"] == "finished"
            and (type(data.get("code")) is not int or data["code"] != 0)
        )
    ):
        raise InstallError("invalid_report")
    return {"state": data["state"], "last": data["last"]}


def same_control(attempt: UUID, policy: dict) -> bool:
    root = folder(attempt, setup=False) / "control"
    with _source(root, "policy.json") as (stream, info):
        return info.st_size <= 65536 and json.loads(stream.read(65537)) == policy


def progress(attempt: UUID) -> dict:
    """Sample growing output using directory metadata, without opening the files.

    _walk limits the number of entries. Reading only a fixed prefix can miss
    both ongoing work and a full disk when the installer moves on to later files.
    The immutable input and the final verification still use _source.
    """
    root = folder(attempt, setup=True) / "files"
    size = mtime = count = 0
    partial = False
    try:
        for _, entry in _walk(root):
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                partial = True
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise InstallError("unsafe_package")
            count += 1
            size += info.st_size
            mtime = max(mtime, info.st_mtime_ns)
    except FileNotFoundError:
        # A temporary directory was renamed while the installer was writing.
        partial = True
    return {"files": count, "bytes": size, "changed": mtime, "partial": partial}
