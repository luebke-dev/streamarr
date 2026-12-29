"""Unprivileged installation reader. Runs in the launcher container, offline."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import stat
from collections.abc import Iterator
from pathlib import Path

from ..steam.library import read_steam_library
from .catalog import BY_KEY, DIRECT_STORES, LAUNCHERS, Launcher
from .inventory import MAX_GAMES, Installation, installation

Candidate = tuple[str, str, str]
_IGNORE = {x.title.casefold() for x in LAUNCHERS} | {
    "battle.net setup",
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


def store_root(home: Path, key: str) -> Path:
    return home / "Games" / key


def gog_folder(home: Path, ref: str) -> Path | None:
    """gogdl appends the game's installDirectory to our per-product folder."""
    root = store_root(home, "gog") / ref
    if not ref.isdecimal() or not root.is_dir() or root.resolve() != root:
        return None
    for manifest in itertools.islice(root.glob(f"*/goggame-{ref}.info"), 16):
        game = manifest.parent
        if (
            not game.is_symlink()
            and manifest.is_file()
            and not manifest.is_symlink()
            and not (game / ".gogdl-resume").exists()
        ):
            return game
    return None


def _game_file(game: Path, relative: object) -> bool:
    if not isinstance(relative, str) or not relative.strip():
        return False
    part = Path(relative.replace("\\", "/"))
    if part.is_absolute() or ".." in part.parts or "\x00" in relative:
        return False
    path = game / part
    try:
        return path.resolve() == path and path.is_file() and path.stat().st_size > 0
    except (OSError, RuntimeError):
        return False


def _gog(home: Path) -> Iterator[Candidate]:
    manifests = home / ".config/heroic_gogdl/manifests"
    for folder in itertools.islice(store_root(home, "gog").glob("*"), MAX_GAMES):
        ref = folder.name
        # Both manifest generations write this only at the end of the download.
        if not ref.isdecimal() or not _game_file(manifests, ref):
            continue
        game = gog_folder(home, ref)
        if game:
            try:
                data = _json(game / f"goggame-{ref}.info")
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict) or str(data.get("gameId")) != ref:
                continue
            tasks = data.get("playTasks")
            if isinstance(tasks, list) and any(
                isinstance(task, dict)
                and task.get("isPrimary")
                and any(
                    _game_file(base, task.get("path")) for base in (game, game / "game")
                )
                for task in tasks
            ):
                yield "gog", ref, data.get("name", "")


def _amazon_titles(config: Path) -> dict[str, str]:
    # Nile keeps the product titles in library.json, not in installed.json.
    library = _json(config / "library.json")
    return (
        {
            str(row["product"].get("id")): row["product"]["title"]
            for row in library
            if isinstance(row, dict)
            and isinstance(row.get("product"), dict)
            and row["product"].get("title")
        }
        if isinstance(library, list)
        else {}
    )


def _direct_games(key: str, home: Path) -> Iterator[Candidate]:
    config_dir = home / ".config"
    if config_dir.resolve() != config_dir or store_root(
        home, key
    ).resolve() != store_root(home, key):
        return
    if key == "gog":
        yield from _gog(home)
        return
    config = home / ".config" / ("legendary" if key == "epic" else "nile")
    if config.is_symlink():
        return
    data = _json(config / "installed.json")
    if not data or not isinstance(data, (list, dict)):
        return
    titles = _amazon_titles(config) if key == "amazon" else {}
    rows = data.items() if isinstance(data, dict) else (("", g) for g in data)
    for name, row in rows:
        if (
            not isinstance(row, dict)
            or row.get("is_dlc")
            or row.get("needs_verification")
        ):
            continue
        ref = str(row.get("app_name") or row.get("id") or name)
        title = row.get("title") or titles.get(ref)
        if not (installed := installation(BY_KEY[key], key, ref, title)):
            continue
        game = store_root(home, key) / ref
        path = row.get("install_path") or row.get("path")
        if (
            path == str(game)
            and game.is_dir()
            and game.resolve() == game
            and _game_file(
                game, row.get("executable") if key == "epic" else "fuel.json"
            )
            and (key != "amazon" or _game_file(config / "manifests", ref))
        ):
            yield key, ref, installed.title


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


def game_directories(
    key: str, home: Path, *, prefix: Path | None = None
) -> Iterator[Path]:
    drive = (prefix or home / ".wine") / "drive_c"
    # Restrict directory checks to the stores' game folders. Never recurse
    # through a Wine dosdevices tree or scan credentials, registry or save data.
    roots = {
        "battlenet": ("Program Files (x86)", "Program Files", "Games"),
        "ea-app": ("Program Files/EA Games", "Program Files (x86)/Origin Games"),
        "ubisoft-connect": ("Program Files (x86)/Ubisoft/Ubisoft Game Launcher/games",),
        "rockstar-games-launcher": ("Program Files/Rockstar Games",),
    }.get(key, ())
    locations = (
        [home / ".config/itch/apps"]
        if key == "itchio"
        else [drive / sub for sub in roots]
    )
    if key == "battlenet":
        locations.append(home / "Games")
    for folder in locations:
        if not folder.is_dir() or folder.resolve() != folder:
            continue
        for directory in itertools.islice(folder.glob("*"), MAX_GAMES):
            if (
                not directory.is_dir()
                or directory.is_symlink()
                or directory.name.casefold()
                in _IGNORE | {"launcher", "social club", "battle.net", "blizzard app"}
            ):
                continue
            yield directory


def _store_games(key: str, home: Path) -> Iterator[Candidate]:
    for directory in game_directories(key, home):
        if key == "battlenet":
            if (
                not (directory / ".build.info").is_file()
                or not (directory / "Data").is_dir()
            ):
                continue
        elif key == "itchio":
            if not (directory / ".itch/receipt.json.gz").is_file():
                continue
        elif not any(directory.glob("*.exe")) and not any(directory.glob("bin*/*.exe")):
            continue
        yield key, _install_id(directory), directory.name


def _candidates(launcher: Launcher, home: Path) -> Iterator[Candidate]:
    if launcher.key == "steam":
        for game in read_steam_library(home, installed_only=True):
            yield "steam", game["app_id"], game["name"] or f"Steam {game['app_id']}"
    elif launcher.key in DIRECT_STORES:
        yield from _direct_games(launcher.key, home)
    elif launcher.runner == "wine" or launcher.key == "itchio":
        yield from _store_games(launcher.key, home)
    elif launcher.key == "prismlauncher":
        yield from _prism(home)


def scan(launcher: Launcher, home: Path) -> list[Installation]:
    games: dict[tuple[str, str], Installation] = {}
    for kind, ref, name in _candidates(launcher, home):
        game = installation(launcher, kind, ref, name)
        if game:
            games.setdefault((kind, ref), game)
        if len(games) >= MAX_GAMES:
            break
    return sorted(games.values(), key=lambda g: (g.title.casefold(), g.ref))
