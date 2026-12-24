"""One launcher catalogue for profile presets, image builds and installation readers."""

from dataclasses import dataclass
from uuid import NAMESPACE_URL, UUID, uuid5

STEAM_LAUNCH_TEMPLATE = "-bigpicture steam://rungameid/{app_ref}"


@dataclass(frozen=True)
class Launcher:
    key: str
    title: str
    image: str
    store: bool = False

    @property
    def guid(self) -> UUID:
        # A stable player target across devices. No fake games, metadata imports
        # or viewing-history rows for a visit to a store.
        return uuid5(NAMESPACE_URL, f"streamarr:game-launcher:{self.key}")

    def card(self) -> dict:
        return {"guid": self.guid, "title": self.title, "launcher": self.key}

    @property
    def inventory_repositories(self) -> tuple[str, str]:
        # A shared runtime can serve multiple stores. Existing installations
        # may still use the image that only accepts this specific launcher.
        return f"streamarr-game-{self.image}", f"streamarr-launcher-{self.key}"

    @property
    def agent_image(self) -> str:
        return f"ghcr.io/luebke-dev/{self.inventory_repositories[0]}:v1"

    def preset(self) -> dict:
        env = {}
        if self.image == "lutris":
            # Keep the library in the user's persistent home. The stock
            # gamepad UI does not accept a store URI.
            env = {
                "WOLF_LUTRIS_SKIP_CREATE_DIRS": "1",
                "WOLF_LUTRIS_GAMEPAD_UI_ENABLE": "0",
            }
            if self.store:
                # The bare slug opens Lutris's install/play dialog. Do not
                # request a reinstall or assume a numeric ID from another home.
                env["LUTRIS_ARGS"] = f"lutris:{self.key}"
        elif self.key == "steam":
            env["STEAM_STARTUP_FLAGS"] = STEAM_LAUNCH_TEMPLATE
        return {
            **self.card(),
            "name": self.key,
            "kind": self.image,
            "runtime_profile": "gow-app",
            "state_scope": "user",
            "docker_image": self.agent_image,
            "inventory_repositories": self.inventory_repositories,
            "base_image": f"ghcr.io/games-on-whales/{self.image}:edge",
            "env": env,
        }


LAUNCHERS = (
    Launcher("steam", "Steam", "steam"),
    Launcher("battlenet", "Battle.net", "lutris", store=True),
    Launcher("heroic", "Heroic", "heroic-games-launcher"),
    Launcher("lutris", "Lutris", "lutris"),
    Launcher("ea-app", "EA app", "lutris", store=True),
    Launcher("ubisoft-connect", "Ubisoft Connect", "lutris", store=True),
    Launcher(
        "rockstar-games-launcher", "Rockstar Games Launcher", "lutris", store=True
    ),
    Launcher("epic-games-store", "Epic Games Store", "lutris", store=True),
    Launcher("gog-galaxy", "GOG Galaxy", "lutris", store=True),
    Launcher("itchio", "itch.io", "lutris", store=True),
    Launcher("prismlauncher", "Prism Launcher", "prismlauncher"),
    Launcher("es-de", "ES-DE", "es-de"),
    Launcher("pegasus", "Pegasus", "pegasus"),
    Launcher("retroarch", "RetroArch", "retroarch"),
)
BY_KEY = {launcher.key: launcher for launcher in LAUNCHERS}
BY_GUID = {launcher.guid: launcher for launcher in LAUNCHERS}
STORE_KEYS = frozenset(launcher.key for launcher in LAUNCHERS if launcher.store)
