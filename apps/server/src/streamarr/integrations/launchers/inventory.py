"""Data-only contract shared by the in-container reader and the server.

The game container is not trusted. An installation is a launcher-owned id,
never a command, a host path or a URL supplied by the container.
"""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID, uuid5

from .catalog import STEAM_LAUNCH_TEMPLATE, STORE_KEYS, Launcher

VERSION = 1
MAX_BYTES = 1280 * 1024
MAX_GAMES = 1500
FILENAME = "games.json"
_NUMERIC = re.compile(r"[1-9][0-9]{0,9}")
_SLUG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}")
_INSTANCE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_. -]{0,95}")
_HEROIC = frozenset({"legendary", "nile", "gog"})


@dataclass(frozen=True)
class Installation:
    kind: str
    ref: str
    title: str

    def target(self, launcher: Launcher, owner: UUID, binding: UUID) -> UUID:
        # Keep the existing player and reconnect URLs. Reserve the custom UUID
        # version (8) for these targets. The prefix only routes the request;
        # the server must find an exact match in the viewer's current inventory.
        raw = bytearray(uuid5(binding, f"{owner}:{self.kind}:{self.ref}").bytes)
        raw[:4] = launcher.guid.bytes[:4]
        raw[6] = 0x80 | (raw[6] & 15)
        return UUID(bytes=bytes(raw))

    def direct_env(self) -> dict[str, str] | None:
        """Only for ids that passed installation(). Never interpolate a title."""
        if self.kind == "steam":
            return {"STEAM_STARTUP_FLAGS": STEAM_LAUNCH_TEMPLATE}
        if self.kind == "lutris":
            return {
                "LUTRIS_ARGS": f"lutris:rungameid/{self.ref}",
                "WOLF_LUTRIS_GAMEPAD_UI_ENABLE": "0",
            }
        if self.kind in _HEROIC:
            return {"HEROIC_STARTUP_FLAGS": f"heroic://launch/{self.kind}/{self.ref}"}
        if self.kind == "prismlauncher":
            return {"STREAMARR_PRISM_INSTANCE": self.ref}
        return None


def installation(
    launcher: Launcher, kind: object, ref: object, title: object
) -> Installation | None:
    if (
        not isinstance(kind, str)
        or not isinstance(ref, str)
        or not isinstance(title, str)
    ):
        return None
    if kind == "steam":
        valid = launcher.key == "steam" and _NUMERIC.fullmatch(ref)
    elif kind == "lutris":
        valid = launcher.image == "lutris" and _NUMERIC.fullmatch(ref)
    elif kind in _HEROIC:
        valid = launcher.key == "heroic" and _SLUG.fullmatch(ref)
    elif kind == "prismlauncher":
        valid = launcher.key == kind and _INSTANCE.fullmatch(ref)
    elif kind in STORE_KEYS or kind in {
        "es-de",
        "retroarch",
        "pegasus",
    }:
        valid = launcher.key == kind and _SLUG.fullmatch(ref)
    else:
        return None
    if not valid or not title.strip() or len(title) > 160 or not title.isprintable():
        return None
    return Installation(kind, ref, title.strip())


def encode(launcher: Launcher, games: list[Installation]) -> bytes:
    return json.dumps(
        {
            "version": VERSION,
            "launcher": launcher.key,
            "games": [asdict(g) for g in games[:MAX_GAMES]],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()


def decode(launcher: Launcher, data: bytes) -> list[Installation] | None:
    if len(data) > MAX_BYTES:
        return None
    try:
        row = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    if (
        not isinstance(row, dict)
        or row.get("version") != VERSION
        or row.get("launcher") != launcher.key
    ):
        return None
    raw = row.get("games")
    if not isinstance(raw, list) or len(raw) > MAX_GAMES:
        return None
    found: dict[tuple[str, str], Installation] = {}
    for value in raw:
        if not isinstance(value, dict):
            continue
        game = installation(
            launcher, value.get("kind"), value.get("ref"), value.get("title")
        )
        if game:
            found.setdefault((game.kind, game.ref), game)
    return sorted(found.values(), key=lambda g: (g.title.casefold(), g.ref))


def read_report(
    state: Path, owner: UUID, binding: UUID, launcher: Launcher
) -> list[Installation] | None:
    """Open only the owner's regular report. Don't follow links at any level."""
    directory = os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        fd = os.open(state, directory)
        try:
            for part in ("apps_state", ".launcher_inventory", str(owner), str(binding)):
                child = os.open(part, directory, dir_fd=fd)
                os.close(fd)
                fd = child
            with os.fdopen(
                os.open(
                    FILENAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd
                ),
                "rb",
            ) as f:
                info = os.fstat(f.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or info.st_size > MAX_BYTES
                ):
                    return None
                return decode(launcher, f.read(MAX_BYTES + 1))
        finally:
            os.close(fd)
    except OSError:
        return None
