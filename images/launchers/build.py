#!/usr/bin/env python3
"""Build a launcher-specific Games on Whales image with a small offline watcher."""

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
from streamarr.integrations.launchers.catalog import BY_KEY  # noqa: E402

SOURCES = (
    "launchers/__init__.py",
    "launchers/catalog.py",
    "launchers/inventory.py",
    "launchers/scanner.py",
    "launchers/agent.py",
    "steam/__init__.py",
    "steam/library.py",
)


def make_context(folder: Path) -> None:
    # Copy only the allowlisted standard-library modules. Never send the whole
    # checkout, a developer's .env or a Python environment to the image builder.
    with zipfile.ZipFile(folder / "agent.pyz", "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("__main__.py"),
            "from inventory.launchers.agent import main\nmain()\n",
        )
        archive.writestr(zipfile.ZipInfo("inventory/__init__.py"), "")
        for name in SOURCES:
            src = SERVER / "streamarr/integrations" / name
            archive.writestr(zipfile.ZipInfo("inventory/" + name), src.read_bytes())
    for name in ("Containerfile", "start.sh", "prism.sh"):
        shutil.copyfile(HERE / name, folder / name)
        (folder / name).chmod(0o755 if name.endswith(".sh") else 0o644)
    (folder / "agent.pyz").chmod(0o644)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("launchers", nargs="*", help="launcher keys to build, or all")
    parser.add_argument("--engine", choices=("docker", "podman"), default="docker")
    parser.add_argument(
        "--list", action="store_true", help="print build targets without building"
    )
    args = parser.parse_args()
    bases = json.loads((HERE / "bases.json").read_text())
    if not args.launchers and not args.list:
        parser.error("Choose at least one launcher or use --list")
    keys = (
        list(BY_KEY)
        if args.list or args.launchers == ["all"]
        else list(dict.fromkeys(args.launchers))
    )
    if not set(keys).issubset(BY_KEY):
        parser.error("Unknown launcher. Use --list to see available keys.")
    with tempfile.TemporaryDirectory(prefix="streamarr-launchers-") as tmp:
        folder = Path(tmp)
        make_context(folder)
        for key in keys:
            launcher = BY_KEY[key]
            base = f"ghcr.io/games-on-whales/{launcher.image}@{bases[launcher.image]}"
            print(key, launcher.agent_image, flush=True)  # noqa: T201 - CLI output
            if args.list:
                continue
            subprocess.run(
                [
                    args.engine,
                    "build",
                    "--platform=linux/amd64",
                    "-f",
                    "Containerfile",
                    "--build-arg",
                    f"BASE_IMAGE={base}",
                    "--build-arg",
                    f"LAUNCHER={key}",
                    "-t",
                    launcher.agent_image,
                    ".",
                ],
                cwd=folder,
                check=True,
            )


if __name__ == "__main__":
    main()
