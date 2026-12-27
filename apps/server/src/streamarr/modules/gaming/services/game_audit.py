"""Read-only game checks requested by an administrator, outside dashboard polling."""

import asyncio
import hashlib
import json
import os
import stat
import time
from collections import Counter, defaultdict
from pathlib import Path

from sqlalchemy import select

from streamarr.integrations.steam.library import _parse_appmanifest
from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.gaming.services import container_profiles as profiles
from streamarr.modules.gaming.services.game_platforms import (
    PC_SUPPORT_FILE,
    STANDALONE_PROFILES,
    SYSTEM_FILES,
    bios_dir_for,
    is_non_game_path,
    platform_from_path,
    platform_label,
    profile_for_platform,
    requires_bios,
    retro_core_for,
)
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.storage.services.storage_cleanup import _confirmed_missing

# Never walk arbitrary paths supplied by a client or a game profile.
_PC_DIRS = {"pc", "steam", "steamlibrary", "steamapps", "lutris"}
_MAX_HASH_BYTES = 512 * 1024**2


def _pc_group(parts):
    names = [name.lower() for name in parts]
    if "steamapps" in names:
        i = names.index("steamapps")
        if names[i + 1 : i + 2] == ["common"] and len(parts) > i + 2:
            return ("Steam", parts[i + 2])
        return ("Steam", None)
    if "lutris" in names:
        i = names.index("lutris")
        return ("Lutris", parts[i + 1] if len(parts) > i + 1 else None)
    return ("PC", parts[1] if len(parts) > 1 else None)


def _game_binary(name, size):
    name = name.lower()
    return (
        size > 0
        and name.endswith(".exe")
        and not name.startswith(("unins", "setup", "install", "redist"))
    )


def _manifest(path, size):
    if (
        path.parent.name.lower() == "steamapps"
        and path.match("appmanifest_*.acf")
        and size <= 1024**2
    ):
        return _parse_appmanifest(path)
    return None


def _pc_storage(root, deadline):
    """Measure files once, including shared installations and Steam staging data."""
    sizes = Counter()
    seen = set()
    manifests = set()
    executables = set()
    incomplete = False

    def error(_):
        nonlocal incomplete
        incomplete = True

    for directory, dirs, names in os.walk(root, onerror=error):
        if time.monotonic() > deadline:
            incomplete = True
            break
        base = Path(directory)
        if base == root:
            dirs[:] = [d for d in dirs if d.lower() in _PC_DIRS]
            continue
        parts = base.relative_to(root).parts
        group = _pc_group(parts)
        for name in names:
            if time.monotonic() > deadline:
                incomplete = True
                break
            path = base / name
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    continue
                identity = (info.st_dev, info.st_ino)
                if info.st_ino and identity in seen:
                    continue
                seen.add(identity)
                sizes[group] += info.st_size
                if _game_binary(name, info.st_size):
                    executables.add(group)
                if (manifest := _manifest(path, info.st_size)) and manifest[
                    "installed"
                ]:
                    manifests.add(manifest["app_id"])
            except OSError as exc:
                error(exc)
    return (
        [
            {
                "source": source,
                "folder": folder,
                "bytes": size,
                "executable": (source, folder) in executables,
            }
            for (source, folder), size in sizes.most_common()
        ],
        manifests,
        incomplete,
    )


def _rom_digest(path, size, deadline):
    # A library import can replace a file while this scan is running.
    digest = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            raise OSError("Changed during inspection")
        remaining = size
        while remaining:
            if time.monotonic() > deadline:
                raise TimeoutError
            chunk = stream.read(min(remaining, 1024**2))
            if not chunk:
                raise OSError("Short read")
            digest.update(chunk)
            remaining -= len(chunk)
        if info.st_mtime_ns != os.fstat(fd).st_mtime_ns:
            raise OSError("Changed during inspection")
    return digest.digest()


def _same_content(candidates, deadline, report):
    # Only compare same-size ROMs. Never identify a regional variant by size alone.
    budget = _MAX_HASH_BYTES
    skipped = 0
    for size, files in sorted(candidates.items()):
        if len(files) < 2:
            continue
        hashes = {}
        for path, game in files:
            if size > budget or time.monotonic() > deadline:
                skipped += 1
                continue
            budget -= size
            try:
                digest = _rom_digest(path, size, deadline)
            except OSError:
                skipped += 1
                continue
            if digest in hashes:
                report("identical", game, hashes[digest])
            else:
                hashes[digest] = game.title
    return skipped


def _runtime(row, path, runtimes, report):
    ref = row.profile
    if path and (
        is_non_game_path(str(path)) or PC_SUPPORT_FILE.search(path.as_posix().lower())
    ):
        report("support", row)
        return None
    if not ref and not path and row.status != AvailabilityStatus.AVAILABLE:
        return None  # Metadata-only wish list entry.
    if not ref:
        slug = platform_from_path(str(path)) if path else None
        ref = (
            profile_for_platform(slug)
            if slug and slug != "pc"
            else profiles.DEFAULT_PROFILE_NAME
        )
    profile = runtimes.get(ref)
    retro = (
        ref in STANDALONE_PROFILES
        or ref == "retro"
        or (profile is not None and profile.kind in {"libretro", "emulator"})
    )
    if not profile:
        report("profile", row)
    elif not profiles.effective_image(profile).strip():
        report("image", row)
    elif (
        not retro
        and not row.app_ref
        and any(
            profiles.APP_REF_PLACEHOLDER in str(v) for v in (profile.env or {}).values()
        )
    ):
        report("target", row)

    return (profile, retro)


# System ROMs listed by https://docs.libretro.com/library/opera/ .
# A font ROM or a README in the system folder is not a bootable BIOS.
_OPERA_BIOS = {
    "panafz1.bin": "f47264dd47fe30f73ab3c010015c155b",
    "panafz10.bin": "51f2f43ae2f3508a14d9f56597e2d3ce",
    "panafz10-norsa.bin": "1477bda80dc33731a65468c1f5bcbee9",
    "panafz10e-anvil.bin": "a48e6746bd7edec0f40cff078f0bb19f",
    "panafz10e-anvil-norsa.bin": "cf11bbb5a16d7af9875cca9de9a15e09",
    "panafz1j.bin": "a496cfdded3da562759be3561317b605",
    "panafz1j-norsa.bin": "f6c71de7470d16abe4f71b1444883dc8",
    "goldstar.bin": "8639fd5e549bd6238cfee79e3e749114",
    "sanyotry.bin": "35fa1a1ebaaeea286dc5cd15487c13ea",
    "3do_arcade_saot.bin": "8970fc987ab89a7f64da9f8a8c4333ff",
}


def _bios_file(slug, path):
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        return False
    if slug != "3do":
        return True
    if path.name not in _OPERA_BIOS or path.stat().st_size > 2 * 1024**2:
        return False
    digest = hashlib.md5(path.read_bytes(), usedforsecurity=False)
    return digest.hexdigest() == _OPERA_BIOS[path.name]


def _platform(row, path, retro, root, bios, report):
    # A missing or misconfigured runtime must not turn a console file into a PC game.
    slug = platform_from_path(str(path)) or ("unknown" if retro else "pc")
    if retro and not retro_core_for(slug) and slug not in STANDALONE_PROFILES:
        report("core", row)
    if requires_bios(slug) and slug not in bios:
        folder = root / profiles.GAMES_BIOS_SUBDIR / bios_dir_for(slug)
        try:
            bios[slug] = (
                folder.resolve().is_relative_to(root)
                and bool(profiles._bios_mount(slug))
                and (
                    not profiles.missing_system_files(slug, folder)
                    if slug in SYSTEM_FILES
                    else any(_bios_file(slug, f) for f in folder.iterdir())
                )
            )
        except (RuntimeError, OSError):
            bios[slug] = False
    if bios.get(slug) is False:
        report(
            "bios",
            row,
            "3DO · panafz1.bin / panafz10.bin"
            if slug == "3do"
            else platform_label(slug),
        )

    return slug


def _file_info(row, path, root, parents, report):
    if ".." in path.parts or not profiles._translate_library_path_to_host(str(path)):
        report("unverified", row)
        return None
    try:
        if path.parent not in parents:
            parents[path.parent] = path.parent.resolve(strict=True).is_relative_to(root)
        if not parents[path.parent]:
            report("unverified", row)
            return None
        info = path.lstat()
    except FileNotFoundError:
        missing = _confirmed_missing([(row.guid, str(path), row.device)])
        report("missing" if missing else "unverified", row)
        return None
    except (OSError, RuntimeError):
        report("unverified", row)
        return None
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
        report("unverified" if stat.S_ISLNK(info.st_mode) else "empty", row)
        return None
    return info


def _runner_storage(rows, storage):
    """Optional read-only summary from the host's existing installation sync.

    Paths never cross the boundary. A shared install is listed once with all
    of its game IDs. A null size means the folder is already in the library.
    """
    state = Path(os.environ.get("COORDINATOR_STATE_DIR", "/state/coordinator"))
    file = state / "game-installations.json"
    try:
        info = file.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_size > 4 * 1024**2
            or not 0 <= time.time() - info.st_mtime <= 1800
        ):
            return set()
        groups = json.loads(file.read_text())
    except (OSError, ValueError):
        return set()
    if not isinstance(groups, list):
        return set()
    titles = {
        str(r.guid): r.title
        for r in rows
        if r.profile and not r.file_path and r.status == AvailabilityStatus.AVAILABLE
    }
    verified = set()
    for group in groups:
        if not isinstance(group, dict) or group.get("source") not in (
            "Steam",
            "Lutris",
            "PC",
        ):
            continue
        ids = group.get("games")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            continue
        matched = titles.keys() & set(ids)
        if not matched or verified.intersection(matched):
            continue
        size = group.get("bytes")
        if size is not None:
            if type(size) is not int or size <= 0:
                continue
            storage.append(
                {
                    "source": group["source"],
                    "folder": " / ".join(sorted(titles[k] for k in matched)),
                    "bytes": size,
                    "executable": True,
                }
            )
        verified.update(matched)
    return verified


def _launcher(row, profile, retro, by_platform, folders, steam_ids, verified, report):
    if retro or not row.profile or row.status != AvailabilityStatus.AVAILABLE:
        report("orphan", row)
    elif profile:
        by_platform["pc"].add(row.guid)
        if (
            str(row.guid) not in verified
            and str(row.app_ref) not in steam_ids
            and ReleaseParser.normalize_title(row.title) not in folders
        ):
            report("external", row)


def _inspect(rows, runtimes, verify, budget=75):
    root = Path(profiles.GAMES_LIBRARY_CONTAINER).resolve()
    start = time.monotonic()
    deadline = start + budget
    # Reserve time for ROMs even if the PC tree is on a busy network mount.
    storage, steam_ids, incomplete = _pc_storage(root, start + budget * 0.6)
    folders = {
        ReleaseParser.normalize_title(group["folder"])
        for group in storage
        if group["folder"] and group["executable"]
    }
    verified = _runner_storage(rows, storage)
    storage.sort(key=lambda entry: -entry["bytes"])
    issues = Counter()
    examples = defaultdict(list)
    by_platform = defaultdict(set)
    sizes = Counter()
    bios = {}
    seen = {}
    candidates = defaultdict(list)
    parents = {}

    reported = set()

    def report(reason, item, related=None):
        # Configuration problems apply once per title, file findings once per path.
        key = (reason, item.guid)
        if reason in {"profile", "image", "target", "support", "bios", "core"}:
            if key in reported:
                return
            reported.add(key)
        issues[reason] += 1
        if len(examples[reason]) < 100:
            examples[reason].append(
                {"guid": str(item.guid), "title": item.title, "related": related}
            )

    for row in rows:
        if time.monotonic() > deadline:
            incomplete = True
            break
        path = Path(row.file_path) if row.file_path else None
        runtime = _runtime(row, path, runtimes, report)
        if runtime is None:
            continue
        profile, retro = runtime
        if not path:
            _launcher(
                row, profile, retro, by_platform, folders, steam_ids, verified, report
            )
            continue

        slug = _platform(row, path, retro, root, bios, report)
        info = _file_info(row, path, root, parents, report)
        if info is None:
            continue
        by_platform[slug].add(row.guid)
        identity = (info.st_dev, info.st_ino) if info.st_ino else path
        if identity in seen:
            report("duplicate", row, seen[identity])
            continue
        seen[identity] = row.title
        if slug != "pc":
            sizes[slug] += info.st_size
            if verify:
                candidates[info.st_size].append((path, row))
    if storage or "pc" in by_platform:
        sizes["pc"] = sum(group["bytes"] for group in storage)
        by_platform.setdefault("pc", set())
    skipped = _same_content(candidates, deadline, report) if verify else None
    return {
        "incomplete": incomplete,
        "unchecked_hashes": skipped,
        "platforms": [
            {
                "key": key,
                "label": platform_label(key),
                "count": len(ids),
                "bytes": sizes[key],
                "core": retro_core_for(key),
                "bios": bios.get(key),
            }
            for key, ids in sorted(by_platform.items(), key=lambda pair: -len(pair[1]))
        ],
        "storage": storage,
        "issues": [
            {"key": key, "count": count, "examples": examples[key]}
            for key, count in issues.most_common()
        ],
    }


_REPORT = "games:audit:latest"


async def last_inspection():
    from streamarr.infrastructure.cache.redis_client import get_redis

    cache = await get_redis()
    raw = await cache.get(_REPORT)
    return json.loads(raw) if raw else None


class InspectionBusy(Exception):
    pass


async def run_inspection(db, verify=False, *, scheduled=False):
    from streamarr.infrastructure.cache.redis_client import get_redis

    cache = await get_redis()
    budget = 600 if scheduled else 75
    lock = cache.lock("games:audit:lock", timeout=budget + 90, blocking=False)
    if not await lock.acquire():
        raise InspectionBusy
    try:
        report = await inspect_library(db, verify, budget=budget)
        report["checked_at"] = int(time.time())
        previous = await last_inspection() if report["incomplete"] else None
        if not previous or previous["incomplete"]:
            await cache.set(_REPORT, json.dumps(report), ex=3 * 86400)
        return report
    finally:
        if await lock.owned():
            await lock.release()


async def inspect_library(db, verify=False, *, budget=75):
    game_config = MediaItem.extra_data["coordinator"]
    rows = (
        await db.execute(
            select(
                MediaItem.guid,
                MediaItem.title,
                MediaItem.availability_status.label("status"),
                game_config["profile"].as_string().label("profile"),
                game_config["app_ref"].as_string().label("app_ref"),
                MediaFile.file_path,
                MediaFile.filesystem_device.label("device"),
            )
            .outerjoin(MediaFile, MediaFile.media_item_guid == MediaItem.guid)
            .where(MediaItem.media_type == MediaType.GAMES)
            .order_by(
                MediaFile.file_path.is_not(None), MediaItem.title, MediaFile.file_path
            )
        )
    ).all()
    runtimes = profiles.by_reference(await profiles.list_profiles(db))
    return await asyncio.to_thread(_inspect, rows, runtimes, verify, budget)
