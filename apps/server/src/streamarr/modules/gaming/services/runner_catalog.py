"""Image metadata compiled from the same catalog used by discovery and launch."""

import re
from typing import Final

from streamarr.integrations.launchers import proton, wine
from streamarr.integrations.launchers.catalog import (
    LAUNCHERS,
    RUNNER_IMAGES,
    XBOX_PROFILES,
    runner_image,
)
from streamarr.integrations.runner_packages.bundled import BUNDLED

from .game_platforms import (
    STANDALONE_PROFILES,
    SUPPORTED_PLATFORMS,
    firmware_requirements,
    profile_for_platform,
    retro_core_for,
)

BUILTINS: Final = (RUNNER_IMAGES.keys() - {"base", "xvalkyrie"}) | STANDALONE_PROFILES
_XBOX_SAVES = (
    "windows/drive_c/users/retro/AppData/Roaming/xvalkyrie/profiles/Player/saves"
)
# Paths are relative to the per-user, per-game home. Profiles shared between
# games never back up an entire directory, even if a runner declares one.
_FOLDERS = {
    "retro": ("saves", "states"),
    "switch": (".config/Ryujinx/bis/user/save",),
    "switch2": ("save",),
    "ps5": ("_SaveData",),
    "xvalkyrie": (_XBOX_SAVES,),
    "xboxone": (_XBOX_SAVES,),
    "xboxseries": (_XBOX_SAVES,),
}
# These Libretro cores keep native saves alongside an emulated console home.
# The placeholder matches a numeric console profile, never a Streamarr account.
_PRIVATE_SYSTEMS = {
    "rpcs3": {
        "save_folder": "system/rpcs3/dev_hdd0/home/{user_id}/savedata",
        "read_only": ["PS3UPDAT.PUP"],
    },
    "shadps4": {
        "save_folder": "system/shadPS4/home/{user_id}/savedata",
        "read_only": ["shadPS4/sys_modules", "shadPS4/fonts", "shadPS4/pkg_keys.txt"],
    },
}
_TITLES = {
    "linux": "Linux",
    "wine": "Wine",
    "retro": "RetroArch",
    "switch": "Ryujinx",
    "switch2": "NeXo2",
    "ps5": "KytyPS5",
    "xvalkyrie": "XValkyrie",
    "xboxone": "XValkyrie · Xbox One",
    "xboxseries": "XValkyrie · Xbox Series",
    "base": "Streamarr Runner Base",
}


def built_in_platforms(key: str) -> list[str]:
    if key == "xvalkyrie":
        return sorted(XBOX_PROFILES)
    if key in {"linux", "wine"}:
        return ["pc"]
    return sorted(p for p in SUPPORTED_PLATFORMS if profile_for_platform(p) == key)


def runner_manifest(key: str) -> dict:
    platforms = built_in_platforms(key)
    manifest = {
        "version": 1,
        "id": key,
        "title": _TITLES[key],
        "platforms": platforms,
        "launchers": [item.key for item in LAUNCHERS if item.runner == key],
        "home": "/home/retro",
        "save_folders": list(_FOLDERS.get(key, ())),
    }
    if key == "linux":
        manifest["proton_versions"] = list(proton.BUILDS)
        manifest["default_proton"] = proton.DEFAULT.version
    if key == "wine":
        manifest["wine_versions"] = list(wine.VERSIONS)
        manifest["default_wine"] = wine.BUNDLED
    if key == "retro":
        manifest["private_systems"] = _PRIVATE_SYSTEMS
        manifest["firmware"] = {
            p: rules for p in platforms if (rules := firmware_requirements(p))
        }
        manifest["bundled_cores"] = sorted(BUNDLED)
        manifest["cores"] = {p: retro_core_for(p) for p in platforms}
    return manifest


def image_runner(image: str | None) -> str | None:
    repo = (image or "").split("@", 1)[0].split(":", 1)[0]
    return next(
        (
            k
            for k in RUNNER_IMAGES
            if k != "base" and runner_image(k).split(":")[0] == repo
        ),
        None,
    )


def validate_platforms(platforms: list[str]) -> list[str]:
    if set(platforms) - SUPPORTED_PLATFORMS:
        raise ValueError("Unsupported runner platform")
    return list(dict.fromkeys(platforms))


def validate_save_folders(folders: list[str]) -> list[str]:
    if len(folders) > 8:
        raise ValueError("At most eight save folders are allowed")
    for folder in folders:
        parts = folder.split("/")
        if (
            len(folder) > 240
            or len(parts) > 12
            or any(
                not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_ .-]{0,62}", p)
                and p not in {".wine", ".config", ".local"}
                for p in parts
            )
            or not re.fullmatch(
                r"_?(?:save(?:d? ?games?|s|data)?|states?)", parts[-1], re.I
            )
        ):
            raise ValueError(
                "Use a relative save folder, such as data/saves or Saved Games"
            )
    return list(dict.fromkeys(folders))
