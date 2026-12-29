"""Operator-side transactions for a Docker host's Battle.net Data directory.

The host owns the store and the active mount point never moves. No host paths,
update rights or publication decisions come from a game, an API call or a scan.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from streamarr.integrations.launchers import casc, private_data
from streamarr.integrations.launchers.install import SetupError

from . import storage
from .storage import InstallError

# Restrict publication to known CASC data. Never copy a launcher installation,
# .build.info, an account database, a Wine prefix or the contents of a player home.
_ARCHIVE = re.compile(r"data/data\.\d{3,5}", re.ASCII)
_INDEX = re.compile(r"data/[0-9a-f]{10}\.idx")
_CONTENT = re.compile(
    r"(?:[a-z][a-z0-9_]{0,30}/"
    r"(?:[a-f0-9]{10}\.idx|[a-f0-9]{16}\.lru|shmem|\.residency)"
    r"|ecache/data\.\d{3,5}|indices/[a-f0-9]{32}\.index"
    r"|config/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{32})",
    re.ASCII,
)
_RUNNER = 1000


def _sync(directory: Path) -> None:
    with storage._directory(directory) as fd:
        os.fsync(fd)


def _products(rows: list[dict]) -> set[str]:
    # Each variant has a marker, even when it shares all its archives.
    return {
        row["path"].split("/")[0] for row in rows if row["path"].endswith("/.residency")
    }


def _check_layout(directory: Path, rows: list[dict]) -> None:
    allowed = {"data", "ecache", "indices", "config"} | _products(rows)
    parents: set[Path] = set()
    for row in rows:
        name = row["path"]
        archive = _ARCHIVE.fullmatch(name)
        if row["kind"] != "data" or name.split("/")[0] not in allowed:
            raise InstallError("unexpected_casc_file")
        if not (archive or _CONTENT.fullmatch(name)):
            raise InstallError("unexpected_casc_file")
        if not row["size"] and (archive or name.endswith((".idx", ".index"))):
            raise InstallError("incomplete_casc")
        parents.update(Path(name).parents)
    # File manifests alone omit empty folders. Never publish an account
    # directory or an unexpected subtree left behind by a failed update.
    for folder, _, _ in os.walk(directory):
        if Path(folder).relative_to(directory) not in parents:
            raise InstallError("unexpected_casc_directory")


def _data(directory: Path) -> list[dict]:
    rows = storage._entries(directory, None)
    if not any(_ARCHIVE.fullmatch(r["path"]) for r in rows) or not any(
        _INDEX.fullmatch(r["path"]) for r in rows
    ):
        raise InstallError("incomplete_casc")
    _check_layout(directory, rows)
    return rows


def _stamp(directory: Path, rows: list[dict]) -> str:
    content = [
        (r["path"], r["size"], storage._hash_file(directory, r, None)) for r in rows
    ]
    if _data(directory) != rows:
        raise InstallError("changed_package")
    return storage.digest(content)


def _probe(root: Path) -> bool:
    # A probe involving real files tests the actual target filesystem.
    with (
        tempfile.TemporaryFile(dir=root) as source,
        tempfile.TemporaryFile(dir=root) as copy,
    ):
        source.write(b"\0" * 4096)
        source.flush()
        return private_data.try_reflink(source.fileno(), copy.fileno())


def estimate(root: Path, rows: list[dict], growth: int) -> dict:
    if growth < 0:
        raise InstallError("invalid_growth")
    usage = os.statvfs(root)
    block = usage.f_frsize
    size = sum((row["size"] + block - 1) // block * block for row in rows)
    clone = _probe(root)
    # Reserve separately for blocks that the updater may rewrite after cloning.
    required = (0 if clone else size) + growth + block * len(rows)
    return {
        "reflink": clone,
        "data_bytes": size,
        "required_bytes": required + casc.RESERVE,
        "available_bytes": usage.f_bavail * block,
    }


def _give_to_runner(folder: Path) -> None:
    # This tree was created here, under an operator-only temporary directory.
    for path in [*folder.rglob("*"), folder]:
        path.chmod(0o700 if path.is_dir() else 0o600)
        os.chown(path, _RUNNER, _RUNNER, follow_symlinks=False)


def prepare(root: Path, growth: int, *, allow_copy: bool) -> dict:
    live = root / "live/Data"
    stage = root / "update/Data"
    if os.path.lexists(stage):
        raise InstallError("update_already_prepared")
    rows = _data(live)
    plan = estimate(root, rows, growth)
    if not plan["reflink"] and not allow_copy:
        raise InstallError("full_copy_requires_confirmation")
    casc.check_space(root, plan["required_bytes"] - casc.RESERVE)
    with tempfile.TemporaryDirectory(dir=root, prefix=".prepare-") as work:
        candidate = Path(work) / "Data"
        candidate.mkdir()
        for row in rows:
            name = row["path"]
            target = candidate / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with (
                storage._source(live, name) as (source, info),
                target.open("xb") as writer,
            ):
                if (info.st_size, info.st_mtime_ns) != (row["size"], row["modified"]):
                    raise InstallError("changed_package")
                if plan["reflink"]:
                    if not private_data.try_reflink(source.fileno(), writer.fileno()):
                        raise InstallError("clone_failed")
                else:
                    shutil.copyfileobj(source, writer, length=2**20)
                writer.flush()
                if os.fstat(writer.fileno()).st_size != info.st_size:
                    raise InstallError("changed_package")
                os.fsync(writer.fileno())
        if _data(live) != rows:
            raise InstallError("changed_package")
        casc.check_space(root, growth)
        _give_to_runner(candidate)
        candidate.rename(stage)
        _sync(stage.parent)
    return plan


def _exchange(left: Path, right: Path) -> None:
    # Linux RENAME_EXCHANGE. Never replace this with two separate renames:
    # there must be a complete Data directory even across a power loss.
    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if rename is None:
        raise InstallError("atomic_exchange_unavailable")
    with storage._directory(left.parent) as a, storage._directory(right.parent) as b:
        if rename(a, os.fsencode(left.name), b, os.fsencode(right.name), 2):
            raise OSError(ctypes.get_errno(), "Cannot exchange CASC versions")
        os.fsync(a)
        os.fsync(b)


def _review(live: Path, other: Path) -> dict:
    before, after = _data(live), _data(other)
    products = _products(before)
    if products != _products(after):
        raise InstallError("changed_casc_products")
    versions = {"before": _stamp(live, before), "after": _stamp(other, after)}
    if versions["before"] == versions["after"]:
        raise InstallError("no_change")
    return {
        **versions,
        "products": sorted(products),
        "review": storage.digest(versions),
    }


def set_aside(root: Path) -> dict:
    """Make an interrupted or rejected update inaccessible to the next runner."""
    stage = root / "update/Data"
    if not stage.is_dir() or stage.is_symlink():
        raise InstallError("stage_required")
    # Keep even an invalid layout intact for inspection. No traversal or deletion.
    slot = Path(tempfile.mkdtemp(prefix="rejected-", dir=root / "versions"))
    stage.rename(slot / "Data")
    _sync(stage.parent)
    _sync(slot)
    _sync(slot.parent)
    return {"retained": slot.name}


def _version(root: Path, review: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{64}", review):
        raise InstallError("invalid_review")
    slot = root / "versions" / review
    if os.path.lexists(slot):
        _operator_directory(slot, root.stat().st_dev)
    return slot


def _seal(tree: Path) -> None:
    # This tree has left the update mount. Check every object again before
    # changing any permissions, including directories without files.
    for folder, dirs, names, fd in os.fwalk(tree, topdown=False, follow_symlinks=False):
        for name in dirs:
            if not stat.S_ISDIR(
                os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
            ):
                raise InstallError("unsafe_package")
        for name in names:
            with storage._source(Path(folder), name) as (source, _):
                os.fchown(source.fileno(), os.geteuid(), os.getegid())
                os.fchmod(source.fileno(), 0o444)
                os.fsync(source.fileno())
        os.fchown(fd, os.geteuid(), os.getegid())
        # Exchanging two directories across parents also moves their '..'
        # entries. Keep that right for the operator alone on the top level.
        os.fchmod(fd, 0o755 if Path(folder) == tree else 0o555)
        os.fsync(fd)


def publish(root: Path, review: str, *, tested: bool) -> dict:
    if not tested:
        raise InstallError("test_required")
    live, stage = root / "live/Data", root / "update/Data"
    slot = _version(root, review)
    pending = slot / "Data"
    if os.path.lexists(pending):
        if os.path.lexists(stage):
            raise InstallError("version_slot_occupied")
    else:
        # Detach the stage from the updater before inspecting untrusted files.
        # A failed check can be revised without touching the live installation.
        if _review(live, stage)["review"] != review:
            raise InstallError("changed_package")
        slot.mkdir(mode=0o700, exist_ok=True)
        stage.rename(pending)
        _sync(stage.parent)
        _sync(slot)
        _sync(slot.parent)
    # A previous invocation may have been interrupted after the rename.
    result = _review(live, pending)
    if result["review"] != review:
        raise InstallError("changed_package")
    _seal(pending)
    _exchange(live, pending)
    return result


def rollback(root: Path, review: str) -> dict:
    live = root / "live/Data"
    saved = _version(root, review) / "Data"
    result = _review(saved, live)
    if result["review"] != review:
        raise InstallError("changed_package")
    if os.path.lexists(root / "update/Data"):
        raise InstallError("update_already_prepared")
    _exchange(live, saved)
    return result


def _operator_directory(folder: Path, device: int) -> None:
    info = folder.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o022
        or info.st_dev != device
    ):
        raise InstallError("unsafe_storage")


@contextmanager
def _locked(root: Path) -> Iterator[None]:
    # The operator prepares a dedicated root, not a game path from the API.
    if (
        not root.is_absolute()
        or len(root.parts) < 3
        or root.resolve(strict=True) != root
    ):
        raise InstallError("unsafe_storage")
    device = root.stat().st_dev
    for name in (".", "live", "live/Data", "update", "versions"):
        _operator_directory(root / name, device)
    with (
        casc.lease(root / "live", writing=True),
        casc.lease(root / "live/Data", writing=True),
    ):
        if set((root / "live").iterdir()) != {root / "live/Data"} or any(
            x.name != "Data" for x in (root / "update").iterdir()
        ):
            raise InstallError("dedicated_store_required")
        stage = root / "update/Data"
        if os.path.lexists(stage):
            mode = stage.lstat()
            if not stat.S_ISDIR(mode.st_mode) or mode.st_dev != device:
                raise InstallError("unsafe_storage")
        yield


def _parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("store", type=Path)
    actions = cli.add_subparsers(dest="action", required=True)
    for action in ("plan", "prepare"):
        staging = actions.add_parser(action)
        staging.add_argument(
            "--growth-gib",
            type=int,
            required=True,
            help="Space for downloaded and rewritten blocks",
        )
        if action == "prepare":
            staging.add_argument(
                "--allow-copy",
                action="store_true",
                help="Allow a full private copy on filesystems without reflinks",
            )
    actions.add_parser("review")
    actions.add_parser(
        "set-aside", help="Retain an incomplete patch outside the update mount"
    )
    for action in ("publish", "rollback"):
        switch = actions.add_parser(action)
        switch.add_argument("review")
        if action == "publish":
            switch.add_argument(
                "--tested",
                action="store_true",
                required=True,
                help="Confirm successful repair and launch in the dedicated updater",
            )
    return cli


def main() -> None:
    cli = _parser()
    args = cli.parse_args()
    root = args.store
    if os.geteuid() != 0:
        cli.error("Run on the Docker host as the storage administrator (root).")
    try:
        with _locked(root):
            match args.action:
                case "plan":
                    result = estimate(
                        root, _data(root / "live/Data"), args.growth_gib * 1024**3
                    )
                case "prepare":
                    result = prepare(
                        root, args.growth_gib * 1024**3, allow_copy=args.allow_copy
                    )
                case "review":
                    result = _review(root / "live/Data", root / "update/Data")
                case "set-aside":
                    result = set_aside(root)
                case "publish":
                    result = publish(root, args.review, tested=args.tested)
                case "rollback":
                    result = rollback(root, args.review)
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
    except (OSError, SetupError, InstallError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
