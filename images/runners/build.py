#!/usr/bin/env python3
"""Build a standalone runner or resolve a group of launcher keys to runner images."""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE.parents[1] / "apps/server/src"
sys.path.insert(0, str(SERVER))
from streamarr.integrations.launchers.catalog import (  # noqa: E402
    BY_KEY,
    LAUNCHERS,
    RUNNER_IMAGES,
    runner_image,
)

SOURCES = (
    "launchers/__init__.py",
    "launchers/catalog.py",
    "launchers/inventory.py",
    "launchers/scanner.py",
    "launchers/agent.py",
    "launchers/bootstrap.py",
    "launchers/install.py",
    "launchers/recipes.py",
    "steam/__init__.py",
    "steam/library.py",
)
FILES = {
    "Containerfile": HERE / "Containerfile",
    "start.sh": HERE / "start.sh",
    "install-packages.sh": HERE / "install-packages.sh",
    "wine.sh": HERE.parent / "wine/run.sh",
    "setup_dxvk": HERE.parent / "wine/setup_dxvk",
    "retroarch.sh": HERE.parent / "retroarch/run.sh",
    "standalone.sh": HERE.parent / "retroarch/standalone.sh",
    "retroarch-kiosk.cfg": HERE.parent / "retroarch/retroarch-kiosk.cfg",
}


def make_context(folder: Path) -> None:
    """Only these files may reach the build engine. No local settings or games."""
    if any(folder.iterdir()):
        raise ValueError("The runner build context must be empty")
    with zipfile.ZipFile(folder / "agent.pyz", "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("__main__.py"),
            "from inventory.launchers.bootstrap import main\nmain()\n",
        )
        archive.writestr(zipfile.ZipInfo("inventory/__init__.py"), "")
        for name in SOURCES:
            src = SERVER / "streamarr/integrations" / name
            archive.writestr(zipfile.ZipInfo("inventory/" + name), src.read_bytes())
    for name, source in FILES.items():
        shutil.copyfile(source, folder / name)
        (folder / name).chmod(
            0o755 if name.endswith(".sh") or name == "setup_dxvk" else 0o644
        )
    (folder / "agent.pyz").chmod(0o644)


def build_plan(keys: list[str]) -> list[dict]:
    stages = re.findall(
        r'^CMD \["([a-z0-9-]+)"\]$', FILES["Containerfile"].read_text(), re.M
    )
    if not keys:
        keys = stages
    elif keys == ["all"]:
        keys = list(RUNNER_IMAGES)
    runners = [BY_KEY[key].runner if key in BY_KEY else key for key in keys]
    if set(runners) - set(stages):
        raise ValueError(
            "Unknown runner or launcher. Use --list to see available targets."
        )
    return [
        {
            "runner": key,
            "image": runner_image(key),
            "launchers": [item.key for item in LAUNCHERS if item.runner == key],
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
    if args.context:
        args.context.mkdir(exist_ok=True, parents=True)
        make_context(args.context)
        return
    if not args.keys and not args.list and not args.matrix:
        parser.error("Choose at least one runner or use --list")
    try:
        plan = build_plan(args.keys)
    except ValueError as exc:
        parser.error(str(exc))
    if args.matrix:
        print(json.dumps({"include": plan}))
        return
    if args.list:
        for target in plan:
            print(target["runner"], target["image"], ", ".join(target["launchers"]))
        return
    with tempfile.TemporaryDirectory(prefix="streamarr-runners-") as tmp:
        folder = Path(tmp)
        make_context(folder)
        for target in plan:
            print(target["image"], flush=True)
            subprocess.run(
                [
                    args.engine,
                    "build",
                    "--platform=linux/amd64",
                    "--target",
                    target["runner"],
                    "-f",
                    "Containerfile",
                    "-t",
                    target["image"],
                    ".",
                ],
                cwd=folder,
                check=True,
            )


if __name__ == "__main__":
    main()
