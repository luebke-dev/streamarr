"""Operator-managed save directories. Never accept paths from a game client."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time


def copy_tree(source, target, limit):
    """Use directory descriptors so a link in a Wine prefix cannot escape the tree."""
    hashes = {}
    remaining = limit
    entries = 0

    def fail(error):
        raise error

    for directory, folders, files, parent in os.fwalk(source, onerror=fail):
        relative = Path(directory).relative_to(source)
        entries += len(folders) + len(files)
        if entries > 20000 or len(relative.parts) > 40:
            raise ValueError("Too many save entries")
        for name in folders:
            if not stat.S_ISDIR(os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode):
                raise ValueError("Unexpected directory link")
            (target / relative / name).mkdir()
        for name in files:
            meta = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                raise ValueError("Expected an unlinked regular save file")
            digest = hashlib.sha256()
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(name, flags, dir_fd=parent), "rb") as src:
                if not os.path.samestat(meta, os.fstat(src.fileno())):
                    raise ValueError("Save replaced during backup")
                with (target / relative / name).open("xb") as out:
                    while data := src.read(1024 * 1024):
                        remaining -= len(data)
                        if remaining < 0:
                            raise ValueError("Save size limit exceeded")
                        digest.update(data)
                        out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                if os.fstat(src.fileno()).st_ctime_ns != meta.st_ctime_ns:
                    raise ValueError("Save changed during backup")
            hashes[str(relative / name)] = digest.hexdigest()
    if not hashes:
        raise ValueError("Empty save directory")
    return hashes


def versions(root):
    return sorted(p for p in root.iterdir() if re.fullmatch(r"[0-9]{19}", p.name))


def run(action, config, owner, app, version=None, destination=None):
    settings = json.loads(Path(config).read_text())
    profile = settings["profiles"].get(owner, {}).get(app)
    if not profile:
        if action == "backup":
            return
        raise ValueError("Unknown save profile")
    source = Path(profile["directory"])
    vault = Path(settings["vault"])
    if not source.is_absolute() or not vault.is_absolute():
        raise ValueError("Expected absolute save paths")
    if vault.resolve() != vault or source.resolve() != source:
        raise ValueError("Save paths must not follow symlinks")
    if source.is_relative_to(vault) or vault.is_relative_to(source):
        raise ValueError("Overlapping save paths")
    key = hashlib.sha256(json.dumps([owner, app]).encode()).hexdigest()
    root = vault / key
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    keep = int(profile.get("keep", 10))
    limit = int(profile.get("max_bytes", 1024**3))
    if keep < 1 or limit < 1:
        raise ValueError("Invalid save limits")
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        history = versions(root)
        if action == "list":
            return [p.name for p in history]
        if action == "restore":
            if version not in [p.name for p in history] or not destination:
                raise ValueError("Expected a known version and a new destination")
            output = Path(destination).absolute()
            if output.exists() or output.is_symlink() or output.resolve().is_relative_to(vault):
                raise ValueError("Choose an unused directory outside the backup vault")
            if output.resolve().is_relative_to(source):
                raise ValueError("Restore outside the live save directory")
            record = root / version
            with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
                stage = Path(tmp) / "restored"
                stage.mkdir()
                hashes = copy_tree(record / "files", stage, limit)
                if hashes != json.loads((record / "sha256.json").read_text()):
                    raise ValueError("Save checksum mismatch")
                stage.rename(output)
            return str(output)

        with tempfile.TemporaryDirectory(dir=root) as tmp:
            stage = Path(tmp) / "version"
            files = stage / "files"
            files.mkdir(parents=True)
            hashes = copy_tree(source, files, limit)
            if history and hashes == json.loads((history[-1] / "sha256.json").read_text()):
                return history[-1].name
            with (stage / "sha256.json").open("x") as manifest:
                json.dump(hashes, manifest, sort_keys=True)
                manifest.flush()
                os.fsync(manifest.fileno())
            version = str(max(time.time_ns(), int(history[-1].name) + 1 if history else 0))
            stage.rename(root / version)
        for old in versions(root)[:-keep]:
            shutil.rmtree(old)
        return version


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["backup", "list", "restore"])
    for field in ("config", "owner", "app"):
        parser.add_argument(field)
    parser.add_argument("version", nargs="?")
    parser.add_argument("destination", nargs="?")
    result = run(**vars(parser.parse_args()))
    if result is not None:
        print(json.dumps(result))
