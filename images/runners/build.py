#!/usr/bin/env python3
"""Build a standalone runner or resolve a group of launcher keys to runner images."""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE.parents[1] / "apps/server/src"
sys.path.insert(0, str(SERVER))
from streamarr.integrations.launchers.catalog import (
    BY_KEY,
    RUNNER_IMAGES,
    image_key,
    runner_image,
)
from streamarr.integrations.runner_packages.bundled import BUNDLED
from streamarr.modules.gaming.services.runner_catalog import runner_manifest

SOURCES = (
    "launchers/__init__.py",
    "launchers/catalog.py",
    "launchers/inventory.py",
    "launchers/scanner.py",
    "launchers/agent.py",
    "launchers/bootstrap.py",
    "launchers/casc.py",
    "launchers/install.py",
    "launchers/startup.py",
    "launchers/recipes.py",
    "launchers/proton.py",
    "launchers/wine.py",
    "launchers/pc.py",
    "launchers/private_data.py",
    "launchers/managed.py",
    "launchers/store.py",
    "launchers/store_auth.py",
    "launchers/store_client.py",
    "steam/__init__.py",
    "steam/library.py",
)
# Only these assets and the selected Containerfile enter the build context.
# Shared files are flattened so no build can read another runner's sources.
ASSETS = {
    "base": ("install-packages.sh", "start.sh"),
    "linux": ("shared/install-pc.sh",),
    "wine": ("shared/install-pc.sh", "run.sh", "setup_dxvk"),
    "retro": ("run.sh", "retroarch-kiosk.cfg", "install-cores.py", "private_system.py"),
    "switch": ("shared/standalone.sh",),
    "switch2": ("shared/standalone.sh",),
    "ps5": ("shared/standalone.sh", "build.sh"),
    "xvalkyrie": ("shared/standalone.sh",),
}


def package_agent(folder: Path) -> None:
    with zipfile.ZipFile(folder / "agent.pyz", "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("__main__.py"),
            "from inventory.launchers.bootstrap import main\nmain()\n",
        )
        archive.writestr(zipfile.ZipInfo("inventory/__init__.py"), "")
        for name in SOURCES:
            src = SERVER / "streamarr/integrations" / name
            archive.writestr(zipfile.ZipInfo("inventory/" + name), src.read_bytes())
    (folder / "agent.pyz").chmod(0o644)


def make_context(folder: Path, runner: str) -> None:
    if runner not in ASSETS:
        raise ValueError("Unknown runner")
    folder.mkdir(exist_ok=True, parents=True)
    if any(folder.iterdir()):
        raise ValueError("The runner build context must be empty")
    for name in ("Containerfile", *ASSETS[runner]):
        root = HERE if name.startswith("shared/") else HERE / runner
        source = root / name
        destination = folder / source.name
        shutil.copyfile(source, destination)
        destination.chmod(
            0o755 if name.endswith(".sh") or name == "setup_dxvk" else 0o644
        )
    manifest = folder / "runner.json"
    manifest.write_text(json.dumps(runner_manifest(runner), sort_keys=True) + "\n")
    manifest.chmod(0o644)
    if runner == "base":
        package_agent(folder)
    elif runner == "retro":
        lock = {name: info._asdict() for name, info in BUNDLED.items()}
        (folder / "sources.json").write_text(json.dumps(lock, sort_keys=True) + "\n")


def build_plan(keys: list[str]) -> list[dict]:
    if not keys:
        keys = list(ASSETS)
    elif keys == ["all"]:
        keys = list(RUNNER_IMAGES)
    runners = [BY_KEY[key].runner if key in BY_KEY else image_key(key) for key in keys]
    if set(runners) - ASSETS.keys():
        raise ValueError(
            "Unknown runner or launcher. Use --list to see available targets."
        )
    return [
        {
            "runner": key,
            "image": runner_image(key),
            **runner_manifest(key),
        }
        for key in dict.fromkeys(runners)
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "keys",
        nargs="*",
        help="runner or launcher keys, or all for the standard runners",
    )
    parser.add_argument("--engine", choices=("docker", "podman"), default="docker")
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--list", action="store_true", help="show runners and their launchers"
    )
    output.add_argument(
        "--matrix", action="store_true", help="print the build plan as JSON"
    )
    output.add_argument(
        "--context", type=Path, help="prepare an empty directory for BuildKit"
    )
    args = parser.parse_args()
    if not (args.keys or args.list or args.matrix):
        parser.error("Choose at least one runner or use --list")
    try:
        plan = build_plan(args.keys)
        if args.context:
            if len(plan) != 1:
                parser.error("--context needs one runner")
            make_context(args.context, plan[0]["runner"])
            return
    except ValueError as exc:
        parser.error(str(exc))
    if args.matrix:
        print(json.dumps({"include": plan}))
        return
    if args.list:
        for target in plan:
            print(target["runner"], target["image"], ", ".join(target["launchers"]))
        return
    # Build exactly one local base, including when a single child was requested.
    targets = dict.fromkeys(["base", *(row["runner"] for row in plan)])
    for key in targets:
        with tempfile.TemporaryDirectory(prefix="streamarr-runners-") as tmp:
            make_context(Path(tmp), key)
            command = [args.engine, "build", "--platform=linux/amd64"]
            if key != "base":
                command.extend(["--build-arg", f"RUNNER_BASE={runner_image('base')}"])
            image = runner_image(key)
            print(image, flush=True)
            subprocess.run(
                [*command, "-f", "Containerfile", "-t", image, "."], cwd=tmp, check=True
            )


if __name__ == "__main__":
    main()
