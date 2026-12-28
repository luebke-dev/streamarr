"""Optional Wine builds shared by the API, installer and PC runner."""

from __future__ import annotations

import os
from pathlib import Path

from .install import PACKAGE_DIR, SetupError
from .recipes import Installer

# An explicit choice can override a pinned parent. An absent key inherits it.
BUNDLED = "bundled"


def _package(version: str, digest: str, tree: str) -> Installer:
    directory = f"wine-{version}-amd64"
    tag = version.split("-")[0]
    return Installer(
        f"https://github.com/Kron4ek/Wine-Builds/releases/download/{tag}/{directory}.tar.xz",
        digest,
        "runtime",
        tuple(f"{directory}/bin/{tool}" for tool in ("wine", "wineboot", "wineserver")),
        ("release-assets.githubusercontent.com",),
        tree_digest=tree,
    )


# Only include builds tested with the runner's shared Mono and Gecko. A
# mismatched Mono prompts for an interactive download during prefix creation.
_DIGESTS = {
    "11.23": (
        "88e3959f69191ac0931f595b80fdbfce5d1cd72c621bddba3e152d66ca8742c0",
        "2f2c7922d9b6738ad23faaa8685ce96d3caebf25a1e092f930a51c48aef86cb7",
    ),
    "11.16-staging": (
        "4b6bae7ba94652c49bb9527abb6428828fa05d6c16bc3aad5c46f10311276366",
        "809ec5129a27b57ff526ef24267724443ac13a1f745ed043d51abaa42881ebd5",
    ),
}
BUILDS = {version: _package(version, *hashes) for version, hashes in _DIGESTS.items()}
VERSIONS = (BUNDLED, *BUILDS)


def selected(version: str) -> Installer | None:
    if version == BUNDLED:
        return None
    try:
        return BUILDS[version]
    except (KeyError, TypeError) as exc:
        raise SetupError("Select an available Wine version.") from exc


def executable(version: str) -> Path:
    """Direct store clients require an absolute Wine command."""
    spec = selected(version)
    if spec is None:
        return Path("/usr/bin/wine")
    return PACKAGE_DIR.parent / "runtime" / spec.executables[0]


def activate() -> None:
    """Select all Wine tools before creating or touching the private prefix."""
    version = os.environ.get("STREAMARR_WINE_VERSION", BUNDLED)
    spec = selected(version)
    digest = os.environ.get("STREAMARR_RUNTIME_PACKAGE")
    if spec is None and not digest:
        os.environ.setdefault("WINEARCH", "win64")
        return
    if spec is None or spec.sha256 != digest:
        raise SetupError("The selected Wine package does not match the runner.")
    root = PACKAGE_DIR.parent / "runtime"
    for name in spec.executables:
        tool = root / name
        if not (
            tool.resolve().is_relative_to(root)
            and tool.is_file()
            and os.access(tool, os.X_OK)
        ):
            raise SetupError("The selected Wine runtime is incomplete.")
    # The amd64 builds also ship 32-bit Unix drivers. Use the 64-bit host
    # graphics stack for both Windows architectures, including 32-bit launchers.
    binary = executable(version).parent
    os.environ["PATH"] = os.pathsep.join(
        (str(binary), os.environ.get("PATH", os.defpath))
    )
    os.environ["WINEARCH"] = "wow64"
    for key in ("WINELOADER", "WINESERVER", "WINEDLLPATH"):
        os.environ.pop(key, None)
