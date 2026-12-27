"""Bounded file operations relative to a single player home or trusted backup."""

import hashlib
import json
import os
import re
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path

MAX_BYTES = 1024**3
MAX_FILES = 4000

# A vendor's "save" folder can include adjacent launcher or account data.
# Reject credentials, executables, registry and configuration files even
# inside otherwise valid manifest entries.
_PRIVATE = re.compile(
    r"password|passwd|secret|cookie|login|token|keyring|credentials?|session|"
    r"(^|[_. -])(auth|oauth|account|accounts|wallet|browser|ssfn|userdata\.db)([_. -]|$)|"
    r"(^\.)(aws|ssh|gnupg|steamid|mozilla|netrc|env)$|^ssfn\d+|"
    r"\.(?:exe|dll|so|bat|cmd|ps1|sh|msi|lnk|desktop|reg|pem|key|pfx|p12|ini|vdf|cfg|log)$",
    re.I,
)


class SaveError(Exception):
    """Stable public code. OS/CLI diagnostics stay off the wire."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def checked_name(path):
    path = Path(path)
    return (
        not path.is_absolute()
        and 1 < len(path.parts) <= 40
        and len(os.fsencode(path)) <= 2048
        and not any(
            part in (".", "..") or _PRIVATE.search(part)
            or any(ord(char) < 32 or char in "\\<>*?" for char in part)
            for part in path.parts
        )
    )


def plain_path(root, path):
    if not path.is_relative_to(root) or path.resolve() != path:
        raise SaveError("unsafe_path")


@contextmanager
def _parent(root, relative, *, create=False):
    """Never traverse a profile link, even if replaced after discovery."""
    if not checked_name(relative):
        raise SaveError("unsafe_path")
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    fd = os.open(root, flags)
    try:
        for directory in Path(relative).parts[:-1]:
            try:
                child = os.open(directory, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                parent = os.fstat(fd)
                os.mkdir(directory, 0o700, dir_fd=fd)
                child = os.open(directory, flags, dir_fd=fd)
                try:
                    os.fchown(child, parent.st_uid, parent.st_gid)
                except BaseException:
                    os.close(child)
                    raise
            os.close(fd)
            fd = child
        yield fd, Path(relative).name
    finally:
        os.close(fd)


def _regular(meta):
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
        raise SaveError("unsafe_path")


@contextmanager
def _file(root, relative):
    with _parent(root, relative) as (folder, name):
        before = os.stat(name, dir_fd=folder, follow_symlinks=False)
        _regular(before)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        with os.fdopen(fd, "rb") as src:
            if not os.path.samestat(before, os.fstat(fd)):
                raise SaveError("changed")
            yield src
            if os.fstat(fd).st_ctime_ns != before.st_ctime_ns:
                raise SaveError("changed")


def inspect_files(folder, paths):
    if len(paths) > MAX_FILES:
        raise SaveError("limit")
    records = {}
    remaining = MAX_BYTES
    for name in sorted(paths):
        with _file(folder, name) as src:
            size = os.fstat(src.fileno()).st_size
            remaining -= size
            if remaining < 0:
                raise SaveError("limit")
            digest = hashlib.file_digest(src, "sha256").hexdigest()
            records[name] = {"size": size, "sha256": digest}
    return records


def write_json(path, data):
    tmp = path.with_suffix("." + secrets.token_hex(12))
    try:
        with tmp.open("x") as out:
            json.dump(data, out, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(path)
        key = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(key)
        finally:
            os.close(key)
    finally:
        tmp.unlink(missing_ok=True)


def _copy_one(src_root, dest_root, relative, record):
    """An interrupted restore can never leave a partially written save."""
    with _parent(dest_root, relative, create=True) as (folder, name):
        try:
            owner = os.stat(name, dir_fd=folder, follow_symlinks=False)
            _regular(owner)
        except FileNotFoundError:
            owner = os.fstat(folder)
        tmp = ".restore-" + secrets.token_hex(12)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(tmp, flags, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, "wb") as out, _file(src_root, relative) as src:
                digest = hashlib.sha256()
                remaining = record["size"]
                while chunk := src.read(1024 * 1024):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise SaveError("corrupt")
                    digest.update(chunk)
                    out.write(chunk)
                if remaining or digest.hexdigest() != record["sha256"]:
                    raise SaveError("corrupt")
                os.fchown(fd, owner.st_uid, owner.st_gid)
                out.flush()
                os.fsync(fd)
            os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
            os.fsync(folder)
        except BaseException:
            try:
                os.unlink(tmp, dir_fd=folder)
            except FileNotFoundError:
                pass
            raise


def restore_files(source, home, before, previous, selected):
    written = []
    try:
        for name, record in selected.items():
            if record == previous.get(name):
                continue
            _copy_one(source, home, name, record)
            written.append(name)
    except Exception as exc:
        # Undo only files changed in this attempt. Leave the recovery snapshot
        # and all unrelated live files intact, even if the disk itself failed.
        for name in reversed(written):
            if name in previous:
                _copy_one(before, home, name, previous[name])
            else:
                with _parent(home, name) as (folder, filename):
                    os.unlink(filename, dir_fd=folder)
        raise SaveError("restore_failed") from exc
