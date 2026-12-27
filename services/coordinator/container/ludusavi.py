"""Offline Ludusavi discovery and exports for one private player home.

The manifest and program are pinned in the Coordinator image. Never read a
player's Ludusavi config, run a launcher, sync to a cloud, or use fuzzy matches.
"""

import glob
import json
import os
import re
import resource
import subprocess
import tempfile
from pathlib import Path

from save_files import MAX_BYTES, MAX_FILES, SaveError, checked_name, plain_path

BINARY = Path("/usr/local/bin/ludusavi")
MANIFEST = Path("/usr/local/share/ludusavi/manifest.yaml")
STEAM_ROOTS = (".local/share/Steam", ".steam/steam", ".steam/root", ".steam/Steam", "Steam")
_READ = "read-file,read-dir"
_WRITE = _READ + ",write-file,truncate,make-reg,make-dir,remove-dir,remove-file,refer"


def _limits():
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_BYTES, MAX_BYTES))
    resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024**2, 1536 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (35, 40))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def _command(work, home, *args):
    # Fail closed on hosts without Landlock. Only a disposable staging directory
    # is writable. Even a link in a game prefix cannot expose another profile.
    program = [
        "/usr/bin/setpriv", "--no-new-privs", "--landlock-access", "fs",
        "--landlock-rule", f"path-beneath:{_READ},execute:/usr",
        "--landlock-rule", f"path-beneath:read-file,execute:{BINARY}",
        "--landlock-rule", f"path-beneath:read-file:{MANIFEST}",
        "--landlock-rule", f"path-beneath:{_READ}:{home}",
        "--landlock-rule", f"path-beneath:{_WRITE}:{work}",
        str(BINARY), "--config", str(work), "--no-manifest-update",
        "--no-interactive", *args,
    ]
    env = {
        "HOME": str(home), "PATH": "/usr/bin", "LANG": "C.UTF-8",
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_CACHE_HOME": str(work / "cache"),
        "TMPDIR": str(work), "RAYON_NUM_THREADS": "2",
    }
    # This helper is single threaded. Don't echo names, paths or tool logs to
    # the network and cap JSON before parsing it.
    with tempfile.TemporaryFile(dir=work) as out:
        try:
            proc = subprocess.run(
                program, env=env, cwd=work, preexec_fn=_limits, stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, stdout=out, timeout=50, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SaveError("discovery_failed") from exc
        if out.tell() > 8 * 1024**2:
            raise SaveError("limit")
        out.seek(0)
        try:
            data = json.load(out)
        except (ValueError, UnicodeError) as exc:
            raise SaveError("discovery_failed") from exc
    if data.get("errors", {}).get("unknownGames"):
        raise SaveError("unsupported")
    if proc.returncode or data.get("errors"):
        raise SaveError("discovery_failed")
    return data["games"]


def _config(work, roots=()):
    config = {
        "roots": list(roots), "cloud": {"synchronize": False},
        "backup": {"filter": {"excludeStoreScreenshots": True}},
    }
    (work / "config.yaml").write_text(json.dumps(config))


def _folders(home, target):
    """Use only the selected store, without scanning other launchers' prefixes."""
    roots = []
    prefixes = []
    store = target.get("store") or ""
    if store in ("steam", ""):
        for folder in STEAM_ROOTS:
            path = (home / folder).resolve()
            if path.is_relative_to(home) and path != home and path.is_dir():
                roots.append({"path": str(path), "store": "steam"})
                break
    prefix = home / (".proton" if not store and target.get("ge_proton") else ".wine")
    if store != "steam" and (prefix / "drive_c").is_dir():
        plain_path(home, prefix / "drive_c")
        prefixes = ["--wine-prefix", str(prefix)]
    return roots, prefixes


def validate_storage(app, owner, target):
    """Fixed folders are valid only under a dedicated game UUID, never a shared home."""
    folders = target.get("folders", [])
    if not folders and not target.get("emulator"):
        return
    if (target.get("store") or len(folders) > 8 or
            not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", app.removeprefix(owner + "-"))):
        raise SaveError("unsafe_path")
    for folder in folders:
        path = Path(folder)
        if "{user_id}" in folder and (
            target.get("emulator") != "libretro" or len(path.parts) < 5
            or path.parts[0] != "system" or folder.count("{user_id}") != 1
            or path.parts[-3:] != ("home", "{user_id}", "savedata")
        ):
            raise SaveError("unsafe_path")
        if (len(folder) > 240 or len(path.parts) > 12 or path.as_posix() != folder
                or not checked_name(path / "slot")
                or not re.fullmatch(r"_?(?:save(?:d? ?games?|s|data)?|states?)", path.name, re.I)):
            raise SaveError("unsafe_path")


def _save_roots(home, folders):
    for directory in folders:
        path = Path(directory)
        if "{user_id}" not in path.parts:
            yield home / path, False
            continue
        # The console assigns local numeric profiles. Only enter their
        # savedata directories, never walk installed games or system software.
        users = home / path.parent.parent
        plain_path(home, users)
        if users.is_dir():
            for count, user in enumerate(users.iterdir(), 1):
                if count > MAX_FILES:
                    raise SaveError("limit")
                if re.fullmatch(r"[0-9]{1,10}", user.name):
                    yield user / "savedata", True


def _runner_files(home, target):
    """Use only the declared per-game folders and never follow links."""
    retro = target.get("emulator") == "libretro"
    scanned = 0
    for base, native in _save_roots(home, target["folders"]):
        plain_path(home, base)
        if not base.is_dir():
            continue
        for folder, directories, names in os.walk(base, followlinks=False):
            scanned += len(directories) + len(names)
            if scanned > 4 * MAX_FILES or len(Path(folder).relative_to(base).parts) > 28:
                raise SaveError("limit")
            for name in names:
                if retro and not native and not re.search(r"\.(?:srm|sav|rtc|state(?:\d+|\.auto)?)$", name, re.I):
                    continue
                if re.search(r"\.(?:rom|nro|iso|nsp|xci|elf|apk|vhd|qcow2|pup|n64|z64|chd|img|dmg|appimage|pkg|self|sprx|prx|rif)$", name, re.I):
                    continue
                yield Path(folder, name).relative_to(home)


def _paths(home, target, work):
    roots, wine = _folders(home, target)
    _config(work, roots)
    (work / "manifest.yaml").symlink_to(MANIFEST)
    steam_id = target.get("steam_id")
    if steam_id:
        lookup = ["--steam-id", str(steam_id)]
    else:
        lookup = ["--", target["title"]]
    games = _command(work, home, "find", "--api", *lookup)
    if len(games) != 1:
        raise SaveError("unsupported")
    name = next(iter(games))
    entries = _command(
        work, home, "backup", "--api", "--no-cloud-sync", "--preview",
        "--path", str(work / "preview"), *wine, "--", name,
    )
    for filename, details in entries.get(name, {}).get("files", {}).items():
        if "save" not in details.get("tags", ()) or details.get("ignored"):
            continue
        path = Path(filename)
        if path.is_relative_to(home):
            yield path.relative_to(home)


def _collect(home, candidates):
    paths = set()
    for relative in candidates:
        if checked_name(relative):
            plain_path(home, home / relative)
            paths.add(str(relative))
        if len(paths) > MAX_FILES:
            raise SaveError("limit")
    return sorted(paths)


def discover(home, target, vault):
    if not home.is_dir():
        raise SaveError("not_played")
    # An emulated game can share a title with an unrelated PC port. The
    # per-game runner declaration is its Ludusavi manifest in that case.
    if not target.get("emulator"):
        with tempfile.TemporaryDirectory(dir=vault) as work:
            try:
                paths = _collect(home, _paths(home, target, Path(work)))
            except SaveError as exc:
                if exc.code != "unsupported" or not target.get("folders"):
                    raise
            else:
                if paths or not target.get("folders"):
                    return paths, "catalog"
    if not target.get("folders"):
        raise SaveError("unsupported")
    return _collect(home, _runner_files(home, target)), "runner"


def export(home, paths, work):
    """Ludusavi performs the copy with an exact one-use save-only manifest.

    The default Steam cloud and registry rules must never add other files.
    Keep portable relative paths instead of persisting an absolute host path.
    """
    _config(work)
    selected = {
        "<home>/" + glob.escape(path): {"tags": ["save"]} for path in paths
    }
    (work / "manifest.yaml").write_text(json.dumps({"Streamarr": {"files": selected}}))
    destination = work / "export"
    result = _command(
        work, home, "backup", "--api", "--no-cloud-sync", "--force",
        "--format", "simple", "--path", str(destination), "--", "Streamarr",
    )
    actual = result.get("Streamarr", {}).get("files", {})
    if set(actual) != {str(home / path) for path in paths}:
        raise SaveError("changed")
    folder = destination / "Streamarr" / "drive-0" / home.relative_to("/")
    if not folder.is_dir():
        raise SaveError("discovery_failed")
    return folder
