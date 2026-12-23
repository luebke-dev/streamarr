"""Unprivileged installation reader. Runs in the launcher container, offline."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from ..steam.library import read_steam_library
from .catalog import LAUNCHERS, STORE_KEYS, Launcher
from .inventory import MAX_GAMES, Installation, installation

Candidate = tuple[str, str, str]
_IGNORE = {x.title.casefold() for x in LAUNCHERS} | {
    "battle.net setup",
    "epic games launcher",
}


def _text(path: Path, limit: int = 1024 * 1024) -> str:
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb"
    ) as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("Invalid manifest")
        raw = f.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("Manifest too large")
        return raw.decode("utf-8-sig")


def _json(path: Path):
    try:
        return json.loads(_text(path, 8 * 1024 * 1024))
    except FileNotFoundError:
        return None


def _lutris(home: Path) -> Iterator[Candidate]:
    db = home / ".local/share/lutris/pga.db"
    if not db.is_file() or db.is_symlink():
        return
    with closing(
        sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=0.25)
    ) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        con.set_progress_handler(lambda: 1, 2000000)
        if hasattr(con, "setlimit"):
            con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024)
        for row_id, name, slug in con.execute(
            "SELECT id, name, slug FROM games WHERE installed=1 AND name IS NOT NULL "
            "ORDER BY id LIMIT ?",
            (MAX_GAMES + 50,),
        ):
            if (
                str(slug).casefold() not in STORE_KEYS
                and str(name).strip().casefold() not in _IGNORE
            ):
                yield "lutris", str(row_id), name


def _heroic(home: Path) -> Iterator[Candidate]:
    base = home / ".config/heroic"
    for runner, path in (
        ("legendary", base / "legendaryConfig/legendary/installed.json"),
        ("legendary", home / ".config/legendary/installed.json"),
        ("gog", base / "gog_store/installed.json"),
        ("nile", base / "nile_config/nile/installed.json"),
    ):
        data = _json(path)
        if data is None:
            continue
        if runner == "gog" and isinstance(data, dict):
            data = data.get("installed", [])
        if not isinstance(data, (dict, list)):
            continue
        rows = data.items() if isinstance(data, dict) else (("", g) for g in data)
        for key, row in rows:
            if (
                not isinstance(row, dict)
                or row.get("is_dlc")
                or row.get("needs_verification")
            ):
                continue
            folder = row.get("install_path") or row.get("path")
            if not isinstance(folder, str) or not os.path.isabs(folder):
                continue
            game = Path(folder)
            if not game.is_dir() or (game / ".gogdl-resume").exists():
                continue
            ref = row.get("app_name") or row.get("appName") or row.get("id") or key
            yield runner, str(ref), row.get("title") or row.get("name") or game.name


def _prism(home: Path) -> Iterator[Candidate]:
    root = home / ".local/share/PrismLauncher/instances"
    for cfg in itertools.islice(root.glob("*/instance.cfg"), MAX_GAMES):
        if not (cfg.parent / "mmc-pack.json").is_file():
            continue
        name = next(
            (line[5:] for line in _text(cfg).splitlines() if line.startswith("name=")),
            "",
        )
        yield "prismlauncher", cfg.parent.name, name or cfg.parent.name


def _install_id(path: Path) -> str:
    # No paths in the report, including for titles without a provider id.
    return hashlib.sha256(os.fsencode(path)).hexdigest()[:32]


def _prefixes(home: Path) -> Iterator[Path]:
    for base in (
        home / ".wine",
        home / "Games",
        home / ".local/share/lutris/runners/wine",
    ):
        if (base / "drive_c").is_dir():
            yield base / "drive_c"
        if base.name == "Games":
            yield from itertools.islice(base.glob("*/drive_c"), 64)


def _store_manifests(key: str, drives: list[Path]) -> Iterator[Candidate]:
    for drive in drives:
        if key == "epic-games-store":
            manifests = drive / "ProgramData/Epic/EpicGamesLauncher/Data/Manifests"
            for path in itertools.islice(manifests.glob("*.item"), MAX_GAMES):
                data = _json(path)
                if (
                    isinstance(data, dict)
                    and not data.get("bIsIncompleteInstall")
                    and not data.get("bIsDLC")
                    and data.get("LaunchExecutable")
                ):
                    yield key, data.get("AppName", ""), data.get("DisplayName", "")
        if key == "gog-galaxy":
            for folder in (
                drive / "GOG Games",
                drive / "Program Files (x86)/GOG Galaxy/Games",
            ):
                for path in itertools.islice(
                    folder.glob("*/goggame-*.info"), MAX_GAMES
                ):
                    data = _json(path)
                    if (
                        isinstance(data, dict)
                        and data.get("gameId")
                        and data.get("playTasks")
                    ):
                        yield key, str(data["gameId"]), data.get("name", "")


def _windows_store(key: str, home: Path) -> Iterator[Candidate]:
    drives = list(_prefixes(home))
    yield from _store_manifests(key, drives)
    # Restrict directory checks to the stores' game folders. Never recurse
    # through a Wine dosdevices tree or scan credentials, registry or save data.
    roots = {
        "battlenet": ("Program Files (x86)", "Program Files", "Games"),
        "ea-app": ("Program Files/EA Games", "Program Files (x86)/Origin Games"),
        "ubisoft-connect": ("Program Files (x86)/Ubisoft/Ubisoft Game Launcher/games",),
        "rockstar-games-launcher": ("Program Files/Rockstar Games",),
        "itchio": ("users/retro/AppData/Roaming/itch/apps",),
    }.get(key, ())
    if not roots:
        return
    locations = [drive / sub for drive in drives for sub in roots]
    if key == "battlenet":
        locations.append(home / "Games")
    if key == "itchio":
        locations.append(home / ".config/itch/apps")
    for folder in locations:
        for directory in itertools.islice(folder.glob("*"), MAX_GAMES):
            if (
                not directory.is_dir()
                or directory.is_symlink()
                or directory.name.casefold()
                in _IGNORE | {"launcher", "social club", "battle.net", "blizzard app"}
            ):
                continue
            if key == "battlenet":
                if (
                    not (directory / ".build.info").is_file()
                    or not (directory / "Data").is_dir()
                ):
                    continue
            elif key == "itchio":
                if not (directory / ".itch/receipt.json.gz").is_file():
                    continue
            elif not any(directory.glob("*.exe")) and not any(
                directory.glob("bin*/*.exe")
            ):
                continue
            yield key, _install_id(directory), directory.name


def _emulated(key: str, home: Path) -> Iterator[Candidate]:
    # Only existing files listed by the emulator. Never return a ROM path.
    if key == "retroarch":
        playlists = home / ".config/retroarch/playlists"
        for path in itertools.islice(playlists.glob("*.lpl"), 128):
            data = _json(path)
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                continue
            for row in data["items"]:
                if not isinstance(row, dict) or not isinstance(row.get("path"), str):
                    continue
                rom = Path(row["path"].partition("#")[0])
                if rom.is_absolute() and rom.is_file():
                    yield key, _install_id(rom), row.get("label") or rom.stem
    else:
        root = home / "ROMs"
        for folder in (root, home / "roms"):
            for rom in itertools.islice(folder.glob("*/*"), MAX_GAMES * 2):
                if (
                    rom.suffix.lower()
                    in {
                        ".nes",
                        ".sfc",
                        ".smc",
                        ".gb",
                        ".gbc",
                        ".gba",
                        ".n64",
                        ".z64",
                        ".nds",
                        ".chd",
                        ".cue",
                        ".gen",
                        ".mdx",
                        ".gcm",
                        ".rvz",
                        ".wbfs",
                        ".wua",
                    }
                    and rom.is_file()
                ):
                    yield key, _install_id(rom), rom.stem


def _candidates(launcher: Launcher, home: Path) -> Iterator[Candidate]:
    if launcher.key == "steam":
        for game in read_steam_library(home, installed_only=True):
            yield "steam", game["app_id"], game["name"] or f"Steam {game['app_id']}"
    elif launcher.image == "lutris":
        yield from _lutris(home)
        if launcher.store:
            yield from _windows_store(launcher.key, home)
    elif launcher.key == "heroic":
        yield from _heroic(home)
    elif launcher.key == "prismlauncher":
        yield from _prism(home)
    else:
        yield from _emulated(launcher.key, home)


def scan(launcher: Launcher, home: Path) -> list[Installation]:
    games: dict[tuple[str, str], Installation] = {}
    for kind, ref, name in _candidates(launcher, home):
        game = installation(launcher, kind, ref, name)
        if game:
            games.setdefault((kind, ref), game)
        if len(games) >= MAX_GAMES:
            break
    return sorted(games.values(), key=lambda g: (g.title.casefold(), g.ref))
