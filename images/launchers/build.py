#!/usr/bin/env python3
"""Build each requested game runtime once, with the same offline inventory agent."""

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
from streamarr.integrations.launchers.catalog import BY_KEY, LAUNCHERS  # noqa: E402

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
            "import sys\nfrom inventory.launchers.agent import main\nmain(sys.argv[1])\n",
        )
        archive.writestr(zipfile.ZipInfo("inventory/__init__.py"), "")
        for name in SOURCES:
            src = SERVER / "streamarr/integrations" / name
            archive.writestr(zipfile.ZipInfo("inventory/" + name), src.read_bytes())
    for name in ("Containerfile", "start.sh", "prism.sh"):
        shutil.copyfile(HERE / name, folder / name)
        (folder / name).chmod(0o755 if name.endswith(".sh") else 0o644)
    (folder / "agent.pyz").chmod(0o644)


def build_plan(keys: list[str]) -> list[dict]:
    """Resolve profiles to distinct, pinned bases for local and CI builds."""
    bases = json.loads((HERE / "bases.json").read_text())
    if set(bases) != {item.image for item in LAUNCHERS} or not all(
        re.fullmatch(r"sha256:[0-9a-f]{64}", digest) for digest in bases.values()
    ):
        raise ValueError("Pin every catalog runtime in bases.json")
    if not keys or keys == ["all"]:
        keys = list(BY_KEY)
    if not set(keys).issubset(BY_KEY):
        raise ValueError("Unknown launcher. Use --list to see available keys.")
    targets = {}
    for key in keys:
        launcher = BY_KEY[key]
        runtime = launcher.image
        if runtime not in targets:
            targets[runtime] = {
                "runtime": runtime,
                "base": f"ghcr.io/games-on-whales/{runtime}@{bases[runtime]}",
                "image": launcher.agent_image,
                "profiles": [item.key for item in LAUNCHERS if item.image == runtime],
            }
    return list(targets.values())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("launchers", nargs="*", help="launcher keys to build, or all")
    parser.add_argument("--engine", choices=("docker", "podman"), default="docker")
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--list", action="store_true", help="list images and their supported profiles"
    )
    output.add_argument(
        "--matrix", action="store_true", help="print the same build plan as JSON"
    )
    parser.add_argument(
        "--offline", action="store_true", help="use cached bases only (Podman)"
    )
    args = parser.parse_args()
    if not args.launchers and not args.list and not args.matrix:
        parser.error("Choose at least one launcher or use --list")
    if args.offline and args.engine != "podman":
        parser.error("--offline requires --engine podman")
    try:
        plan = build_plan(args.launchers)
    except ValueError as exc:
        parser.error(str(exc))
    if args.matrix:
        print(json.dumps({"include": plan}))
        return
    if args.list:
        for target in plan:
            print(target["image"], ", ".join(target["profiles"]))
        return
    with tempfile.TemporaryDirectory(prefix="streamarr-launchers-") as tmp:
        folder = Path(tmp)
        make_context(folder)
        for target in plan:
            print(target["image"], flush=True)
            subprocess.run(
                [
                    args.engine,
                    "build",
                    "--platform=linux/amd64",
                    "--network=none",
                    *(["--pull=never"] if args.offline else []),
                    "-f",
                    "Containerfile",
                    "--build-arg",
                    f"BASE_IMAGE={target['base']}",
                    "--build-arg",
                    f"RUNTIME={target['runtime']}",
                    "-t",
                    target["image"],
                    ".",
                ],
                cwd=folder,
                check=True,
            )


if __name__ == "__main__":
    main()
