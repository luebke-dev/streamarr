"""Launcher recipes and the runner builds that can execute them.

This module is shared by the API, builder and in-container agent. It has no
server imports. Store ids are stable, even if a runner or installer changes.
"""

from dataclasses import dataclass
from uuid import NAMESPACE_URL, UUID, uuid5

STEAM_LAUNCH_TEMPLATE = "-bigpicture steam://rungameid/{app_ref}"
RUNNER_IMAGES = {
    "base": "streamarr-runner-base",
    "linux": "streamarr-runner-linux",
    "wine": "streamarr-runner-wine",
    "retro": "streamarr-retro",
}


def runner_image(runner: str) -> str:
    name = RUNNER_IMAGES.get(runner, f"streamarr-{runner}")
    tag = "dev" if runner in RUNNER_IMAGES else "local"
    return f"ghcr.io/luebke-dev/{name}:{tag}"


@dataclass(frozen=True)
class Launcher:
    key: str
    title: str
    runner: str

    @property
    def guid(self) -> UUID:
        return uuid5(NAMESPACE_URL, f"streamarr:game-launcher:{self.key}")

    def card(self) -> dict:
        return {"guid": self.guid, "title": self.title, "launcher": self.key}

    def preset(self) -> dict:
        # Store configuration never specifies an image, download URL or script.
        return {
            **self.card(),
            "name": self.key,
            "runner": self.runner,
            "env": {"STEAM_STARTUP_FLAGS": STEAM_LAUNCH_TEMPLATE}
            if self.key == "steam"
            else {},
        }


LAUNCHERS = (
    Launcher("steam", "Steam", "linux"),
    Launcher("battlenet", "Battle.net", "wine"),
    Launcher("heroic", "Heroic", "linux"),
    Launcher("ea-app", "EA app", "wine"),
    Launcher("ubisoft-connect", "Ubisoft Connect", "wine"),
    Launcher("rockstar-games-launcher", "Rockstar Games Launcher", "wine"),
    Launcher("epic-games-store", "Epic Games Store", "wine"),
    Launcher("gog-galaxy", "GOG Galaxy", "wine"),
    Launcher("itchio", "itch.io", "linux"),
    Launcher("prismlauncher", "Prism Launcher", "linux"),
)
BY_KEY = {launcher.key: launcher for launcher in LAUNCHERS}
BY_GUID = {launcher.guid: launcher for launcher in LAUNCHERS}
STORE_KEYS = frozenset(
    launcher.key for launcher in LAUNCHERS if launcher.runner == "wine"
)
